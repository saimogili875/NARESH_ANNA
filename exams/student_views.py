import json
import mimetypes
import os
import random
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import User
from .models import (
    AttemptAnswer,
    DPP,
    ExamAttempt,
    ExamQueueEntry,
    OnlineExam,
    Question,
    QuestionVisitEvent,
)


def get_visible_dpps_for_student(student, now=None):
    if not student:
        return DPP.objects.none()
    now = now or timezone.now()
    return (
        DPP.objects.filter(
            is_published=True,
            batches__students=student,
        )
        .filter(Q(visible_from__isnull=True) | Q(visible_from__lte=now))
        .filter(Q(visible_until__isnull=True) | Q(visible_until__gte=now))
        .select_related('chapter__subject')
        .distinct()
    )


def get_exams_for_student(student):
    if not student:
        return OnlineExam.objects.none()
    return (
        OnlineExam.objects.filter(is_published=True)
        .filter(Q(batches__students=student) | Q(students=student))
        .select_related('template')
        .distinct()
        .order_by('-window_start')
    )


def _require_student(request):
    if getattr(request.user, 'role', '') != User.ROLE_STUDENT:
        return None, HttpResponseForbidden('Forbidden')
    student = getattr(request.user, 'student_profile', None)
    if not student:
        return None, HttpResponseForbidden('Forbidden')
    return student, None


@login_required(login_url='/exam/login/')
def student_dpp_list(request):
    student, err = _require_student(request)
    if err:
        return err
    dpps = get_visible_dpps_for_student(student)
    return render(request, 'exams/dpp_list.html', {'dpps': dpps, 'student': student})


@login_required(login_url='/exam/login/')
def student_dpp_detail(request, pk):
    student, err = _require_student(request)
    if err:
        return err
    dpp = get_object_or_404(get_visible_dpps_for_student(student), pk=pk)
    questions_qs = dpp.questions.filter(status='ready').order_by('pk')
    questions_payload = []
    for idx, q in enumerate(questions_qs, start=1):
        item = {
            'num': idx,
            'id': q.pk,
            'topic': q.topic,
            'difficulty': q.get_difficulty_display(),
            'question_type': q.question_type,
            'text': q.text,
            'image_url': reverse('exam_question_image', args=[q.pk]) if q.image else '',
            'options': q.options if q.question_type == 'single' else {},
        }
        if dpp.show_solutions:
            item['correct_answer'] = q.correct_answer
            item['solution'] = q.solution
        questions_payload.append(item)

    return render(request, 'exams/dpp_detail.html', {
        'dpp': dpp,
        'questions': questions_payload,
        'show_solutions': dpp.show_solutions,
        'student': student,
    })


@login_required(login_url='/exam/login/')
def student_my_photo(request):
    student, err = _require_student(request)
    if err:
        return err
    if not student.photo or not student.photo.name:
        raise Http404('No photo')
    try:
        file_obj = student.photo.open('rb')
    except (FileNotFoundError, OSError):
        raise Http404('No photo')
    ctype, _ = mimetypes.guess_type(student.photo.name)
    return FileResponse(file_obj, content_type=ctype or 'image/jpeg')


@login_required(login_url='/exam/login/')
def student_question_image(request, pk):
    student, err = _require_student(request)
    if err:
        return err
    q = get_object_or_404(Question, pk=pk)
    if not q.image or not q.image.name:
        raise Http404('No image')
    allowed = (
        get_visible_dpps_for_student(student).filter(questions=q).exists()
        or ExamAttempt.objects.filter(student=student, online_exam__questions=q).exists()
    )
    if not allowed:
        return HttpResponseForbidden('Forbidden')
    try:
        file_obj = q.image.open('rb')
    except (FileNotFoundError, OSError):
        raise Http404('No image')
    ctype, _ = mimetypes.guess_type(q.image.name)
    return FileResponse(file_obj, content_type=ctype or 'image/png')


def _extend_session_for_attempt(request, attempt):
    """Extend student session to cover remaining exam time + 600s, never shorter than SESSION_COOKIE_AGE."""
    if not attempt or attempt.status != ExamAttempt.STATUS_IN_PROGRESS:
        return
    remaining = max(0, int((attempt.server_end_time - timezone.now()).total_seconds()))
    default_age = int(getattr(settings, 'SESSION_COOKIE_AGE', 7200))
    request.session.set_expiry(max(default_age, remaining + 600))


def _finalize_attempt_submission(attempt, auto_submitted=False):
    if attempt.status == ExamAttempt.STATUS_SUBMITTED:
        return attempt
    now = timezone.now()
    attempt.status = ExamAttempt.STATUS_SUBMITTED
    attempt.submitted_at = min(now, attempt.server_end_time)
    attempt.auto_submitted = auto_submitted
    attempt.save(update_fields=['status', 'submitted_at', 'auto_submitted'])
    from .scoring import score_attempt
    score_attempt(attempt)
    return attempt


