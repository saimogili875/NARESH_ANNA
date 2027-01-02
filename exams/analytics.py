from collections import defaultdict
from decimal import Decimal
import json
import math
from django.db.models import Prefetch
from django.utils import timezone

from marks.models import Mark
from .models import AttemptAnswer, ExamAttempt, OnlineExam, QuestionVisitEvent


def fmt_time(sec):
    sec = int(sec or 0)
    if sec <= 0:
        return '-'
    m, s = divmod(sec, 60)
    return f"{m}m {s:02d}s" if m else f"{s}s"


def finalize_expired_attempts_for_exams(exams, now=None):
    """Finalize and score any expired in_progress attempts for the given exams."""
    if not exams:
        return
    now = now or timezone.now()
    from .student_views import _finalize_attempt_submission

    expired = list(
        ExamAttempt.objects.filter(
            online_exam__in=exams,
            status=ExamAttempt.STATUS_IN_PROGRESS,
            server_end_time__lte=now,
        ).select_related('online_exam__template', 'student')
    )
    for att in expired:
        _finalize_attempt_submission(att, auto_submitted=True)


def compute_attempt_analytics(attempt, rules=None, answers_by_qid=None, visit_events=None):
    """Compute the full 8-section single-attempt analytics dict used by both student and staff views."""
    exam = attempt.online_exam
    if rules is None:
        rules = {
            (sec.subject_id, sec.question_type): sec
            for sec in exam.template.sections.select_related('subject').all()
        }
    if answers_by_qid is None:
        answers_by_qid = {
            a.question_id: a
            for a in attempt.answers.select_related('question__chapter__subject').all()
        }
    if visit_events is None:
        visit_events = list(attempt.visit_events.select_related('question__chapter__subject').all())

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
                'question_id': q.pk,
                'subject': subj_name,
                'chapter': q.chapter.name,
                'topic': q.topic or q.chapter.name,
                'difficulty': diff_label,
                'time_str': fmt_time(ans.time_spent_seconds),
                'issue': ov if ov != '-' else 'Wrong',
            })

        breakdown_rows.append({
            'num': idx,
            'question_id': q.pk,
            'subject': subj_name,
            'chapter': q.chapter.name,
            'topic': q.topic or '-',
            'difficulty': diff_label,
            'time_str': fmt_time(ans.time_spent_seconds),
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

    return {
        'exam': exam,
        'attempt': attempt,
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
        'total_time_sec': total_time_sec,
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
        'journey_by_subject': journey_by_subject,
        'journey_json': json.dumps(journey_by_subject),
        'q_grids': q_grids,
        'q_grids_json': json.dumps(q_grids),
        'painful_questions': painful_questions,
        'breakdown_rows': breakdown_rows,
    }


def _bulk_load_attempt_data(exams, students):
    """Bulk-load submitted attempts, answers, visit events, and template rules with minimal queries."""
    exams_list = list(exams)
    students_list = list(students)
    if not exams_list or not students_list:
        return {}, {}, {}, {}

    attempts = list(
        ExamAttempt.objects.filter(
            online_exam__in=exams_list,
            student__in=students_list,
            status=ExamAttempt.STATUS_SUBMITTED,
        ).select_related('online_exam__template', 'student')
    )
    attempt_ids = [a.pk for a in attempts]
    answers_by_attempt = defaultdict(dict)
    for ans in (
        AttemptAnswer.objects.filter(attempt_id__in=attempt_ids)
        .select_related('question__chapter__subject')
    ):
        answers_by_attempt[ans.attempt_id][ans.question_id] = ans

    visits_by_attempt = defaultdict(list)
    for ev in (
        QuestionVisitEvent.objects.filter(attempt_id__in=attempt_ids)
        .select_related('question__chapter__subject')
        .order_by('entered_at', 'id')
    ):
        visits_by_attempt[ev.attempt_id].append(ev)

    template_ids = {ex.template_id for ex in exams_list}
    rules_by_template = defaultdict(dict)
    from .models import ExamTemplateSection
    for sec in ExamTemplateSection.objects.filter(template_id__in=template_ids).select_related('subject'):
        rules_by_template[sec.template_id][(sec.subject_id, sec.question_type)] = sec

    attempts_by_key = {(a.online_exam_id, a.student_id): a for a in attempts}
    return attempts_by_key, answers_by_attempt, visits_by_attempt, rules_by_template


def _exam_ranks_by_student(exam_ids, student_ids, attempts_by_key):
    """Compute per-exam rank (1 = highest score) among submitted attempts in the student set."""
    ranks = {}
    for eid in exam_ids:
        scores = []
        for sid in student_ids:
            att = attempts_by_key.get((eid, sid))
            if att is not None:
                scores.append((sid, float(att.total_score or 0)))
        scores.sort(key=lambda x: -x[1])
        prev_score = None
        prev_rank = 0
        for idx, (sid, sc) in enumerate(scores, start=1):
            if sc != prev_score:
                prev_rank = idx
                prev_score = sc
            ranks[(eid, sid)] = (prev_rank, len(scores))
    return ranks


def compute_batch_report(students, exams, other_students=None, other_exams=None, now=None):
    """Compute full batch report, student table, and per-student/comparative data in bulk."""
    now = now or timezone.now()
    students_list = list(students)
    exams_list = list(exams)
    student_ids = [s.pk for s in students_list]
    exam_ids = [e.pk for e in exams_list]

    finalize_expired_attempts_for_exams(exams_list, now=now)
    attempts_by_key, answers_by_attempt, visits_by_attempt, rules_by_template = _bulk_load_attempt_data(
        exams_list, students_list
    )

    per_attempt_analytics = {}
    for (eid, sid), att in attempts_by_key.items():
        per_attempt_analytics[(eid, sid)] = compute_attempt_analytics(
            att,
            rules=rules_by_template.get(att.online_exam.template_id, {}),
            answers_by_qid=answers_by_attempt.get(att.pk, {}),
            visit_events=visits_by_attempt.get(att.pk, []),
        )

    exam_ranks = _exam_ranks_by_student(exam_ids, student_ids, attempts_by_key)
    closed_exam_ids = {ex.pk for ex in exams_list if now > ex.window_end}

    # Build student summary rows (never count absent as zero)
    student_rows = []
    for st in students_list:
        taken = 0
        missed = 0
        tot_score = Decimal('0.00')
        tot_max = Decimal('0.00')
        tot_correct = 0
        tot_attempted = 0
        rank_vals = []

        for ex in exams_list:
            att = attempts_by_key.get((ex.pk, st.pk))
            if att is not None:
                taken += 1
                an = per_attempt_analytics[(ex.pk, st.pk)]
                tot_score += an['total_score']
                tot_max += an['max_score']
                tot_correct += an['correct_count']
                tot_attempted += an['attempted']
                rk = exam_ranks.get((ex.pk, st.pk))
                if rk:
                    rank_vals.append(rk[0])
            elif ex.pk in closed_exam_ids:
                missed += 1

        score_pct = round((float(tot_score) / float(tot_max)) * 100, 2) if tot_max else None
        accuracy = round((tot_correct / tot_attempted) * 100, 2) if tot_attempted else None
        avg_rank = round(sum(rank_vals) / len(rank_vals), 1) if rank_vals else None

        student_rows.append({
            'student': st,
            'admission_number': st.admission_number,
            'name': st.name,
            'section': str(st.section or ''),
            'tests_taken': taken,
            'tests_missed': missed,
            'correct_count': tot_correct,
            'attempted_count': tot_attempted,
            'total_score': tot_score,
            'total_max': tot_max,
            'score_pct': score_pct,
            'accuracy': accuracy,
            'avg_rank': avg_rank,
            'rank': None,
        })

    # Overall batch rank among students with >= 1 submitted attempt
    ranked_rows = [r for r in student_rows if r['tests_taken'] > 0]
    ranked_rows.sort(key=lambda r: (-(r['score_pct'] or 0.0), -float(r['total_score'])))
    prev_pct = None
    prev_rk = 0
    for idx, r in enumerate(ranked_rows, start=1):
        if r['score_pct'] != prev_pct:
            prev_rk = idx
            prev_pct = r['score_pct']
        r['rank'] = prev_rk

    # Batch-level 9-section aggregation across submitted attempts
    submitted_analytics = [
        per_attempt_analytics[(ex.pk, st.pk)]
        for ex in exams_list
        for st in students_list
        if (ex.pk, st.pk) in per_attempt_analytics
    ]

    batch_report = _aggregate_batch_sections(
        exams_list=exams_list,
        students_list=students_list,
        student_rows=student_rows,
        attempts_by_key=attempts_by_key,
        per_attempt_analytics=per_attempt_analytics,
        answers_by_attempt=answers_by_attempt,
        visits_by_attempt=visits_by_attempt,
        closed_exam_ids=closed_exam_ids,
        submitted_analytics=submitted_analytics,
    )

    # Batch vs another batch comparison on shared exams only
    batch_comparison = None
    if other_students is not None and other_exams is not None:
        other_students_list = list(other_students)
        other_exam_ids = {e.pk for e in other_exams}
        shared_exams = [e for e in exams_list if e.pk in other_exam_ids]
        if shared_exams:
            o_attempts, o_answers, o_visits, o_rules = _bulk_load_attempt_data(shared_exams, other_students_list)
            o_analytics = [
                compute_attempt_analytics(
                    att,
                    rules=o_rules.get(att.online_exam.template_id, {}),
                    answers_by_qid=o_answers.get(att.pk, {}),
                    visit_events=o_visits.get(att.pk, []),
                )
                for att in o_attempts.values()
            ]
            this_shared = [
                per_attempt_analytics[(ex.pk, st.pk)]
                for ex in shared_exams
                for st in students_list
                if (ex.pk, st.pk) in per_attempt_analytics
            ]
            batch_comparison = {
                'shared_exam_count': len(shared_exams),
                'this_batch': _summarize_comparative_group(this_shared),
                'other_batch': _summarize_comparative_group(o_analytics),
            }

    return {
        'student_rows': student_rows,
        'batch_report': batch_report,
        'per_attempt_analytics': per_attempt_analytics,
        'attempts_by_key': attempts_by_key,
        'answers_by_attempt': answers_by_attempt,
        'visits_by_attempt': visits_by_attempt,
        'exam_ranks': exam_ranks,
        'batch_comparison': batch_comparison,
    }


def _summarize_comparative_group(analytics_list):
    if not analytics_list:
        return {'attempts': 0, 'avg_score': 0.0, 'avg_pct': 0.0, 'accuracy': 0.0, 'avg_time_mins': 0.0}
    tot_sc = sum(float(a['total_score']) for a in analytics_list)
    tot_mx = sum(float(a['max_score']) for a in analytics_list)
    tot_c = sum(a['correct_count'] for a in analytics_list)
    tot_att = sum(a['attempted'] for a in analytics_list)
    tot_t = sum(a['total_time_mins'] for a in analytics_list)
    n = len(analytics_list)
    return {
        'attempts': n,
        'avg_score': round(tot_sc / n, 2),
        'avg_pct': round((tot_sc / tot_mx) * 100, 2) if tot_mx else 0.0,
        'accuracy': round((tot_c / tot_att) * 100, 2) if tot_att else 0.0,
        'avg_time_mins': round(tot_t / n, 1),
    }


def _aggregate_batch_sections(
    exams_list,
    students_list,
    student_rows,
    attempts_by_key,
    per_attempt_analytics,
    answers_by_attempt,
    visits_by_attempt,
    closed_exam_ids,
    submitted_analytics,
):
    if not submitted_analytics:
        return {'has_data': False}

    scores_pct = [r['score_pct'] for r in student_rows if r['tests_taken'] > 0 and r['score_pct'] is not None]
    avg_pct = round(sum(scores_pct) / len(scores_pct), 2) if scores_pct else 0.0
    highest_pct = max(scores_pct) if scores_pct else 0.0
    lowest_pct = min(scores_pct) if scores_pct else 0.0

    scores_marks = [float(r['total_score']) for r in student_rows if r['tests_taken'] > 0]
    avg_score = round(sum(scores_marks) / len(scores_marks), 2) if scores_marks else 0.0
    highest_score = round(max(scores_marks), 2) if scores_marks else 0.0
    lowest_score = round(min(scores_marks), 2) if scores_marks else 0.0

    appeared_pairs = len(submitted_analytics)
    absent_pairs = sum(
        1
        for ex in exams_list if ex.pk in closed_exam_ids
        for st in students_list
        if (ex.pk, st.pk) not in attempts_by_key
    )

    subject_order = []
    subj_agg = {}
    diff_agg = {
        'Easy': {'label': 'Easy', 'correct': 0, 'wrong': 0, 'unattempted': 0},
        'Moderate': {'label': 'Moderate', 'correct': 0, 'wrong': 0, 'unattempted': 0},
        'Tough': {'label': 'Tough', 'correct': 0, 'wrong': 0, 'unattempted': 0},
    }
    q_stats = {}
    revisit_counts = defaultdict(int)
    time_correct_mins = 0.0
    time_wrong_mins = 0.0
    time_unattempted_mins = 0.0
    total_time_mins = 0.0
    slot_agg = {}

    for an in submitted_analytics:
        time_correct_mins += an['time_correct_mins']
        time_wrong_mins += an['time_wrong_mins']
        time_unattempted_mins += an['time_unattempted_mins']
        total_time_mins += an['total_time_mins']

        for sl in an['time_slots']:
            entry = slot_agg.setdefault(sl['label'], {'label': sl['label'], 'correct': 0, 'wrong': 0, 'total': 0})
            entry['correct'] += sl['correct']
            entry['wrong'] += sl['wrong']
            entry['total'] += sl['total']

        for s in an['subjects_list']:
            sname = s['name']
            if sname not in subj_agg:
                subject_order.append(sname)
                subj_agg[sname] = {
                    'name': sname, 'score': Decimal('0.00'), 'max_score': Decimal('0.00'),
                    'potential_gain': Decimal('0.00'), 'marks_lost': Decimal('0.00'),
                    'total': 0, 'correct': 0, 'wrong': 0, 'not_attempted': 0, 'not_visited': 0,
                    'time_sec': 0, 'perfect': 0, 'wasted': 0, 'overtime': 0, 'confused': 0,
                    'diff': {
                        'easy': {'correct': 0, 'wrong': 0, 'unattempted': 0, 'total': 0},
                        'medium': {'correct': 0, 'wrong': 0, 'unattempted': 0, 'total': 0},
                        'hard': {'correct': 0, 'wrong': 0, 'unattempted': 0, 'total': 0},
                    },
                }
            sa = subj_agg[sname]
            sa['score'] += s['score']
            sa['max_score'] += s['max_score']
            sa['potential_gain'] += s['potential_gain']
            sa['total'] += s['total']
            sa['correct'] += s['correct']
            sa['wrong'] += s['wrong']
            sa['not_attempted'] += s['not_attempted']
            sa['not_visited'] += s['not_visited']
            sa['time_sec'] += s['time_sec']
            sa['perfect'] += s['perfect']
            sa['wasted'] += s['wasted']
            sa['overtime'] += s['overtime']
            sa['confused'] += s['confused']
            for dk in ('easy', 'medium', 'hard'):
                for mk in ('correct', 'wrong', 'unattempted', 'total'):
                    sa['diff'][dk][mk] += s['diff'][dk][mk]

        for dt in an['diff_totals']:
            lbl = dt['label']
            diff_agg[lbl]['correct'] += dt['correct']
            diff_agg[lbl]['wrong'] += dt['wrong']
            diff_agg[lbl]['unattempted'] += dt['unattempted']

        att_id = an['attempt'].pk
        ans_map = answers_by_attempt.get(att_id, {})
        for qid, ans in ans_map.items():
            q = ans.question
            qe = q_stats.setdefault(qid, {
                'question': q, 'subject': q.chapter.subject.name, 'chapter': q.chapter.name,
                'total': 0, 'correct': 0, 'wrong': 0, 'skipped': 0,
                'wrong_options': defaultdict(int),
            })
            qe['total'] += 1
            if ans.is_correct is True:
                qe['correct'] += 1
            elif ans.is_correct is False:
                qe['wrong'] += 1
                qe['marks_lost'] = qe.get('marks_lost', Decimal('0.00')) + abs(ans.marks_awarded)
                if ans.selected_answer:
                    qe['wrong_options'][ans.selected_answer] += 1
            else:
                qe['skipped'] += 1

        seen_q = set()
        for ev in visits_by_attempt.get(att_id, []):
            if ev.question_id in seen_q:
                revisit_counts[ev.question_id] += 1
            seen_q.add(ev.question_id)

    subjects_list = []
    for sname in subject_order:
        sa = subj_agg[sname]
        att_s = sa['correct'] + sa['wrong']
        sa['attempted'] = att_s
        sa['accuracy'] = round((sa['correct'] / att_s) * 100, 2) if att_s else 0.0
        sa['time_mins'] = round(sa['time_sec'] / 60, 1)
        sa['potential_score'] = sa['score'] + sa['potential_gain']
        sa['actual_pct'] = round((float(sa['score']) / float(sa['max_score'])) * 100, 1) if sa['max_score'] else 0.0
        sa['potential_pct'] = min(100.0, round((float(sa['potential_score']) / float(sa['max_score'])) * 100, 1)) if sa['max_score'] else 0.0
        subjects_list.append(sa)

    question_breakdown = []
    for qid, qe in q_stats.items():
        t = qe['total'] or 1
        most_wrong = ''
        if qe['wrong_options']:
            most_wrong = max(qe['wrong_options'].items(), key=lambda x: x[1])[0]
        question_breakdown.append({
            'question_id': qid,
            'text': qe['question'].text,
            'subject': qe['subject'],
            'chapter': qe['chapter'],
            'total': qe['total'],
            'correct_count': qe['correct'],
            'wrong_count': qe['wrong'],
            'skipped_count': qe['skipped'],
            'pct_correct': round((qe['correct'] / t) * 100, 1),
            'pct_wrong': round((qe['wrong'] / t) * 100, 1),
            'pct_skipped': round((qe['skipped'] / t) * 100, 1),
            'most_wrong_option': most_wrong or '-',
            'revisits': revisit_counts.get(qid, 0),
        })

    most_revisited = sorted(question_breakdown, key=lambda x: -x['revisits'])[:10]
    most_skipped = sorted(question_breakdown, key=lambda x: -x['pct_skipped'])[:10]
    rank_list = sorted(
        [r for r in student_rows if r['tests_taken'] > 0],
        key=lambda r: (r['rank'] or 999999, r['admission_number']),
    )

    return {
        'has_data': True,
        'appeared_count': appeared_pairs,
        'absent_count': absent_pairs,
        'avg_pct': avg_pct,
        'highest_pct': highest_pct,
        'lowest_pct': lowest_pct,
        'avg_score': avg_score,
        'highest_score': highest_score,
        'lowest_score': lowest_score,
        'rank_list': rank_list,
        'subjects_list': subjects_list,
        'diff_totals': list(diff_agg.values()),
        'time_correct_mins': round(time_correct_mins, 1),
        'time_wrong_mins': round(time_wrong_mins, 1),
        'time_unattempted_mins': round(time_unattempted_mins, 1),
        'total_time_mins': round(total_time_mins, 1),
        'time_slots': list(slot_agg.values()),
        'most_revisited': most_revisited,
        'most_skipped': most_skipped,
        'question_breakdown': question_breakdown,
    }


def compute_student_report_in_batch(student, exams, batch_data, now=None):
    """Build 9-section report (single or cumulative) for one student + top 10%/25% comparison."""
    now = now or timezone.now()
    attempts_by_key = batch_data['attempts_by_key']
    per_attempt_analytics = batch_data['per_attempt_analytics']
    answers_by_attempt = batch_data['answers_by_attempt']
    exam_ranks = batch_data['exam_ranks']

    student_exams = []
    student_analytics = []
    missed_count = 0
    rank_vals = []
    trend = []

    for ex in exams:
        att = attempts_by_key.get((ex.pk, student.pk))
        if att is not None:
            an = per_attempt_analytics[(ex.pk, student.pk)]
            rk = exam_ranks.get((ex.pk, student.pk))
            if rk:
                rank_vals.append(rk[0])
            student_exams.append({'exam': ex, 'attempt': att, 'analytics': an, 'rank': rk})
            student_analytics.append(an)
            pct = round((float(an['total_score']) / float(an['max_score'])) * 100, 2) if an['max_score'] else 0.0
            trend.append({
                'exam_id': ex.pk,
                'title': ex.title,
                'date': ex.window_start,
                'score': an['total_score'],
                'max_score': an['max_score'],
                'pct': pct,
                'accuracy': an['accuracy'],
                'rank': rk[0] if rk else None,
                'rank_of': rk[1] if rk else None,
                'time_mins': an['total_time_mins'],
            })
        elif now > ex.window_end:
            missed_count += 1

    if not student_analytics:
        return {'has_data': False, 'missed_count': missed_count}

    # Aggregate student's attempts across the selected exams
    total_score = sum((a['total_score'] for a in student_analytics), Decimal('0.00'))
    max_score = sum((a['max_score'] for a in student_analytics), Decimal('0.00'))
    positive_marks = sum((a['positive_marks'] for a in student_analytics), Decimal('0.00'))
    marks_lost = sum((a['marks_lost'] for a in student_analytics), Decimal('0.00'))
    attempted = sum(a['attempted'] for a in student_analytics)
    total_questions = sum(a['total_questions'] for a in student_analytics)
    correct_count = sum(a['correct_count'] for a in student_analytics)
    wrong_count = sum(a['wrong_count'] for a in student_analytics)
    not_visited_count = sum(a['not_visited_count'] for a in student_analytics)
    total_time_sec = sum(a['total_time_sec'] for a in student_analytics)

    # Aggregate 9-section breakdowns across student's selected attempts
    subj_agg = {}
    diff_agg = {
        'Easy': {'label': 'Easy', 'total': 0, 'attempted': 0, 'correct': 0, 'wrong': 0, 'unattempted': 0},
        'Moderate': {'label': 'Moderate', 'total': 0, 'attempted': 0, 'correct': 0, 'wrong': 0, 'unattempted': 0},
        'Tough': {'label': 'Tough', 'total': 0, 'attempted': 0, 'correct': 0, 'wrong': 0, 'unattempted': 0},
    }
    slot_agg = {}
    time_correct_mins = 0.0
    time_wrong_mins = 0.0
    time_unattempted_mins = 0.0
    perfect_count = 0
    wasted_count = 0
    overtime_count = 0
    confused_count = 0
    potential_gain_total = Decimal('0.00')

    for an in student_analytics:
        time_correct_mins += an['time_correct_mins']
        time_wrong_mins += an['time_wrong_mins']
        time_unattempted_mins += an['time_unattempted_mins']
        ta = an['totals_attempt']
        perfect_count += ta['perfect']
        wasted_count += ta['wasted']
        overtime_count += ta['overtime']
        confused_count += ta['confused']
        potential_gain_total += (an['overall_potential'] - an['total_score'])
        for s in an['subjects_list']:
            sa = subj_agg.setdefault(s['name'], {
                'name': s['name'], 'total': 0, 'attempted': 0, 'correct': 0, 'wrong': 0,
                'not_visited': 0, 'score': Decimal('0.00'), 'max_score': Decimal('0.00'),
                'time_sec': 0, 'potential_gain': Decimal('0.00'),
            })
            sa['total'] += s['total']
            sa['attempted'] += (s['correct'] + s['wrong'])
            sa['correct'] += s['correct']
            sa['wrong'] += s['wrong']
            sa['not_visited'] += s['not_visited']
            sa['score'] += s['score']
            sa['max_score'] += s['max_score']
            sa['time_sec'] += s['time_sec']
            sa['potential_gain'] += s['potential_gain']
        for dt in an['diff_totals']:
            d_dst = diff_agg[dt['label']]
            d_dst['correct'] += dt['correct']
            d_dst['wrong'] += dt['wrong']
            d_dst['unattempted'] += dt['unattempted']
            d_dst['attempted'] += (dt['correct'] + dt['wrong'])
            d_dst['total'] += (dt['correct'] + dt['wrong'] + dt['unattempted'])
        for sl in an['time_slots']:
            se = slot_agg.setdefault(sl['label'], {'label': sl['label'], 'correct': 0, 'wrong': 0, 'total': 0})
            se['correct'] += sl['correct']
            se['wrong'] += sl['wrong']
            se['total'] += sl['total']

    subjects_list = []
    for sa in subj_agg.values():
        sa['not_attempted'] = sa['total'] - sa['attempted']
        sa['accuracy'] = round((sa['correct'] / sa['attempted']) * 100, 1) if sa['attempted'] else 0.0
        sa['time_mins'] = round(sa['time_sec'] / 60, 1)
        sa['potential_score'] = sa['score'] + sa['potential_gain']
        sa['actual_pct'] = round((float(sa['score']) / float(sa['max_score'])) * 100, 1) if sa['max_score'] else 0.0
        sa['potential_pct'] = min(100.0, round((float(sa['potential_score']) / float(sa['max_score'])) * 100, 1)) if sa['max_score'] else 0.0
        subjects_list.append(sa)

    potential_score = total_score + potential_gain_total
    potential_pct = min(100.0, round((float(potential_score) / float(max_score)) * 100, 1)) if max_score else 0.0

    # Weak chapters & repeated mistakes for cumulative view
    chapter_map = {}
    repeated_mistakes = []
    for item in student_exams:
        att = item['attempt']
        for qid, ans in answers_by_attempt.get(att.pk, {}).items():
            q = ans.question
            ch = q.chapter
            ce = chapter_map.setdefault(ch.pk, {
                'subject': ch.subject.name, 'chapter': ch.name,
                'attempted': 0, 'correct': 0, 'wrong': 0, 'marks_lost': Decimal('0.00'),
            })
            if ans.is_correct is not None:
                ce['attempted'] += 1
                if ans.is_correct:
                    ce['correct'] += 1
                else:
                    ce['wrong'] += 1
                    ce['marks_lost'] += abs(ans.marks_awarded)
                    repeated_mistakes.append({
                        'exam_title': item['exam'].title,
                        'subject': ch.subject.name,
                        'chapter': ch.name,
                        'topic': q.topic or '-',
                        'text': q.text[:100],
                    })

    weak_chapters = []
    for ce in chapter_map.values():
        ce['accuracy'] = round((ce['correct'] / ce['attempted']) * 100, 1) if ce['attempted'] else 0.0
        weak_chapters.append(ce)
    weak_chapters.sort(key=lambda x: (x['accuracy'], -float(x['marks_lost'])))

    # Comparative: student vs batch top 10% and top 25% on the SAME exams attempted by this student
    attempted_exam_ids = [item['exam'].pk for item in student_exams]
    peer_totals = []
    for r in batch_data['student_rows']:
        sid = r['student'].pk
        sc_sum = Decimal('0.00')
        mx_sum = Decimal('0.00')
        c_sum = 0
        a_sum = 0
        t_sum = 0.0
        cnt = 0
        for eid in attempted_exam_ids:
            an = per_attempt_analytics.get((eid, sid))
            if an:
                sc_sum += an['total_score']
                mx_sum += an['max_score']
                c_sum += an['correct_count']
                a_sum += an['attempted']
                t_sum += an['total_time_mins']
                cnt += 1
        if cnt > 0 and mx_sum > 0:
            peer_totals.append({
                'sid': sid,
                'pct': (float(sc_sum) / float(mx_sum)) * 100,
                'score': float(sc_sum),
                'accuracy': (c_sum / a_sum) * 100 if a_sum else 0.0,
                'time_mins': t_sum,
            })

    peer_totals.sort(key=lambda x: -x['pct'])
    n_peers = len(peer_totals)
    top10_n = max(1, math.ceil(0.10 * n_peers)) if n_peers else 0
    top25_n = max(1, math.ceil(0.25 * n_peers)) if n_peers else 0

    def _mean_group(group):
        if not group:
            return {'count': 0, 'pct': 0.0, 'score': 0.0, 'accuracy': 0.0, 'time_mins': 0.0}
        m = len(group)
        return {
            'count': m,
            'pct': round(sum(x['pct'] for x in group) / m, 2),
            'score': round(sum(x['score'] for x in group) / m, 2),
            'accuracy': round(sum(x['accuracy'] for x in group) / m, 2),
            'time_mins': round(sum(x['time_mins'] for x in group) / m, 1),
        }

    comparative = {
        'same_exam_count': len(attempted_exam_ids),
        'you': {
            'pct': round((float(total_score) / float(max_score)) * 100, 2) if max_score else 0.0,
            'score': float(total_score),
            'accuracy': round((correct_count / attempted) * 100, 2) if attempted else 0.0,
            'time_mins': round(total_time_sec / 60, 1),
        },
        'top10': _mean_group(peer_totals[:top10_n]),
        'top25': _mean_group(peer_totals[:top25_n]),
    }

    return {
        'has_data': True,
        'single_attempt': student_analytics[0] if len(student_analytics) == 1 else None,
        'student_exams': student_exams,
        'tests_taken': len(student_analytics),
        'missed_count': missed_count,
        'total_score': total_score,
        'max_score': max_score,
        'score_pct': round((float(total_score) / float(max_score)) * 100, 2) if max_score else 0.0,
        'positive_marks': positive_marks,
        'marks_lost': marks_lost,
        'attempted': attempted,
        'total_questions': total_questions,
        'correct_count': correct_count,
        'wrong_count': wrong_count,
        'not_attempted_count': total_questions - attempted,
        'not_visited_count': not_visited_count,
        'accuracy': round((correct_count / attempted) * 100, 2) if attempted else 0.0,
        'total_time_mins': round(total_time_sec / 60, 1),
        'avg_time_per_q_sec': round(total_time_sec / total_questions, 1) if total_questions else 0.0,
        'avg_rank': round(sum(rank_vals) / len(rank_vals), 1) if rank_vals else None,
        'subjects_list': subjects_list,
        'diff_totals': list(diff_agg.values()),
        'time_correct_mins': round(time_correct_mins, 1),
        'time_wrong_mins': round(time_wrong_mins, 1),
        'time_unattempted_mins': round(time_unattempted_mins, 1),
        'time_slots': list(slot_agg.values()),
        'perfect_count': perfect_count,
        'wasted_count': wasted_count,
        'overtime_count': overtime_count,
        'confused_count': confused_count,
        'potential_score': potential_score,
        'potential_pct': potential_pct,
        'trend': trend,
        'weak_chapters': weak_chapters,
        'repeated_mistakes': repeated_mistakes,
        'comparative': comparative,
    }


def compute_paper_tests_for_students(students, date_from=None, date_to=None, category=None):
    """Compute paper test (marks.Mark) summary for batch students, excluding exams linked to OnlineExam."""
    students_list = list(students)
    if not students_list:
        return {'exams': [], 'rows': []}

    marks_qs = (
        Mark.objects.filter(
            student__in=students_list,
            exam__online_exams__isnull=True,
        )
        .select_related('exam__exam_type', 'exam__category', 'subject', 'student')
    )
    if date_from:
        marks_qs = marks_qs.filter(exam__date__gte=date_from)
    if date_to:
        marks_qs = marks_qs.filter(exam__date__lte=date_to)
    if category:
        marks_qs = marks_qs.filter(exam__category=category)

    exam_map = {}
    student_exam_marks = defaultdict(dict)
    for mk in marks_qs:
        ex = mk.exam
        exam_map[ex.pk] = ex
        key = (ex.pk, mk.student_id)
        entry = student_exam_marks[key]
        entry.setdefault('subjects', {})[mk.subject.name] = (
            'Absent' if mk.is_absent else float(mk.marks_obtained or 0)
        )
        if not mk.is_absent and mk.marks_obtained is not None:
            entry['total'] = entry.get('total', Decimal('0.00')) + mk.marks_obtained
            entry['max_total'] = entry.get('max_total', 0) + ex.max_marks

    ordered_exams = sorted(exam_map.values(), key=lambda e: (e.date, e.pk))
    rows = []
    for st in students_list:
        per_exam = []
        tot = Decimal('0.00')
        mx = 0
        for ex in ordered_exams:
            info = student_exam_marks.get((ex.pk, st.pk))
            if info:
                t_val = info.get('total', Decimal('0.00'))
                m_val = info.get('max_total', 0)
                pct = round((float(t_val) / m_val) * 100, 1) if m_val else 0.0
                tot += t_val
                mx += m_val
                per_exam.append({
                    'exam': ex,
                    'subjects': info['subjects'],
                    'total': float(t_val),
                    'pct': pct,
                })
        overall_pct = round((float(tot) / mx) * 100, 1) if mx else None
        if per_exam:
            rows.append({
                'student': st,
                'per_exam': per_exam,
                'total': float(tot),
                'pct': overall_pct,
                'rank': None,
            })

    rows.sort(key=lambda r: -(r['pct'] or 0.0))
    for idx, r in enumerate(rows, start=1):
        r['rank'] = idx

    return {'exams': ordered_exams, 'rows': rows}
