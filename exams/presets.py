from decimal import Decimal
from django.db import transaction
from marks.models import Subject
from .models import ExamTemplate, ExamTemplateSection, Question


def ensure_jee_main_preset():
    """Create or return the editable 'JEE Main' ExamTemplate preset.

    Maths, Physics, Chemistry: each 20 single choice + 5 numerical, +4 / -1, 180 minutes.
    """
    with transaction.atomic():
        template, created = ExamTemplate.objects.get_or_create(
            name='JEE Main',
            defaults={
                'duration_minutes': 180,
                'description': 'JEE Main pattern: Maths, Physics, Chemistry — 20 Single Choice + 5 Numerical each (+4 / -1), 180 minutes.',
            },
        )
        if not created and template.sections.exists():
            return template, False

        template.duration_minutes = 180
        template.save(update_fields=['duration_minutes'])

        order = 1
        for subj_name in ('Maths', 'Physics', 'Chemistry'):
            subject, _ = Subject.objects.get_or_create(name=subj_name)
            for qtype, count in ((Question.TYPE_SINGLE, 20), (Question.TYPE_NUMERICAL, 5)):
                ExamTemplateSection.objects.update_or_create(
                    template=template,
                    subject=subject,
                    question_type=qtype,
                    defaults={
                        'question_count': count,
                        'marks_correct': Decimal('4.00'),
                        'marks_wrong': Decimal('1.00'),
                        'order': order,
                    },
                )
                order += 1
        return template, True