def start_or_resume_attempt(exam, student):
    """Create or resume an ExamAttempt. Enforces window and late entry limit on new attempts."""
    now = timezone.now()
    existing = ExamAttempt.objects.filter(online_exam=exam, student=student).first()
    if existing:
        if existing.status == ExamAttempt.STATUS_IN_PROGRESS and now >= existing.server_end_time:
            _finalize_attempt_submission(existing, auto_submitted=True)
        return existing, None

    if now < exam.window_start:
        return None, 'This exam has not started yet.'
    if now > exam.window_end:
        return None, 'The exam window has already closed.'
    late_cutoff = exam.window_start + timedelta(minutes=exam.late_entry_minutes)
    if now > late_cutoff:
        return None, 'Late entry window has closed for this exam.'

    server_end = min(now + timedelta(minutes=exam.duration_minutes), exam.window_end)
    if server_end <= now:
        return None, 'The exam window has already closed.'

    eqs = list(
        exam.exam_questions.select_related('question__chapter__subject')
        .filter(question__status=Question.STATUS_READY)
        .order_by('order', 'id')
    )
    sec_order = {}
    for idx, sec in enumerate(exam.template.sections.all()):
        sec_order.setdefault(sec.subject_id, idx)

    grouped = {}
    for eq in eqs:
        grouped.setdefault(eq.question.chapter.subject_id, []).append(eq.question)

    ordered_questions = []
    for subj_id in sorted(grouped.keys(), key=lambda sid: sec_order.get(sid, 999)):
        q_list = grouped[subj_id]
        if exam.shuffle_questions:
            random.shuffle(q_list)
        ordered_questions.extend(q_list)

    question_order = [q.pk for q in ordered_questions]
    option_orders = {}
    for q in ordered_questions:
        if q.question_type == Question.TYPE_SINGLE:
            keys = ['A', 'B', 'C', 'D']
            if exam.shuffle_options:
                random.shuffle(keys)
            option_orders[str(q.pk)] = keys

    with transaction.atomic():
        attempt = ExamAttempt.objects.create(
            online_exam=exam,
            student=student,
            status=ExamAttempt.STATUS_IN_PROGRESS,
            started_at=now,
            server_end_time=server_end,
            question_order=question_order,
            option_orders=option_orders,
        )
        AttemptAnswer.objects.bulk_create([
            AttemptAnswer(attempt=attempt, question_id=qid, state=AttemptAnswer.STATE_NOT_VISITED)
            for qid in question_order
        ])
    return attempt, None


def enqueue_and_try_admit(exam, student):
    """Database-backed FIFO waiting room using row locks (no Redis).

    Returns (admitted_bool, position_int_or_0, error_msg_or_None).
    """
    now = timezone.now()
    if now < exam.window_start:
        return False, 0, 'This exam has not started yet.'
    if now > exam.window_end:
        return False, 0, 'The exam window has already closed.'
    late_cutoff = exam.window_start + timedelta(minutes=exam.late_entry_minutes)
    if now > late_cutoff and not ExamQueueEntry.objects.filter(online_exam=exam, student=student).exists():
        return False, 0, 'Late entry window has closed for this exam.'

    max_per_min = max(1, int(getattr(settings, 'MAX_STARTS_PER_MINUTE', 30)))

    with transaction.atomic():
        locked_exam = OnlineExam.objects.select_for_update().get(pk=exam.pk)
        entry, _ = ExamQueueEntry.objects.get_or_create(
            online_exam=locked_exam,
            student=student,
            defaults={'status': ExamQueueEntry.STATUS_WAITING},
        )
        if entry.status == ExamQueueEntry.STATUS_ADMITTED:
            return True, 0, None

        one_min_ago = now - timedelta(minutes=1)
        recent_admits = ExamQueueEntry.objects.filter(
            online_exam=locked_exam,
            status=ExamQueueEntry.STATUS_ADMITTED,
            admitted_at__gte=one_min_ago,
        ).count()
        slots = max(0, max_per_min - recent_admits)

        if slots > 0:
            to_admit = list(
                ExamQueueEntry.objects.filter(
                    online_exam=locked_exam,
                    status=ExamQueueEntry.STATUS_WAITING,
                )
                .order_by('queued_at', 'id')[:slots]
            )
            admitted_ids = [e.pk for e in to_admit]
            if admitted_ids:
                ExamQueueEntry.objects.filter(pk__in=admitted_ids).update(
                    status=ExamQueueEntry.STATUS_ADMITTED,
                    admitted_at=now,
                )
            if entry.pk in admitted_ids:
                return True, 0, None

        ahead = ExamQueueEntry.objects.filter(
            online_exam=locked_exam,
            status=ExamQueueEntry.STATUS_WAITING,
        ).filter(
            Q(queued_at__lt=entry.queued_at) | Q(queued_at=entry.queued_at, id__lte=entry.pk)
        ).count()
        return False, ahead, None


