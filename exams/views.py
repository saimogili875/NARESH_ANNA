import io
from decimal import Decimal, InvalidOperation

import openpyxl
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Max
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from django.utils import timezone
from accounts.decorators import admin_faculty_required, admin_required
from accounts.models import AcademicYear, Group, Section
from accounts.student_accounts import bulk_create_student_accounts
from marks.models import Subject
from students.models import Student

from .forms import (
    BatchForm,
    ChapterForm,
    DPPForm,
    ExamTemplateForm,
    ExamTemplateSectionFormSet,
    OnlineExamForm,
    QuestionExcelUploadForm,
    QuestionForm,
)
from .models import (
    AttemptAnswer,
    Batch,
    Chapter,
    DPP,
    ExamAttempt,
    ExamTemplate,
    OnlineExam,
    OnlineExamQuestion,
    Question,
)
from .presets import ensure_jee_main_preset


@admin_faculty_required
def batch_list(request):
    batches = Batch.objects.select_related('academic_year').prefetch_related('students').all()
    return render(request, 'exams/admin/batch_list.html', {'batches': batches})


@admin_required
def batch_builder(request, pk=None):
    batch = get_object_or_404(Batch, pk=pk) if pk else None
    groups = Group.objects.all().order_by('name')
    selected_group_id = request.GET.get('group_id') or request.POST.get('group_id') or ''
    selected_section_id = request.GET.get('section_id') or request.POST.get('section_id') or ''

    if request.method == 'POST':
        form = BatchForm(request.POST, instance=batch)
        if form.is_valid():
            with transaction.atomic():
                batch = form.save()
                add_ids = request.POST.getlist('student_ids')
                if add_ids:
                    students_to_add = Student.objects.filter(pk__in=add_ids, is_active=True)
                    batch.students.add(*students_to_add)
                remove_ids = request.POST.getlist('remove_student_ids')
                if remove_ids:
                    batch.students.remove(*remove_ids)
            messages.success(request, f'Batch "{batch.name}" saved ({batch.students.count()} students).')
            return redirect('exams_admin_batch_edit', pk=batch.pk)
    else:
        form = BatchForm(instance=batch)

    sections = Section.objects.none()
    if selected_group_id:
        sections = Section.objects.filter(group_id=selected_group_id).select_related('group', 'academic_year')

    section_students = Student.objects.none()
    existing_ids = set(batch.students.values_list('pk', flat=True)) if batch else set()
    if selected_section_id:
        section_students = Student.objects.filter(
            section_id=selected_section_id, is_active=True
        ).order_by('admission_number')

    batch_students = (
        batch.students.select_related('section__group').order_by('admission_number')
        if batch else Student.objects.none()
    )

    return render(request, 'exams/admin/batch_builder.html', {
        'batch': batch,
        'form': form,
        'groups': groups,
        'sections': sections,
        'selected_group_id': str(selected_group_id),
        'selected_section_id': str(selected_section_id),
        'section_students': section_students,
        'existing_ids': existing_ids,
        'batch_students': batch_students,
    })


@admin_required
def api_sections_for_group(request):
    group_id = request.GET.get('group_id')
    qs = Section.objects.select_related('group', 'academic_year')
    if group_id:
        qs = qs.filter(group_id=group_id)
    data = [{'id': s.pk, 'label': str(s)} for s in qs.order_by('year', 'name')]
    return JsonResponse({'sections': data})


@admin_required
def api_students_for_section(request):
    section_id = request.GET.get('section_id')
    if not section_id:
        return JsonResponse({'students': []})
    qs = Student.objects.filter(section_id=section_id, is_active=True).select_related('section__group').order_by('admission_number')
    data = [
        {
            'id': s.pk,
            'admission_number': s.admission_number,
            'name': s.name,
            'section': str(s.section or ''),
        }
        for s in qs
    ]
    return JsonResponse({'students': data})


@admin_faculty_required
@require_POST
def api_subject_create(request):
    name = (request.POST.get('name') or '').strip()
    if not name:
        return JsonResponse({'error': 'Subject name is required.'}, status=400)
    if len(name) > 100:
        return JsonResponse({'error': 'Subject name must be 100 characters or fewer.'}, status=400)
    existing = Subject.objects.filter(name__iexact=name).first()
    if existing:
        return JsonResponse({'id': existing.pk, 'name': existing.name, 'created': False})
    subj = Subject.objects.create(name=name)
    return JsonResponse({'id': subj.pk, 'name': subj.name, 'created': True})


@admin_required
@require_POST
def batch_create_accounts_excel(request, pk):
    batch = get_object_or_404(Batch, pk=pk)
    response = bulk_create_student_accounts(
        batch.students.all(),
        filename=f'batch_{batch.pk}_student_accounts.xlsx',
    )
    if response is None:
        messages.warning(request, f'All active students in "{batch.name}" already have login accounts.')
        return redirect('exams_admin_batch_edit', pk=batch.pk)
    return response


