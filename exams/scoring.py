from decimal import Decimal, InvalidOperation
from django.db import transaction
from marks.models import Mark
from .models import AttemptAnswer, Question


def _answers_match(question, selected_raw):
    selected = (selected_raw or '').strip()
    if not selected:
        return None  # unattempted

    expected = (question.correct_answer or '').strip()
    if question.question_type == Question.TYPE_SINGLE:
        return selected.upper() == expected.upper()

    try:
        return Decimal(selected) == Decimal(expected)
    except (InvalidOperation, ValueError):
        return False


def score_attempt(attempt):
    """Score all AttemptAnswer rows for an ExamAttempt and update total/subject scores.

    If online_exam.linked_marks_exam is set, writes subject totals into marks.Mark.
    """
    exam = attempt.online_exam
    rules = {}
    for sec in exam.template.sections.select_related('subject').all():
        rules[(sec.subject_id, sec.question_type)] = (sec.marks_correct, sec.marks_wrong, sec.subject)

    answers = list(attempt.answers.select_related('question__chapter__subject').all())
    total_score = Decimal('0.00')
    subject_totals = {}
    subject_objs = {}

    with transaction.atomic():
        for ans in answers:
            q = ans.question
            subj = q.chapter.subject
            subject_objs[subj.pk] = subj
            marks_correct, marks_wrong, _ = rules.get(
                (subj.pk, q.question_type),
                (Decimal('4.00'), Decimal('1.00'), subj),
            )

            match = _answers_match(q, ans.selected_answer)
            if match is None:
                ans.is_correct = None
                ans.marks_awarded = Decimal('0.00')
            elif match:
                ans.is_correct = True
                ans.marks_awarded = marks_correct
            else:
                ans.is_correct = False
                ans.marks_awarded = -marks_wrong

            ans.save(update_fields=['is_correct', 'marks_awarded'])
            total_score += ans.marks_awarded
            subject_totals[subj.pk] = subject_totals.get(subj.pk, Decimal('0.00')) + ans.marks_awarded

        subject_scores_json = {
            subject_objs[sid].name: float(round(val, 2))
            for sid, val in subject_totals.items()
        }
        attempt.total_score = round(total_score, 2)
        attempt.subject_scores = subject_scores_json
        attempt.save(update_fields=['total_score', 'subject_scores'])

        if exam.linked_marks_exam_id:
            for sid, subj_total in subject_totals.items():
                Mark.objects.update_or_create(
                    student=attempt.student,
                    exam=exam.linked_marks_exam,
                    subject=subject_objs[sid],
                    defaults={
                        'marks_obtained': round(subj_total, 2),
                        'is_absent': False,
                    },
                )

    return attempt