@login_required(login_url='/exam/login/')
def student_exam_instructions(request, pk):
    student, err = _require_student(request)
    if err:
        return err
    exam = get_object_or_404(get_exams_for_student(student), pk=pk)
    existing = ExamAttempt.objects.filter(online_exam=exam, student=student).first()
    if existing and existing.status == ExamAttempt.STATUS_IN_PROGRESS:
        return redirect('exam_take', pk=exam.pk)
    if existing and existing.status == ExamAttempt.STATUS_SUBMITTED:
        messages.info(request, 'You have already submitted this exam.')
        return redirect('exam_home')

    sections = exam.template.sections.select_related('subject').all()
    if request.method == 'POST':
        if request.POST.get('declaration') != '1':
            messages.error(request, 'Please accept the declaration before starting the exam.')
        else:
            admitted, _, error_msg = enqueue_and_try_admit(exam, student)
            if error_msg:
                messages.error(request, error_msg)
            elif admitted:
                attempt, start_err = start_or_resume_attempt(exam, student)
                if start_err:
                    messages.error(request, start_err)
                else:
                    _extend_session_for_attempt(request, attempt)
                    return redirect('exam_take', pk=exam.pk)
            else:
                return redirect('exam_waiting_room', pk=exam.pk)

    return render(request, 'exams/exam_instructions.html', {
        'exam': exam,
        'sections': sections,
        'student': student,
    })


@login_required(login_url='/exam/login/')
def student_exam_waiting_room(request, pk):
    student, err = _require_student(request)
    if err:
        return err
    exam = get_object_or_404(get_exams_for_student(student), pk=pk)
    existing = ExamAttempt.objects.filter(online_exam=exam, student=student).first()
    if existing:
        return redirect('exam_take', pk=exam.pk)

    admitted, position, error_msg = enqueue_and_try_admit(exam, student)
    if error_msg:
        messages.error(request, error_msg)
        return redirect('exam_instructions', pk=exam.pk)
    if admitted:
        attempt, start_err = start_or_resume_attempt(exam, student)
        if start_err:
            messages.error(request, start_err)
            return redirect('exam_instructions', pk=exam.pk)
        _extend_session_for_attempt(request, attempt)
        return redirect('exam_take', pk=exam.pk)

    return render(request, 'exams/waiting_room.html', {
        'exam': exam,
        'student': student,
        'position': position,
        'max_per_min': getattr(settings, 'MAX_STARTS_PER_MINUTE', 30),
    })


@login_required(login_url='/exam/login/')
def student_exam_waiting_status(request, pk):
    student, err = _require_student(request)
    if err:
        return err
    exam = get_object_or_404(get_exams_for_student(student), pk=pk)
    existing = ExamAttempt.objects.filter(online_exam=exam, student=student).first()
    if existing:
        return JsonResponse({'admitted': True, 'redirect_url': reverse('exam_take', args=[exam.pk])})

    admitted, position, error_msg = enqueue_and_try_admit(exam, student)
    if error_msg:
        return JsonResponse({'admitted': False, 'error': error_msg}, status=400)
    if admitted:
        attempt, start_err = start_or_resume_attempt(exam, student)
        if start_err:
            return JsonResponse({'admitted': False, 'error': start_err}, status=400)
        _extend_session_for_attempt(request, attempt)
        return JsonResponse({'admitted': True, 'redirect_url': reverse('exam_take', args=[exam.pk])})

    return JsonResponse({'admitted': False, 'position': position})


@login_required(login_url='/exam/login/')
def student_exam_take(request, pk):
    student, err = _require_student(request)
    if err:
        return err
    exam = get_object_or_404(get_exams_for_student(student), pk=pk)
    attempt = ExamAttempt.objects.filter(online_exam=exam, student=student).first()
    if not attempt:
        return redirect('exam_instructions', pk=exam.pk)

    now = timezone.now()
    if attempt.status == ExamAttempt.STATUS_IN_PROGRESS and now >= attempt.server_end_time:
        _finalize_attempt_submission(attempt, auto_submitted=True)

    if attempt.status == ExamAttempt.STATUS_SUBMITTED:
        messages.info(request, 'This exam has been submitted.')
        return redirect('exam_home')

    _extend_session_for_attempt(request, attempt)

    answers_by_qid = {
        a.question_id: a
        for a in attempt.answers.select_related('question__chapter__subject').all()
    }

    # Build payload in attempt.question_order — NEVER include correct_answer or solution
    questions_data = []
    subjects_seen = []
    subjects_set = set()
    for idx, qid in enumerate(attempt.question_order, start=1):
        ans = answers_by_qid.get(qid)
        if not ans:
            continue
        q = ans.question
        subj_name = q.chapter.subject.name
        if subj_name not in subjects_set:
            subjects_set.add(subj_name)
            subjects_seen.append(subj_name)

        opts_list = []
        if q.question_type == Question.TYPE_SINGLE:
            order_keys = attempt.option_orders.get(str(q.pk), ['A', 'B', 'C', 'D'])
            for k in order_keys:
                opts_list.append({'key': k, 'text': (q.options or {}).get(k, '')})

        questions_data.append({
            'num': idx,
            'id': q.pk,
            'subject': subj_name,
            'question_type': q.question_type,
            'text': q.text,
            'image_url': reverse('exam_question_image', args=[q.pk]) if q.image else '',
            'options': opts_list,
            'selected_answer': ans.selected_answer,
            'state': ans.state,
            'time_spent_seconds': ans.time_spent_seconds,
        })

    remaining_seconds = max(0, int((attempt.server_end_time - now).total_seconds()))

    return render(request, 'exams/exam_cbt.html', {
        'exam': exam,
        'attempt': attempt,
        'student': student,
        'has_photo': bool(student.photo),
        'subjects_json': json.dumps(subjects_seen),
        'questions_json': json.dumps(questions_data),
        'remaining_seconds': remaining_seconds,
        'server_end_iso': attempt.server_end_time.isoformat(),
    })