@admin_faculty_required
def chapter_list_create(request):
    if request.method == 'POST':
        form = ChapterForm(request.POST)
        if form.is_valid():
            chap = form.save()
            messages.success(request, f'Chapter "{chap}" created.')
            return redirect('exams_admin_chapters')
    else:
        form = ChapterForm()
    chapters = Chapter.objects.select_related('subject').all()
    return render(request, 'exams/admin/chapters.html', {
        'chapters': chapters,
        'form': form,
    })


@admin_faculty_required
def question_list(request):
    qs = Question.objects.select_related('chapter__subject').all()
    subject_id = request.GET.get('subject')
    chapter_id = request.GET.get('chapter')
    difficulty = request.GET.get('difficulty')
    qtype = request.GET.get('question_type')
    status = request.GET.get('status')

    if subject_id:
        qs = qs.filter(chapter__subject_id=subject_id)
    if chapter_id:
        qs = qs.filter(chapter_id=chapter_id)
    if difficulty:
        qs = qs.filter(difficulty=difficulty)
    if qtype:
        qs = qs.filter(question_type=qtype)
    if status:
        qs = qs.filter(status=status)

    paginator = Paginator(qs, 25)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'exams/admin/question_list.html', {
        'page_obj': page_obj,
        'subjects': Subject.objects.all().order_by('name'),
        'chapters': Chapter.objects.select_related('subject').all(),
        'filters': request.GET,
    })


@admin_faculty_required
def question_create(request):
    if request.method == 'POST':
        form = QuestionForm(request.POST, request.FILES)
        if form.is_valid():
            q = form.save(commit=False)
            q.created_by = request.user
            q.save()
            messages.success(request, 'Question saved successfully.')
            return redirect('exams_admin_questions')
    else:
        form = QuestionForm()
    return render(request, 'exams/admin/question_form.html', {
        'form': form,
        'title': 'Add Question',
    })


@admin_faculty_required
def question_edit(request, pk):
    question = get_object_or_404(Question, pk=pk)
    if request.method == 'POST':
        form = QuestionForm(request.POST, request.FILES, instance=question)
        if form.is_valid():
            form.save()
            messages.success(request, 'Question updated successfully.')
            return redirect('exams_admin_questions')
    else:
        form = QuestionForm(instance=question)
    return render(request, 'exams/admin/question_form.html', {
        'form': form,
        'question': question,
        'title': 'Edit Question',
    })


_EXCEL_HEADERS = [
    'subject', 'class_year', 'chapter', 'topic', 'difficulty',
    'question_type', 'text', 'option_a', 'option_b', 'option_c', 'option_d',
    'correct_answer', 'solution', 'ideal_seconds', 'status',
]