def _apply_autosave_items(attempt, items):
    """Validate and apply autosave answer items to an ExamAttempt."""
    valid_states = {c[0] for c in AttemptAnswer.STATE_CHOICES}
    saved_ids = []
    with transaction.atomic():
        for item in items:
            if not isinstance(item, dict):
                continue
            qid = item.get('question_id')
            if not qid:
                continue
            ans = AttemptAnswer.objects.filter(attempt=attempt, question_id=qid).first()
            if not ans:
                continue
            selected = str(item.get('selected_answer', ans.selected_answer) or '').strip()[:50]
            state = item.get('state', ans.state)
            if state not in valid_states:
                state = ans.state
            try:
                delta = int(item.get('delta_seconds', 0) or 0)
            except (TypeError, ValueError):
                delta = 0
            if delta < 0:
                delta = 0
            delta = min(delta, 600)

            ans.selected_answer = selected
            ans.state = state
            ans.time_spent_seconds = ans.time_spent_seconds + delta
            ans.save(update_fields=['selected_answer', 'state', 'time_spent_seconds', 'updated_at'])

            QuestionVisitEvent.objects.create(
                attempt=attempt,
                question_id=qid,
                duration_seconds=delta,
                action=str(item.get('action', 'autosave'))[:30],
            )
            saved_ids.append(qid)
    return saved_ids


@login_required(login_url='/exam/login/')
@require_POST
def student_exam_autosave(request, pk):
    student, err = _require_student(request)
    if err:
        return err
    exam = get_object_or_404(get_exams_for_student(student), pk=pk)
    attempt = get_object_or_404(ExamAttempt, online_exam=exam, student=student)

    now = timezone.now()
    if attempt.status == ExamAttempt.STATUS_SUBMITTED:
        return JsonResponse({'status': 'submitted', 'auto_submitted': attempt.auto_submitted})
    if now > attempt.server_end_time + timedelta(seconds=5):
        _finalize_attempt_submission(attempt, auto_submitted=True)
        return JsonResponse({'status': 'submitted', 'auto_submitted': True})

    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    items = payload.get('items')
    if not isinstance(items, list):
        items = [payload]

    saved_ids = _apply_autosave_items(attempt, items)
    remaining_seconds = max(0, int((attempt.server_end_time - now).total_seconds()))
    return JsonResponse({
        'status': 'ok',
        'saved': saved_ids,
        'remaining_seconds': remaining_seconds,
    })


@login_required(login_url='/exam/login/')
@require_POST
def student_exam_tab_switch(request, pk):
    student, err = _require_student(request)
    if err:
        return err
    exam = get_object_or_404(get_exams_for_student(student), pk=pk)
    attempt = get_object_or_404(ExamAttempt, online_exam=exam, student=student)
    if attempt.status == ExamAttempt.STATUS_SUBMITTED:
        return JsonResponse({'status': 'submitted'})

    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        payload = {}

    event = {
        'at': timezone.now().isoformat(),
        'reason': str(payload.get('reason', 'visibilitychange'))[:40],
    }
    with transaction.atomic():
        locked = ExamAttempt.objects.select_for_update().get(pk=attempt.pk)
        events = list(locked.tab_switch_events or [])
        events.append(event)
        locked.tab_switch_count = (locked.tab_switch_count or 0) + 1
        locked.tab_switch_events = events[-100:]
        locked.save(update_fields=['tab_switch_count', 'tab_switch_events'])

    return JsonResponse({'status': 'ok', 'tab_switch_count': locked.tab_switch_count})


@login_required(login_url='/exam/login/')
@require_POST
def student_exam_submit(request, pk):
    student, err = _require_student(request)
    if err:
        return err
    exam = get_object_or_404(get_exams_for_student(student), pk=pk)
    attempt = get_object_or_404(ExamAttempt, online_exam=exam, student=student)
    now = timezone.now()

    if attempt.status != ExamAttempt.STATUS_SUBMITTED and now <= attempt.server_end_time + timedelta(seconds=30):
        pending_raw = request.POST.get('pending_items', '').strip()
        if pending_raw:
            try:
                pending_items = json.loads(pending_raw)
                if isinstance(pending_items, list):
                    _apply_autosave_items(attempt, pending_items)
            except (json.JSONDecodeError, TypeError):
                pass

    is_auto = request.POST.get('auto') == '1' or now >= attempt.server_end_time
    _finalize_attempt_submission(attempt, auto_submitted=is_auto)
    messages.success(request, f'Exam "{exam.title}" submitted successfully.')
    return redirect('exam_home')


@login_required(login_url='/exam/login/')
def student_exam_result(request, pk):
    student, err = _require_student(request)
    if err:
        return err
    exam = get_object_or_404(get_exams_for_student(student), pk=pk)
    if not exam.result_released:
        messages.warning(request, 'Results have not been released for this exam yet.')
        return redirect('exam_home')

    attempt = get_object_or_404(
        ExamAttempt,
        online_exam=exam,
        student=student,
        status=ExamAttempt.STATUS_SUBMITTED,
    )

    rules = {
        (sec.subject_id, sec.question_type): sec
        for sec in exam.template.sections.select_related('subject').all()
    }
    answers_by_qid = {
        a.question_id: a
        for a in attempt.answers.select_related('question__chapter__subject').all()
    }
    visit_events = list(attempt.visit_events.select_related('question__chapter__subject').all())
    visit_counts = {}
    for ev in visit_events:
        visit_counts[ev.question_id] = visit_counts.get(ev.question_id, 0) + 1

    from decimal import Decimal
    max_score = Decimal('0.00')
    positive_marks = Decimal('0.00')
    marks_lost = Decimal('0.00')
    attempted = 0
    correct_count = 0
    wrong_count = 0
    total_time = 0

    subject_stats = {}
    diff_stats = {
        'easy': {'label': 'Easy', 'total': 0, 'attempted': 0, 'correct': 0, 'time': 0},
        'medium': {'label': 'Medium', 'total': 0, 'attempted': 0, 'correct': 0, 'time': 0},
        'hard': {'label': 'Hard', 'total': 0, 'attempted': 0, 'correct': 0, 'time': 0},
    }
    quality_counts = {'perfect': 0, 'overtime': 0, 'wasted': 0, 'confused': 0}
    questions_review = []
    qnum_by_id = {}

    for idx, qid in enumerate(attempt.question_order, start=1):
        ans = answers_by_qid.get(qid)
        if not ans:
            continue
        q = ans.question
        qnum_by_id[q.pk] = idx
        subj = q.chapter.subject
        sec = rules.get((subj.pk, q.question_type))
        q_max = sec.marks_correct if sec else Decimal('4.00')
        max_score += q_max
        total_time += ans.time_spent_seconds

        s_entry = subject_stats.setdefault(subj.name, {
            'subject': subj.name, 'total': 0, 'attempted': 0, 'correct': 0, 'wrong': 0,
            'score': Decimal('0.00'), 'max_score': Decimal('0.00'), 'time': 0,
        })
        s_entry['total'] += 1
        s_entry['max_score'] += q_max
        s_entry['score'] += ans.marks_awarded
        s_entry['time'] += ans.time_spent_seconds

        d_entry = diff_stats[q.difficulty]
        d_entry['total'] += 1
        d_entry['time'] += ans.time_spent_seconds

        if ans.is_correct is not None:
            attempted += 1
            s_entry['attempted'] += 1
            d_entry['attempted'] += 1
            if ans.is_correct:
                correct_count += 1
                s_entry['correct'] += 1
                d_entry['correct'] += 1
                positive_marks += ans.marks_awarded
            else:
                wrong_count += 1
                s_entry['wrong'] += 1
                marks_lost += abs(ans.marks_awarded)

        vcount = visit_counts.get(q.pk, 0)
        is_confused = vcount >= 2 or ans.state in (AttemptAnswer.STATE_MARKED, AttemptAnswer.STATE_ANSWERED_MARKED)
        if is_confused:
            quality_counts['confused'] += 1
        if ans.is_correct is True and ans.time_spent_seconds <= q.ideal_seconds:
            quality_tag = 'Perfect'
            quality_counts['perfect'] += 1
        elif ans.is_correct is True and ans.time_spent_seconds > q.ideal_seconds:
            quality_tag = 'Overtime'
            quality_counts['overtime'] += 1
        elif ans.is_correct is False:
            quality_tag = 'Wasted'
            quality_counts['wasted'] += 1
        else:
            quality_tag = 'Confused' if is_confused else 'Skipped'

        questions_review.append({
            'num': idx,
            'subject': subj.name,
            'chapter': q.chapter.name,
            'difficulty': q.get_difficulty_display(),
            'question_type': q.question_type,
            'text': q.text,
            'options': q.options if q.question_type == Question.TYPE_SINGLE else {},
            'selected_answer': ans.selected_answer,
            'correct_answer': q.correct_answer,
            'is_correct': ans.is_correct,
            'marks_awarded': ans.marks_awarded,
            'time_spent': ans.time_spent_seconds,
            'ideal_seconds': q.ideal_seconds,
            'quality_tag': quality_tag,
            'solution': q.solution,
        })

    for s_entry in subject_stats.values():
        s_entry['accuracy'] = round((s_entry['correct'] / s_entry['attempted']) * 100, 1) if s_entry['attempted'] else 0.0
    for d_entry in diff_stats.values():
        d_entry['accuracy'] = round((d_entry['correct'] / d_entry['attempted']) * 100, 1) if d_entry['attempted'] else 0.0

    accuracy = round((correct_count / attempted) * 100, 1) if attempted else 0.0
    journey = [
        {
            'qnum': qnum_by_id.get(ev.question_id, '?'),
            'subject': ev.question.chapter.subject.name,
            'action': ev.action,
            'duration': ev.duration_seconds,
            'at': ev.entered_at,
        }
        for ev in visit_events
    ]

    return render(request, 'exams/result_detail.html', {
        'exam': exam,
        'attempt': attempt,
        'student': student,
        'score': attempt.total_score or Decimal('0.00'),
        'max_score': max_score,
        'attempted': attempted,
        'total_questions': len(questions_review),
        'correct_count': correct_count,
        'wrong_count': wrong_count,
        'accuracy': accuracy,
        'positive_marks': positive_marks,
        'marks_lost': marks_lost,
        'total_time': total_time,
        'subject_stats': list(subject_stats.values()),
        'diff_stats': list(diff_stats.values()),
        'quality_counts': quality_counts,
        'journey': journey,
        'questions_review': questions_review,
    })