def _parse_question_excel(file_obj):
    wb = openpyxl.load_workbook(file_obj, data_only=True)
    ws = wb.active
    rows_iter = ws.iter_rows(values_only=True)
    try:
        raw_headers = [str(h or '').strip().lower() for h in next(rows_iter)]
    except StopIteration:
        return [], [{'row_num': 1, 'errors': ['Empty spreadsheet.']}]

    header_idx = {name: i for i, name in enumerate(raw_headers) if name}
    missing_cols = [c for c in ('subject', 'class_year', 'chapter', 'question_type', 'text', 'correct_answer') if c not in header_idx]
    if missing_cols:
        return [], [{'row_num': 1, 'errors': [f"Missing required column(s): {', '.join(missing_cols)}"]}]

    subjects_by_name = {s.name.strip().lower(): s for s in Subject.objects.all()}
    valid_rows = []
    preview_rows = []

    def get_cell(row, col):
        idx = header_idx.get(col)
        if idx is None or idx >= len(row):
            return ''
        val = row[idx]
        return '' if val is None else str(val).strip()

    for row_num, row in enumerate(rows_iter, start=2):
        if not any(cell is not None and str(cell).strip() != '' for cell in row):
            continue

        errors = []
        subj_name = get_cell(row, 'subject')
        subject = subjects_by_name.get(subj_name.lower())
        if not subject:
            errors.append(f'Unknown subject "{subj_name}".')

        class_year = get_cell(row, 'class_year')
        if class_year not in {'1', '2'}:
            errors.append('class_year must be 1 or 2.')

        chapter_name = get_cell(row, 'chapter')
        if not chapter_name:
            errors.append('chapter is required.')

        topic = get_cell(row, 'topic')
        difficulty = (get_cell(row, 'difficulty') or 'medium').lower()
        if difficulty not in {'easy', 'medium', 'hard'}:
            errors.append('difficulty must be easy, medium, or hard.')

        qtype = (get_cell(row, 'question_type') or 'single').lower()
        if qtype not in {'single', 'numerical'}:
            errors.append('question_type must be single or numerical.')

        text = get_cell(row, 'text')
        if not text:
            errors.append('text is required.')

        opt_a = get_cell(row, 'option_a')
        opt_b = get_cell(row, 'option_b')
        opt_c = get_cell(row, 'option_c')
        opt_d = get_cell(row, 'option_d')
        correct_answer = get_cell(row, 'correct_answer')

        if qtype == 'single':
            if not (opt_a and opt_b and opt_c and opt_d):
                errors.append('Single-choice questions require option_a, option_b, option_c, and option_d.')
            if correct_answer.upper() not in {'A', 'B', 'C', 'D'}:
                errors.append('For single choice, correct_answer must be A, B, C, or D.')
            else:
                correct_answer = correct_answer.upper()
        elif qtype == 'numerical':
            try:
                val = Decimal(correct_answer)
                if not val.is_finite():
                    raise InvalidOperation()
            except (InvalidOperation, ValueError):
                errors.append('For numerical, correct_answer must be a valid number.')

        ideal_raw = get_cell(row, 'ideal_seconds') or '120'
        try:
            ideal_seconds = int(float(ideal_raw))
            if ideal_seconds <= 0:
                raise ValueError()
        except ValueError:
            errors.append('ideal_seconds must be a positive integer.')
            ideal_seconds = 120

        status = (get_cell(row, 'status') or 'ready').lower()
        if status not in {'draft', 'ready'}:
            errors.append('status must be draft or ready.')

        solution = get_cell(row, 'solution')

        parsed = {
            'row_num': row_num,
            'subject_id': subject.pk if subject else None,
            'subject_name': subj_name,
            'class_year': class_year,
            'chapter_name': chapter_name,
            'topic': topic,
            'difficulty': difficulty,
            'question_type': qtype,
            'text': text,
            'options': {'A': opt_a, 'B': opt_b, 'C': opt_c, 'D': opt_d} if qtype == 'single' else {},
            'correct_answer': correct_answer,
            'solution': solution,
            'ideal_seconds': ideal_seconds,
            'status': status,
            'errors': errors,
        }
        preview_rows.append(parsed)
        if not errors:
            valid_rows.append(parsed)

    return valid_rows, preview_rows


@admin_faculty_required
def question_upload_preview(request):
    if request.method == 'POST' and request.POST.get('confirm') == '1':
        valid_rows = request.session.pop('question_upload_rows', None) or []
        if not valid_rows:
            messages.error(request, 'No valid rows queued for import. Please upload an Excel file first.')
            return redirect('exams_admin_question_upload')

        created_count = 0
        with transaction.atomic():
            for item in valid_rows:
                chapter, _ = Chapter.objects.get_or_create(
                    subject_id=item['subject_id'],
                    name=item['chapter_name'],
                    class_year=item['class_year'],
                )
                Question.objects.create(
                    chapter=chapter,
                    topic=item['topic'],
                    difficulty=item['difficulty'],
                    question_type=item['question_type'],
                    text=item['text'],
                    options=item['options'],
                    correct_answer=item['correct_answer'],
                    solution=item['solution'],
                    ideal_seconds=item['ideal_seconds'],
                    status=item['status'],
                    created_by=request.user,
                )
                created_count += 1

        messages.success(request, f'Successfully imported {created_count} question(s).')
        return redirect('exams_admin_questions')

    preview_rows = None
    valid_count = 0
    error_count = 0
    form = QuestionExcelUploadForm(request.POST or None, request.FILES or None)

    if request.method == 'POST' and form.is_valid():
        valid_rows, preview_rows = _parse_question_excel(form.cleaned_data['file'])
        request.session['question_upload_rows'] = valid_rows
        valid_count = len(valid_rows)
        error_count = len([r for r in preview_rows if r['errors']])

    return render(request, 'exams/admin/question_upload.html', {
        'form': form,
        'preview_rows': preview_rows,
        'valid_count': valid_count,
        'error_count': error_count,
    })