@login_required(login_url='/exam/login/')
def student_overall_analysis(request):
    student, err = _require_student(request)
    if err:
        return err

    attempts = list(
        ExamAttempt.objects.filter(
            student=student,
            status=ExamAttempt.STATUS_SUBMITTED,
            online_exam__result_released=True,
        )
        .select_related('online_exam__template')
        .order_by('submitted_at', 'id')
    )

    trend = []
    for att in attempts:
        max_score = float(att.online_exam.template.total_marks() or 0)
        score = float(att.total_score or 0)
        ans_qs = att.answers.all()
        attempted = ans_qs.filter(is_correct__isnull=False).count()
        correct = ans_qs.filter(is_correct=True).count()
        acc = round((correct / attempted) * 100, 1) if attempted else 0.0
        pct = round((score / max_score) * 100, 1) if max_score else 0.0
        trend.append({
            'exam_id': att.online_exam_id,
            'title': att.online_exam.title,
            'date': att.submitted_at,
            'score': score,
            'max_score': max_score,
            'percentage': pct,
            'accuracy': acc,
        })

    # Weak chapters from student's own released attempts only
    chapter_map = {}
    all_answers = AttemptAnswer.objects.filter(
        attempt__in=attempts,
        is_correct__isnull=False,
    ).select_related('question__chapter__subject')

    for ans in all_answers:
        ch = ans.question.chapter
        entry = chapter_map.setdefault(ch.pk, {
            'chapter': ch.name,
            'subject': ch.subject.name,
            'attempted': 0,
            'correct': 0,
            'marks_lost': 0.0,
        })
        entry['attempted'] += 1
        if ans.is_correct:
            entry['correct'] += 1
        else:
            entry['marks_lost'] += float(abs(ans.marks_awarded))

    weak_chapters = []
    for entry in chapter_map.values():
        entry['accuracy'] = round((entry['correct'] / entry['attempted']) * 100, 1) if entry['attempted'] else 0.0
        weak_chapters.append(entry)
    weak_chapters.sort(key=lambda x: (x['accuracy'], -x['marks_lost']))

    return render(request, 'exams/overall_analysis.html', {
        'student': student,
        'trend': trend,
        'weak_chapters': weak_chapters,
    })


@login_required(login_url='/exam/login/')
def student_exam_analytics(request, pk):
    """Full visual test-analysis dashboard populated strictly with real attempt data."""
    student, err = _require_student(request)
    if err:
        return err
    exam = get_object_or_404(get_exams_for_student(student), pk=pk)
    if not exam.result_released:
        messages.warning(request, 'Results have not been released for this exam yet.')
        return redirect('exam_home')

    attempt = get_object_or_404(
        ExamAttempt,
        online_exam=exam,
        student=student,
        status=ExamAttempt.STATUS_SUBMITTED,
    )

    from decimal import Decimal
    rules = {
        (sec.subject_id, sec.question_type): sec
        for sec in exam.template.sections.select_related('subject').all()
    }
    answers_by_qid = {
        a.question_id: a
        for a in attempt.answers.select_related('question__chapter__subject').all()
    }
    visit_events = list(attempt.visit_events.select_related('question__chapter__subject').all())

    def _fmt_time(sec):
        sec = int(sec or 0)
        if sec <= 0:
            return '-'
        m, s = divmod(sec, 60)
        return f"{m}m {s:02d}s" if m else f"{s}s"

    max_score = Decimal('0.00')
    positive_marks = Decimal('0.00')
    marks_lost = Decimal('0.00')
    attempted = 0
    correct_count = 0
    wrong_count = 0
    not_visited_count = 0
    total_time_sec = 0
    time_correct_sec = 0
    time_wrong_sec = 0
    time_unattempted_sec = 0

    subject_order = []
    subject_map = {}
    diff_totals = {
        'easy': {'label': 'Easy', 'correct': 0, 'wrong': 0, 'unattempted': 0},
        'medium': {'label': 'Moderate', 'correct': 0, 'wrong': 0, 'unattempted': 0},
        'hard': {'label': 'Tough', 'correct': 0, 'wrong': 0, 'unattempted': 0},
    }
    painful_questions = []
    breakdown_rows = []
    q_grids = {}
    qnum_by_id = {}
    qstatus_by_id = {}

    for idx, qid in enumerate(attempt.question_order, start=1):
        ans = answers_by_qid.get(qid)
        if not ans:
            continue
        q = ans.question
        qnum_by_id[q.pk] = idx
        subj_name = q.chapter.subject.name
        if subj_name not in subject_map:
            subject_order.append(subj_name)
            subject_map[subj_name] = {
                'name': subj_name,
                'score': Decimal('0.00'),
                'max_score': Decimal('0.00'),
                'potential_gain': Decimal('0.00'),
                'total': 0,
                'correct': 0,
                'wrong': 0,
                'not_attempted': 0,
                'not_visited': 0,
                'time_sec': 0,
                'perfect': 0,
                'wasted': 0,
                'overtime': 0,
                'confused': 0,
                'diff': {
                    'easy': {'correct': 0, 'wrong': 0, 'unattempted': 0, 'total': 0},
                    'medium': {'correct': 0, 'wrong': 0, 'unattempted': 0, 'total': 0},
                    'hard': {'correct': 0, 'wrong': 0, 'unattempted': 0, 'total': 0},
                },
            }
            q_grids[subj_name] = {'single': [], 'numerical': []}

        sm = subject_map[subj_name]
        sec = rules.get((q.chapter.subject_id, q.question_type))
        q_max = sec.marks_correct if sec else Decimal('4.00')
        max_score += q_max
        sm['max_score'] += q_max
        sm['total'] += 1
        sm['score'] += ans.marks_awarded
        sm['time_sec'] += ans.time_spent_seconds
        total_time_sec += ans.time_spent_seconds

        d_key = q.difficulty if q.difficulty in ('easy', 'medium', 'hard') else 'medium'
        sm['diff'][d_key]['total'] += 1

        if ans.state == AttemptAnswer.STATE_NOT_VISITED:
            not_visited_count += 1
            sm['not_visited'] += 1

        if ans.is_correct is True:
            attempted += 1
            correct_count += 1
            sm['correct'] += 1
            positive_marks += ans.marks_awarded
            time_correct_sec += ans.time_spent_seconds
            sm['diff'][d_key]['correct'] += 1
            diff_totals[d_key]['correct'] += 1
            st_code = 'C'
            eval_sym = '✓'
            st_label = 'Answered'
        elif ans.is_correct is False:
            attempted += 1
            wrong_count += 1
            sm['wrong'] += 1
            loss = abs(ans.marks_awarded)
            marks_lost += loss
            sm['potential_gain'] += q_max + loss
            time_wrong_sec += ans.time_spent_seconds
            sm['diff'][d_key]['wrong'] += 1
            diff_totals[d_key]['wrong'] += 1
            st_code = 'W'
            eval_sym = '✗'
            st_label = 'Answered'
        else:
            sm['not_attempted'] += 1
            time_unattempted_sec += ans.time_spent_seconds
            sm['diff'][d_key]['unattempted'] += 1
            diff_totals[d_key]['unattempted'] += 1
            st_code = 'S'
            eval_sym = '-'
            st_label = 'Not Answered'

        qstatus_by_id[q.pk] = st_code
        q_grids[subj_name][q.question_type].append({'num': idx, 'status': st_code})

        if ans.is_correct is True and ans.time_spent_seconds <= q.ideal_seconds:
            ov = 'Perfect'
            sm['perfect'] += 1
        elif ans.is_correct is True and ans.time_spent_seconds > q.ideal_seconds:
            ov = 'Overtime'
            sm['overtime'] += 1
        elif ans.is_correct is False and ans.time_spent_seconds > q.ideal_seconds:
            ov = 'Overtime'
            sm['overtime'] += 1
        elif ans.is_correct is False:
            ov = 'Wasted'
            sm['wasted'] += 1
        elif ans.time_spent_seconds > q.ideal_seconds or ans.state in (
            AttemptAnswer.STATE_MARKED, AttemptAnswer.STATE_ANSWERED_MARKED
        ):
            ov = 'Confused'
            sm['confused'] += 1
        else:
            ov = '-'

        diff_label = {'easy': 'Easy', 'medium': 'Moderate', 'hard': 'Tough'}[d_key]
        if ans.is_correct is False or ov in ('Overtime', 'Wasted'):
            painful_questions.append({
                'num': idx,
                'subject': subj_name,
                'topic': q.topic or q.chapter.name,
                'difficulty': diff_label,
                'time_str': _fmt_time(ans.time_spent_seconds),
                'issue': ov if ov != '-' else 'Wrong',
            })

        breakdown_rows.append({
            'num': idx,
            'subject': subj_name,
            'chapter': q.chapter.name,
            'topic': q.topic or '-',
            'difficulty': diff_label,
            'time_str': _fmt_time(ans.time_spent_seconds),
            'status': st_label,
            'eval': eval_sym,
            'overview': ov,
        })

    subjects_list = []
    for sname in subject_order:
        sm = subject_map[sname]
        att_s = sm['correct'] + sm['wrong']
        sm['attempted'] = att_s
        sm['accuracy'] = round((sm['correct'] / att_s) * 100, 2) if att_s else 0.0
        sm['time_mins'] = round(sm['time_sec'] / 60, 1)
        sm['actual_pct'] = round((float(sm['score']) / float(sm['max_score'])) * 100, 1) if sm['max_score'] else 0.0
        sm['potential_score'] = sm['score'] + sm['potential_gain']
        sm['potential_pct'] = min(100.0, round((float(sm['potential_score']) / float(sm['max_score'])) * 100, 1)) if sm['max_score'] else 0.0
        subjects_list.append(sm)

    total_score = attempt.total_score or Decimal('0.00')
    overall_potential = total_score + sum((s['potential_gain'] for s in subjects_list), Decimal('0.00'))
    overall_actual_pct = max(0.0, round((float(total_score) / float(max_score)) * 100, 1)) if max_score else 0.0
    overall_potential_pct = min(100.0, round((float(overall_potential) / float(max_score)) * 100, 1)) if max_score else 0.0
    accuracy = round((correct_count / attempted) * 100, 2) if attempted else 0.0

    # Time Journey in 30-min slots based on QuestionVisitEvent timestamps
    slot_len = 30
    num_slots = max(1, (exam.duration_minutes + slot_len - 1) // slot_len)
    time_slots = [
        {'label': f"{i*slot_len}-{(i+1)*slot_len}M", 'correct': 0, 'wrong': 0, 'total': 0}
        for i in range(num_slots)
    ]
    seen_q_in_slot = set()
    for ev in visit_events:
        if ev.question_id in seen_q_in_slot:
            continue
        st_code = qstatus_by_id.get(ev.question_id)
        if st_code not in ('C', 'W'):
            continue
        seen_q_in_slot.add(ev.question_id)
        elapsed_min = max(0, int((ev.entered_at - attempt.started_at).total_seconds() // 60))
        slot_idx = min(num_slots - 1, elapsed_min // slot_len)
        if st_code == 'C':
            time_slots[slot_idx]['correct'] += 1
        else:
            time_slots[slot_idx]['wrong'] += 1
        time_slots[slot_idx]['total'] += 1

    # Question Journey per subject from QuestionVisitEvent
    journey_by_subject = {sname: [] for sname in subject_order}
    visited_seen = set()
    for ev in visit_events:
        sname = ev.question.chapter.subject.name
        if sname not in journey_by_subject:
            continue
        revisit = ev.question_id in visited_seen
        visited_seen.add(ev.question_id)
        journey_by_subject[sname].append({
            'num': qnum_by_id.get(ev.question_id, '?'),
            'status': qstatus_by_id.get(ev.question_id, 'S'),
            'revisit': revisit,
        })

    totals_attempt = {
        'perfect': sum(s['perfect'] for s in subjects_list),
        'wasted': sum(s['wasted'] for s in subjects_list),
        'overtime': sum(s['overtime'] for s in subjects_list),
        'confused': sum(s['confused'] for s in subjects_list),
    }
    max_bar_val = max(
        [1] + [s[k] for s in subjects_list for k in ('perfect', 'wasted', 'overtime', 'confused')]
    )
    max_diff_val = max(
        [1] + [d[k] for d in diff_totals.values() for k in ('correct', 'wrong', 'unattempted')]
    )

    return render(request, 'exams/result_analytics.html', {
        'exam': exam,
        'attempt': attempt,
        'student': student,
        'total_score': total_score,
        'max_score': max_score,
        'overall_potential': overall_potential,
        'overall_actual_pct': overall_actual_pct,
        'overall_potential_pct': overall_potential_pct,
        'attempted': attempted,
        'total_questions': len(breakdown_rows),
        'correct_count': correct_count,
        'wrong_count': wrong_count,
        'not_attempted_count': len(breakdown_rows) - attempted,
        'not_visited_count': not_visited_count,
        'accuracy': accuracy,
        'positive_marks': positive_marks,
        'marks_lost': marks_lost,
        'total_time_mins': round(total_time_sec / 60, 1),
        'time_correct_mins': round(time_correct_sec / 60, 1),
        'time_wrong_mins': round(time_wrong_sec / 60, 1),
        'time_unattempted_mins': round(time_unattempted_sec / 60, 1),
        'subjects_list': subjects_list,
        'totals_attempt': totals_attempt,
        'max_bar_val': max_bar_val,
        'diff_totals': list(diff_totals.values()),
        'max_diff_val': max_diff_val,
        'time_slots': time_slots,
        'journey_json': json.dumps(journey_by_subject),
        'q_grids_json': json.dumps(q_grids),
        'painful_questions': painful_questions,
        'breakdown_rows': breakdown_rows,
    })