@admin_faculty_required
def question_upload_template(request):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Questions'
    ws.append(_EXCEL_HEADERS)
    ws.append([
        'Physics', '1', 'Kinematics', 'Projectile Motion', 'medium',
        'single', 'A ball is thrown vertically upward with $u=20\\text{ m/s}$. Find max height ($g=10$).',
        '10 m', '20 m', '30 m', '40 m', 'B',
        'Using $H = \\frac{u^2}{2g} = \\frac{400}{20} = 20\\text{ m}$.', '90', 'ready',
    ])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    resp = HttpResponse(
        buf.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    resp['Content-Disposition'] = 'attachment; filename="question_upload_template.xlsx"'
    return resp


@admin_faculty_required
def dpp_list(request):
    dpps = DPP.objects.select_related('chapter__subject').prefetch_related('batches', 'questions').all()
    return render(request, 'exams/admin/dpp_list.html', {'dpps': dpps})


@admin_faculty_required
def dpp_create_edit(request, pk=None):
    dpp = get_object_or_404(DPP, pk=pk) if pk else None
    form = DPPForm(request.POST or None, instance=dpp)
    if request.method == 'POST' and form.is_valid():
        obj = form.save()
        messages.success(request, f'DPP "{obj.title}" saved.')
        return redirect('exams_admin_dpp_edit', pk=obj.pk)
    return render(request, 'exams/admin/dpp_form.html', {
        'form': form,
        'dpp': dpp,
        'title': 'Edit DPP' if dpp else 'Create DPP',
    })


def _create_ready_question_from_post(request, subject, default_chapter=None):
    """Validate and create a ready Question from quick-add POST fields."""
    qtype = (request.POST.get('question_type') or Question.TYPE_SINGLE).strip()
    if qtype not in {Question.TYPE_SINGLE, Question.TYPE_NUMERICAL}:
        return None, 'Invalid question type.'

    text = (request.POST.get('text') or '').strip()
    if not text:
        return None, 'Question text is required.'

    chapter = default_chapter
    chapter_name = (request.POST.get('chapter_name') or '').strip()
    class_year = (request.POST.get('class_year') or '1').strip()
    if class_year not in {'1', '2'}:
        class_year = '1'
    if chapter is None or chapter_name:
        if not chapter_name:
            return None, 'Chapter name is required.'
        chapter, _ = Chapter.objects.get_or_create(
            subject=subject,
            name=chapter_name,
            class_year=class_year,
        )

    difficulty = (request.POST.get('difficulty') or Question.DIFF_MEDIUM).strip()
    if difficulty not in {Question.DIFF_EASY, Question.DIFF_MEDIUM, Question.DIFF_HARD}:
        difficulty = Question.DIFF_MEDIUM

    try:
        ideal_seconds = max(10, int(request.POST.get('ideal_seconds') or 120))
    except ValueError:
        ideal_seconds = 120

    options = {}
    if qtype == Question.TYPE_SINGLE:
        options = {
            'A': (request.POST.get('option_a') or '').strip(),
            'B': (request.POST.get('option_b') or '').strip(),
            'C': (request.POST.get('option_c') or '').strip(),
            'D': (request.POST.get('option_d') or '').strip(),
        }

    q = Question(
        chapter=chapter,
        topic=(request.POST.get('topic') or '').strip(),
        difficulty=difficulty,
        question_type=qtype,
        text=text,
        image=request.FILES.get('image'),
        options=options,
        correct_answer=(request.POST.get('correct_answer') or '').strip(),
        solution=(request.POST.get('solution') or '').strip(),
        ideal_seconds=ideal_seconds,
        status=Question.STATUS_READY,
        created_by=request.user,
    )
    try:
        q.full_clean()
    except ValidationError as exc:
        return None, ' '.join(exc.messages)

    q.save()
    return q, None


@admin_faculty_required
@require_POST
def dpp_quick_add_question(request, pk):
    dpp = get_object_or_404(DPP.objects.select_related('chapter__subject'), pk=pk)
    q, err = _create_ready_question_from_post(
        request,
        subject=dpp.chapter.subject,
        default_chapter=dpp.chapter,
    )
    if err:
        messages.error(request, f'Could not add question: {err}')
    else:
        dpp.questions.add(q)
        messages.success(request, f'Question added to "{dpp.title}" and saved to Question Bank.')
    return redirect('exams_admin_dpp_edit', pk=dpp.pk)


@admin_faculty_required
@require_POST
def dpp_bulk_action(request):
    ids = request.POST.getlist('dpp_ids')
    action = request.POST.get('action', '')
    if not ids:
        messages.warning(request, 'Select at least one DPP.')
        return redirect('exams_admin_dpps')

    qs = DPP.objects.filter(pk__in=ids)
    now = timezone.now()
    if action == 'publish':
        qs.filter(visible_from__isnull=True).update(visible_from=now)
        count = qs.update(is_published=True)
        messages.success(request, f'Published {count} DPP(s).')
    elif action == 'hide':
        count = qs.update(is_published=False)
        messages.success(request, f'Hidden {count} DPP(s).')
    elif action == 'release_solutions':
        count = qs.update(show_solutions=True)
        messages.success(request, f'Released solutions for {count} DPP(s).')
    elif action == 'hide_solutions':
        count = qs.update(show_solutions=False)
        messages.success(request, f'Hid solutions for {count} DPP(s).')
    else:
        messages.error(request, 'Unknown bulk action.')
    return redirect('exams_admin_dpps')


@admin_faculty_required
def template_list(request):
    templates = ExamTemplate.objects.prefetch_related('sections__subject').all()
    return render(request, 'exams/admin/template_list.html', {'templates': templates})


@admin_faculty_required
@require_POST
def template_seed_jee_main(request):
    template, created = ensure_jee_main_preset()
    if created:
        messages.success(request, f'Created preset "{template.name}".')
    else:
        messages.info(request, f'Preset "{template.name}" already exists.')
    return redirect('exams_admin_template_edit', pk=template.pk)


@admin_faculty_required
def template_create_edit(request, pk=None):
    template = get_object_or_404(ExamTemplate, pk=pk) if pk else None
    form = ExamTemplateForm(request.POST or None, instance=template)
    formset = ExamTemplateSectionFormSet(request.POST or None, instance=template)
    if request.method == 'POST' and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            obj = form.save()
            formset.instance = obj
            formset.save()
        messages.success(request, f'Exam template "{obj.name}" saved.')
        return redirect('exams_admin_templates')
    return render(request, 'exams/admin/template_form.html', {
        'form': form,
        'formset': formset,
        'template_obj': template,
        'title': 'Edit Exam Template' if template else 'Create Exam Template',
    })


@admin_faculty_required
def online_exam_list(request):
    from marks.models import ExamCategory
    selected_category_id = request.GET.get('category', '').strip()
    exams = OnlineExam.objects.select_related('template', 'category', 'linked_marks_exam').prefetch_related('batches').all()
    if selected_category_id.isdigit():
        exams = exams.filter(category_id=int(selected_category_id))
    categories = ExamCategory.objects.all().order_by('name')
    return render(request, 'exams/admin/online_exam_list.html', {
        'exams': exams,
        'categories': categories,
        'selected_category_id': selected_category_id,
    })


@admin_faculty_required
def online_exam_create_edit(request, pk=None):
    exam = get_object_or_404(OnlineExam, pk=pk) if pk else None
    form = OnlineExamForm(request.POST or None, instance=exam)
    groups = Group.objects.all().order_by('name')
    existing_students = (
        exam.students.select_related('section__group').order_by('admission_number')
        if exam else Student.objects.none()
    )
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            obj = form.save(commit=False)
            if not obj.pk:
                obj.created_by = request.user
            obj.save()
            form.save_m2m()
            if 'direct_students_submitted' in request.POST:
                student_ids = request.POST.getlist('student_ids')
                obj.students.set(Student.objects.filter(pk__in=student_ids, is_active=True))
        messages.success(request, f'Online exam "{obj.title}" saved.')
        return redirect('exams_admin_online_exam_questions', pk=obj.pk)
    return render(request, 'exams/admin/online_exam_form.html', {
        'form': form,
        'exam': exam,
        'groups': groups,
        'existing_students': existing_students,
        'title': 'Edit Online Exam' if exam else 'Create Online Exam',
    })


@admin_faculty_required
def online_exam_questions(request, pk):
    exam = get_object_or_404(OnlineExam.objects.select_related('template'), pk=pk)
    sections = list(exam.template.sections.select_related('subject').all())

    if request.method == 'POST':
        selected_ids = request.POST.getlist('question_ids')
        with transaction.atomic():
            OnlineExamQuestion.objects.filter(online_exam=exam).delete()
            ready_qs = Question.objects.filter(pk__in=selected_ids, status=Question.STATUS_READY)
            for idx, q in enumerate(ready_qs, start=1):
                OnlineExamQuestion.objects.create(online_exam=exam, question=q, order=idx)
        messages.success(request, f'Updated questions for "{exam.title}".')
        return redirect('exams_admin_online_exam_questions', pk=exam.pk)

    assigned_ids = set(exam.exam_questions.values_list('question_id', flat=True))
    section_rows = []
    for sec in sections:
        pool = Question.objects.filter(
            status=Question.STATUS_READY,
            chapter__subject=sec.subject,
            question_type=sec.question_type,
        ).select_related('chapter').order_by('chapter__name', 'pk')
        selected_count = sum(1 for q in pool if q.pk in assigned_ids)
        section_rows.append({
            'section': sec,
            'pool': pool,
            'selected_count': selected_count,
        })

    validation_errors = exam.validate_question_counts()
    chapters_by_subject = {}
    for ch in Chapter.objects.select_related('subject').order_by('name'):
        chapters_by_subject.setdefault(ch.subject_id, []).append(ch.name)
    dpps = DPP.objects.select_related('chapter__subject').order_by('-created_at')

    return render(request, 'exams/admin/online_exam_questions.html', {
        'exam': exam,
        'section_rows': section_rows,
        'assigned_ids': assigned_ids,
        'validation_errors': validation_errors,
        'chapters_by_subject': chapters_by_subject,
        'dpps': dpps,
        'has_attempts': exam.attempts.exists(),
    })


@admin_faculty_required
@require_POST
def online_exam_quick_add_question(request, pk):
    exam = get_object_or_404(OnlineExam.objects.select_related('template'), pk=pk)
    subject = get_object_or_404(Subject, pk=request.POST.get('subject_id'))
    q, err = _create_ready_question_from_post(request, subject=subject)
    if err:
        messages.error(request, f'Could not add question: {err}')
        return redirect('exams_admin_online_exam_questions', pk=exam.pk)

    next_order = (exam.exam_questions.aggregate(m=Max('order')).get('m') or 0) + 1
    OnlineExamQuestion.objects.get_or_create(
        online_exam=exam,
        question=q,
        defaults={'order': next_order},
    )
    messages.success(request, f'Added new {q.get_question_type_display()} question to "{exam.title}".')
    return redirect('exams_admin_online_exam_questions', pk=exam.pk)


@admin_faculty_required
@require_POST
def online_exam_upload_questions(request, pk):
    from .upload_helpers import (
        build_upload_preview,
        delete_temp_upload_from_storage,
        load_temp_upload_from_storage,
        parse_and_validate_zip,
        save_temp_upload_to_storage,
    )

    exam = get_object_or_404(OnlineExam.objects.select_related('template'), pk=pk)
    if exam.attempts.exists():
        messages.error(request, 'Upload blocked: at least one student already has an attempt on this exam.')
        return redirect('exams_admin_online_exam_questions', pk=exam.pk)

    action = request.POST.get('action', 'preview')
    token = request.POST.get('upload_token', '').strip()

    if action == 'cancel':
        delete_temp_upload_from_storage(exam.pk, token)
        messages.info(request, 'Upload cancelled and temporary files cleared.')
        return redirect('exams_admin_online_exam_questions', pk=exam.pk)

    if action == 'confirm':
        manifest = load_temp_upload_from_storage(exam.pk, request.user.pk, token)
        if not manifest:
            messages.error(request, 'Upload session expired or not found. Please upload the files again.')
            return redirect('exams_admin_online_exam_questions', pk=exam.pk)

        rows = manifest.get('rows') or []
        images_meta = manifest.get('images') or {}
        try:
            # Re-verify section limits and duplicates inside transaction
            with transaction.atomic():
                sections_by_key = {
                    (s.subject_id, s.question_type): s
                    for s in exam.template.sections.all()
                }
                existing_counts = {}
                existing_sigs = set()
                for eq in exam.exam_questions.select_related('question__chapter'):
                    q_ex = eq.question
                    k = (q_ex.chapter.subject_id, q_ex.question_type)
                    existing_counts[k] = existing_counts.get(k, 0) + 1
                    img_bytes = b''
                    if q_ex.image and q_ex.image.name:
                        try:
                            with q_ex.image.open('rb') as fh:
                                img_bytes = fh.read()
                        except (FileNotFoundError, OSError):
                            img_bytes = b''
                    import hashlib
                    existing_sigs.add((
                        (q_ex.text or '').strip(),
                        tuple(sorted((str(ok).strip().upper(), str(ov).strip()) for ok, ov in (q_ex.options or {}).items())),
                        hashlib.sha256(img_bytes).hexdigest(),
                    ))

                next_order = (exam.exam_questions.aggregate(m=Max('order')).get('m') or 0) + 1
                added = 0
                import hashlib
                for item in rows:
                    sec_key = (item['subject_id'], item['question_type'])
                    sec = sections_by_key.get(sec_key)
                    if not sec:
                        raise ValidationError('Row subject/type does not match exam template.')
                    existing_counts[sec_key] = existing_counts.get(sec_key, 0) + 1
                    if existing_counts[sec_key] > sec.question_count:
                        raise ValidationError('Section question count limit exceeded.')

                    img_meta = images_meta.get(str(item['q_index']))
                    img_bytes = b''
                    if img_meta and default_storage.exists(img_meta['path']):
                        with default_storage.open(img_meta['path'], 'rb') as fh:
                            img_bytes = fh.read()

                    sig = (
                        (item['text'] or '').strip(),
                        tuple(sorted((str(ok).strip().upper(), str(ov).strip()) for ok, ov in (item.get('options') or {}).items())),
                        hashlib.sha256(img_bytes).hexdigest(),
                    )
                    if sig in existing_sigs:
                        raise ValidationError('Duplicate question detected in this exam.')
                    existing_sigs.add(sig)

                    chapter, _ = Chapter.objects.get_or_create(
                        subject_id=item['subject_id'],
                        name=item['chapter_name'],
                        class_year=item['class_year'],
                    )
                    q = Question(
                        chapter=chapter,
                        topic=item['topic'],
                        difficulty=item['difficulty'],
                        question_type=item['question_type'],
                        text=item['text'],
                        options=item['options'],
                        correct_answer=item['correct_answer'],
                        solution=item['solution'],
                        ideal_seconds=item['ideal_seconds'],
                        status=Question.STATUS_READY,
                        created_by=request.user,
                    )
                    if img_meta and img_bytes:
                        q.image.save(img_meta['filename'], ContentFile(img_bytes), save=False)
                    q.save()
                    OnlineExamQuestion.objects.create(online_exam=exam, question=q, order=next_order)
                    next_order += 1
                    added += 1
        except ValidationError as exc:
            delete_temp_upload_from_storage(exam.pk, token)
            messages.error(request, f'Import aborted: {" ".join(exc.messages)}')
            return redirect('exams_admin_online_exam_questions', pk=exam.pk)

        delete_temp_upload_from_storage(exam.pk, token)
        messages.success(request, f'Confirmed and attached {added} question(s) to "{exam.title}".')
        return redirect('exams_admin_online_exam_questions', pk=exam.pk)

    # Step 1: Preview
    upload = request.FILES.get('file')
    if not upload:
        messages.error(request, 'Please select an .xlsx file to upload.')
        return redirect('exams_admin_online_exam_questions', pk=exam.pk)

    valid_rows, preview_rows = _parse_question_excel(upload)
    zip_upload = request.FILES.get('images_zip')
    images_by_qnum, zip_errors = parse_and_validate_zip(zip_upload)

    preview = build_upload_preview(exam, valid_rows, preview_rows, images_by_qnum, zip_errors)
    upload_token = ''
    if not preview['has_errors']:
        upload_token = save_temp_upload_to_storage(
            exam.pk, request.user.pk, preview['data_rows'], images_by_qnum
        )

    return render(request, 'exams/admin/online_exam_upload_preview.html', {
        'exam': exam,
        'data_rows': preview['data_rows'],
        'section_summary': preview['section_summary'],
        'global_errors': preview['global_errors'],
        'has_errors': preview['has_errors'],
        'upload_token': upload_token,
    })


@admin_faculty_required
@require_POST
def online_exam_import_dpp(request, pk):
    exam = get_object_or_404(OnlineExam.objects.select_related('template'), pk=pk)
    dpp_id = request.POST.get('dpp_id')
    if not dpp_id:
        messages.warning(request, 'Select a DPP to import from.')
        return redirect('exams_admin_online_exam_questions', pk=exam.pk)

    dpp = get_object_or_404(DPP, pk=dpp_id)
    allowed_pairs = {
        (sec.subject_id, sec.question_type)
        for sec in exam.template.sections.all()
    }
    added = 0
    with transaction.atomic():
        next_order = (exam.exam_questions.aggregate(m=Max('order')).get('m') or 0) + 1
        for q in dpp.questions.filter(status=Question.STATUS_READY).select_related('chapter'):
            if (q.chapter.subject_id, q.question_type) not in allowed_pairs:
                continue
            _, created = OnlineExamQuestion.objects.get_or_create(
                online_exam=exam,
                question=q,
                defaults={'order': next_order},
            )
            if created:
                next_order += 1
                added += 1

    messages.success(request, f'Imported {added} matching question(s) from DPP "{dpp.title}".')
    return redirect('exams_admin_online_exam_questions', pk=exam.pk)


@admin_faculty_required
@require_POST
def online_exam_publish(request, pk):
    exam = get_object_or_404(OnlineExam, pk=pk)
    action = request.POST.get('action', 'publish')
    if action == 'unpublish':
        exam.is_published = False
        exam.save(update_fields=['is_published'])
        messages.info(request, f'"{exam.title}" unpublished.')
        return redirect('exams_admin_online_exams')

    errors = exam.validate_question_counts()
    if errors:
        messages.error(request, 'Cannot publish exam: ' + ' '.join(errors))
        return redirect('exams_admin_online_exam_questions', pk=exam.pk)

    exam.is_published = True
    exam.save(update_fields=['is_published'])
    messages.success(request, f'"{exam.title}" published successfully.')
    return redirect('exams_admin_online_exams')


@admin_faculty_required
def online_exam_preview(request, pk):
    """Staff-only preview of the exam paper as a student sees it (no answers/solutions leaked)."""
    exam = get_object_or_404(OnlineExam.objects.select_related('template'), pk=pk)
    eqs = (
        exam.exam_questions.select_related('question__chapter__subject')
        .filter(question__status=Question.STATUS_READY)
        .order_by('order', 'id')
    )
    sections_map = {}
    for eq in eqs:
        subj_name = eq.question.chapter.subject.name
        sections_map.setdefault(subj_name, []).append({
            'id': eq.question.pk,
            'question_type': eq.question.question_type,
            'text': eq.question.text,
            'image_url': eq.question.image.url if eq.question.image else '',
            'options': eq.question.options if eq.question.question_type == Question.TYPE_SINGLE else {},
        })
    return render(request, 'exams/admin/online_exam_preview.html', {
        'exam': exam,
        'sections_map': sections_map,
    })


@admin_faculty_required
def online_exam_results(request, pk):
    exam = get_object_or_404(OnlineExam.objects.select_related('template'), pk=pk)

    from .student_views import _finalize_attempt_submission
    expired_attempts = ExamAttempt.objects.filter(
        online_exam=exam,
        status=ExamAttempt.STATUS_IN_PROGRESS,
        server_end_time__lte=timezone.now(),
    )
    for exp_att in expired_attempts:
        _finalize_attempt_submission(exp_att, auto_submitted=True)
    batches = list(exam.batches.all().order_by('name'))
    selected_batch_id = request.GET.get('batch_id')
    selected_batch = None
    is_direct = (selected_batch_id == 'direct')
    if not is_direct and selected_batch_id:
        selected_batch = next((b for b in batches if str(b.pk) == str(selected_batch_id)), None)
    if not is_direct and not selected_batch and batches:
        selected_batch = batches[0]
    if not is_direct and not selected_batch and exam.students.exists():
        is_direct = True

    if request.method == 'POST' and request.POST.get('toggle_release') == '1':
        exam.result_released = not exam.result_released
        exam.save(update_fields=['result_released'])
        messages.success(
            request,
            f'Results {"released" if exam.result_released else "hidden"} for "{exam.title}".',
        )
        target_param = 'direct' if is_direct else (selected_batch.pk if selected_batch else '')
        return redirect(f"{request.path}?batch_id={target_param}")

    rows = []
    if is_direct or selected_batch:
        students = (
            list(exam.students.filter(is_active=True).order_by('admission_number'))
            if is_direct
            else list(selected_batch.students.filter(is_active=True).order_by('admission_number'))
        )
        attempts = {
            a.student_id: a
            for a in ExamAttempt.objects.filter(online_exam=exam, student__in=students).prefetch_related('answers')
        }
        for st in students:
            att = attempts.get(st.pk)
            if att and att.status == ExamAttempt.STATUS_SUBMITTED:
                ans_list = list(att.answers.all())
                attempted_cnt = sum(1 for a in ans_list if a.is_correct is not None)
                correct_cnt = sum(1 for a in ans_list if a.is_correct is True)
                acc = round((correct_cnt / attempted_cnt) * 100, 1) if attempted_cnt else 0.0
                rows.append({
                    'admission_number': st.admission_number,
                    'name': st.name,
                    'status': 'Submitted',
                    'total_score': att.total_score,
                    'subject_scores': att.subject_scores or {},
                    'accuracy': acc,
                    'tab_switches': att.tab_switch_count,
                    'submitted_at': att.submitted_at,
                })
            elif att:
                rows.append({
                    'admission_number': st.admission_number,
                    'name': st.name,
                    'status': 'In Progress',
                    'total_score': None,
                    'subject_scores': {},
                    'accuracy': None,
                    'tab_switches': att.tab_switch_count,
                    'submitted_at': None,
                })
            else:
                rows.append({
                    'admission_number': st.admission_number,
                    'name': st.name,
                    'status': 'Not Attempted',
                    'total_score': None,
                    'subject_scores': {},
                    'accuracy': None,
                    'tab_switches': 0,
                    'submitted_at': None,
                })

    if request.GET.get('export') == 'xlsx' and (is_direct or selected_batch):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = 'Results'
        ws.append(['Admission Number', 'Student Name', 'Status', 'Total Score', 'Accuracy (%)', 'Subject Scores', 'Tab Switches', 'Submitted At'])
        for r in rows:
            subj_str = ', '.join(f"{k}: {v}" for k, v in r['subject_scores'].items())
            ws.append([
                r['admission_number'],
                r['name'],
                r['status'],
                float(r['total_score']) if r['total_score'] is not None else '',
                r['accuracy'] if r['accuracy'] is not None else '',
                subj_str,
                r['tab_switches'],
                r['submitted_at'].strftime('%Y-%m-%d %H:%M') if r['submitted_at'] else '',
            ])
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        resp = HttpResponse(
            buf.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        suffix = 'direct' if is_direct else f'batch_{selected_batch.pk}'
        resp['Content-Disposition'] = f'attachment; filename="exam_{exam.pk}_{suffix}_results.xlsx"'
        return resp

    return render(request, 'exams/admin/online_exam_results.html', {
        'exam': exam,
        'batches': batches,
        'selected_batch': selected_batch,
        'is_direct': is_direct,
        'has_direct_students': exam.students.exists(),
        'rows': rows,
    })
