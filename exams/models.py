from decimal import Decimal, InvalidOperation
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from accounts.models import AcademicYear
from marks.models import Exam as MarksExam, ExamCategory, Subject
from students.models import Student


class Batch(models.Model):
    name = models.CharField(max_length=120)
    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.PROTECT,
        related_name='exam_batches',
    )
    students = models.ManyToManyField(
        Student,
        blank=True,
        related_name='exam_batches',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ['name', 'academic_year']
        ordering = ['-created_at', 'name']
        verbose_name_plural = 'Batches'

    def __str__(self):
        return f"{self.name} ({self.academic_year})"


class Chapter(models.Model):
    YEAR_1 = '1'
    YEAR_2 = '2'
    YEAR_CHOICES = [
        (YEAR_1, '1st Year'),
        (YEAR_2, '2nd Year'),
    ]

    subject = models.ForeignKey(
        Subject,
        on_delete=models.PROTECT,
        related_name='chapters',
    )
    name = models.CharField(max_length=150)
    class_year = models.CharField(max_length=1, choices=YEAR_CHOICES)

    class Meta:
        unique_together = ['subject', 'name', 'class_year']
        ordering = ['subject__name', 'class_year', 'name']

    def __str__(self):
        return f"{self.subject.name} ({self.get_class_year_display()}) — {self.name}"


class Question(models.Model):
    TYPE_SINGLE = 'single'
    TYPE_NUMERICAL = 'numerical'
    TYPE_CHOICES = [
        (TYPE_SINGLE, 'Single Choice'),
        (TYPE_NUMERICAL, 'Numerical'),
    ]

    DIFF_EASY = 'easy'
    DIFF_MEDIUM = 'medium'
    DIFF_HARD = 'hard'
    DIFFICULTY_CHOICES = [
        (DIFF_EASY, 'Easy'),
        (DIFF_MEDIUM, 'Medium'),
        (DIFF_HARD, 'Hard'),
    ]

    STATUS_DRAFT = 'draft'
    STATUS_READY = 'ready'
    STATUS_CHOICES = [
        (STATUS_DRAFT, 'Draft'),
        (STATUS_READY, 'Ready'),
    ]

    chapter = models.ForeignKey(
        Chapter,
        on_delete=models.PROTECT,
        related_name='questions',
    )
    topic = models.CharField(max_length=150, blank=True)
    difficulty = models.CharField(
        max_length=10,
        choices=DIFFICULTY_CHOICES,
        default=DIFF_MEDIUM,
    )
    question_type = models.CharField(
        max_length=15,
        choices=TYPE_CHOICES,
        default=TYPE_SINGLE,
    )
    text = models.TextField()
    image = models.ImageField(upload_to='exams/questions/', blank=True, null=True)
    options = models.JSONField(default=dict, blank=True)
    correct_answer = models.CharField(max_length=50)
    solution = models.TextField(blank=True)
    ideal_seconds = models.PositiveIntegerField(default=120)
    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default=STATUS_DRAFT,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_questions',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def clean(self):
        super().clean()
        ans = (self.correct_answer or '').strip()
        if self.question_type == self.TYPE_SINGLE:
            opts = self.options or {}
            missing = [k for k in ('A', 'B', 'C', 'D') if not str(opts.get(k, '')).strip()]
            if missing:
                raise ValidationError(
                    f"Single-choice questions require non-empty options A, B, C, D (missing: {', '.join(missing)})."
                )
            if ans.upper() not in {'A', 'B', 'C', 'D'}:
                raise ValidationError("For single-choice questions, correct answer must be A, B, C, or D.")
            self.correct_answer = ans.upper()
        elif self.question_type == self.TYPE_NUMERICAL:
            try:
                val = Decimal(ans)
                if not val.is_finite():
                    raise InvalidOperation()
            except (InvalidOperation, ValueError):
                raise ValidationError("For numerical questions, correct answer must be a valid number.")
            self.correct_answer = ans

    def __str__(self):
        return f"[{self.get_question_type_display()}] {self.chapter.name}: {self.text[:60]}"


class DPP(models.Model):
    title = models.CharField(max_length=200)
    chapter = models.ForeignKey(
        Chapter,
        on_delete=models.PROTECT,
        related_name='dpps',
    )
    questions = models.ManyToManyField(
        Question,
        blank=True,
        related_name='dpps',
    )
    batches = models.ManyToManyField(
        Batch,
        blank=True,
        related_name='dpps',
    )
    visible_from = models.DateTimeField(null=True, blank=True)
    visible_until = models.DateTimeField(null=True, blank=True)
    is_published = models.BooleanField(default=False)
    show_solutions = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'DPP'
        verbose_name_plural = 'DPPs'

    def is_visible_now(self, now=None):
        now = now or timezone.now()
        if not self.is_published:
            return False
        if self.visible_from and now < self.visible_from:
            return False
        if self.visible_until and now > self.visible_until:
            return False
        return True

    def __str__(self):
        return f"{self.title} ({self.chapter.name})"


class ExamTemplate(models.Model):
    name = models.CharField(max_length=150, unique=True)
    duration_minutes = models.PositiveIntegerField(default=180)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def total_questions(self):
        return sum(s.question_count for s in self.sections.all())

    def total_marks(self):
        return sum(s.question_count * s.marks_correct for s in self.sections.all())

    def __str__(self):
        return f"{self.name} ({self.duration_minutes} min)"


class ExamTemplateSection(models.Model):
    template = models.ForeignKey(
        ExamTemplate,
        on_delete=models.CASCADE,
        related_name='sections',
    )
    subject = models.ForeignKey(
        Subject,
        on_delete=models.PROTECT,
        related_name='exam_template_sections',
    )
    question_type = models.CharField(max_length=15, choices=Question.TYPE_CHOICES)
    question_count = models.PositiveIntegerField()
    marks_correct = models.DecimalField(max_digits=5, decimal_places=2, default=4)
    marks_wrong = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=1,
        help_text='Marks deducted for a wrong answer (e.g. 1 means -1).',
    )
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['order', 'id']
        unique_together = ['template', 'subject', 'question_type']

    def __str__(self):
        return f"{self.template.name}: {self.subject.name} ({self.get_question_type_display()}) x {self.question_count}"


class OnlineExam(models.Model):
    TYPE_PRACTICE = 'practice'
    TYPE_MOCK = 'mock'
    TYPE_EXIT = 'exit'
    EXAM_TYPE_CHOICES = [
        (TYPE_PRACTICE, 'Practice'),
        (TYPE_MOCK, 'Mock'),
        (TYPE_EXIT, 'Exit Exam'),
    ]

    title = models.CharField(max_length=200)
    exam_type = models.CharField(
        max_length=20,
        choices=EXAM_TYPE_CHOICES,
        default=TYPE_MOCK,
    )
    category = models.ForeignKey(
        ExamCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='online_exams',
    )
    template = models.ForeignKey(
        ExamTemplate,
        on_delete=models.PROTECT,
        related_name='online_exams',
    )
    batches = models.ManyToManyField(
        Batch,
        blank=True,
        related_name='online_exams',
    )
    students = models.ManyToManyField(
        Student,
        blank=True,
        related_name='direct_online_exams',
        help_text='Optional: assign individual students across any sections directly.',
    )
    questions = models.ManyToManyField(
        Question,
        through='OnlineExamQuestion',
        related_name='online_exams',
    )
    window_start = models.DateTimeField()
    window_end = models.DateTimeField()
    duration_minutes = models.PositiveIntegerField(default=180)
    late_entry_minutes = models.PositiveIntegerField(
        default=30,
        help_text='Minutes after window_start a student is still allowed to start.',
    )
    shuffle_questions = models.BooleanField(default=True)
    shuffle_options = models.BooleanField(default=True)
    is_published = models.BooleanField(default=False)
    result_released = models.BooleanField(default=False)
    linked_marks_exam = models.ForeignKey(
        MarksExam,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='online_exams',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_online_exams',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-window_start']

    def validate_question_counts(self):
        """Return a list of error messages if assigned ready questions do not match template sections."""
        errors = []
        sections = list(self.template.sections.select_related('subject').all())
        if not sections:
            errors.append('Exam template has no sections defined.')
            return errors

        assigned_qs = (
            self.exam_questions.select_related('question__chapter__subject')
            .filter(question__status=Question.STATUS_READY)
        )
        counts = {}
        for eq in assigned_qs:
            q = eq.question
            key = (q.chapter.subject_id, q.question_type)
            counts[key] = counts.get(key, 0) + 1

        expected_keys = set()
        for sec in sections:
            key = (sec.subject_id, sec.question_type)
            expected_keys.add(key)
            actual = counts.get(key, 0)
            if actual != sec.question_count:
                errors.append(
                    f"{sec.subject.name} ({sec.get_question_type_display()}): "
                    f"expected {sec.question_count}, found {actual}."
                )

        extra_keys = set(counts.keys()) - expected_keys
        if extra_keys:
            errors.append('Exam contains questions from subjects/types not in the template.')
        return errors

    def clean(self):
        super().clean()
        if self.window_start and self.window_end and self.window_end <= self.window_start:
            raise ValidationError('window_end must be after window_start.')
        if self.pk and self.is_published:
            errs = self.validate_question_counts()
            if errs:
                raise ValidationError('Cannot publish exam: ' + ' '.join(errs))

    def __str__(self):
        return self.title


class OnlineExamQuestion(models.Model):
    online_exam = models.ForeignKey(
        OnlineExam,
        on_delete=models.CASCADE,
        related_name='exam_questions',
    )
    question = models.ForeignKey(
        Question,
        on_delete=models.PROTECT,
        related_name='exam_placements',
    )
    order = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = ['online_exam', 'question']
        ordering = ['order', 'id']

    def __str__(self):
        return f"{self.online_exam.title} — Q{self.order or self.pk}"


class ExamAttempt(models.Model):
    STATUS_IN_PROGRESS = 'in_progress'
    STATUS_SUBMITTED = 'submitted'
    STATUS_CHOICES = [
        (STATUS_IN_PROGRESS, 'In Progress'),
        (STATUS_SUBMITTED, 'Submitted'),
    ]

    online_exam = models.ForeignKey(
        OnlineExam,
        on_delete=models.CASCADE,
        related_name='attempts',
    )
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name='exam_attempts',
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_IN_PROGRESS)
    started_at = models.DateTimeField(default=timezone.now)
    server_end_time = models.DateTimeField()
    submitted_at = models.DateTimeField(null=True, blank=True)
    auto_submitted = models.BooleanField(default=False)
    question_order = models.JSONField(default=list)
    option_orders = models.JSONField(default=dict)
    tab_switch_count = models.PositiveIntegerField(default=0)
    tab_switch_events = models.JSONField(default=list, blank=True)
    total_score = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)
    subject_scores = models.JSONField(default=dict, blank=True)

    class Meta:
        unique_together = ['online_exam', 'student']
        ordering = ['-started_at']

    def __str__(self):
        return f"{self.student.admission_number} — {self.online_exam.title} ({self.status})"


class AttemptAnswer(models.Model):
    STATE_NOT_VISITED = 'not_visited'
    STATE_NOT_ANSWERED = 'not_answered'
    STATE_ANSWERED = 'answered'
    STATE_MARKED = 'marked'
    STATE_ANSWERED_MARKED = 'answered_marked'
    STATE_CHOICES = [
        (STATE_NOT_VISITED, 'Not Visited'),
        (STATE_NOT_ANSWERED, 'Not Answered'),
        (STATE_ANSWERED, 'Answered'),
        (STATE_MARKED, 'Marked for Review'),
        (STATE_ANSWERED_MARKED, 'Answered & Marked for Review'),
    ]

    attempt = models.ForeignKey(
        ExamAttempt,
        on_delete=models.CASCADE,
        related_name='answers',
    )
    question = models.ForeignKey(
        Question,
        on_delete=models.PROTECT,
        related_name='attempt_answers',
    )
    selected_answer = models.CharField(max_length=50, blank=True, default='')
    state = models.CharField(max_length=25, choices=STATE_CHOICES, default=STATE_NOT_VISITED)
    time_spent_seconds = models.PositiveIntegerField(default=0)
    is_correct = models.BooleanField(null=True, blank=True)
    marks_awarded = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ['attempt', 'question']

    def __str__(self):
        return f"{self.attempt_id} Q{self.question_id}: {self.state}"


class QuestionVisitEvent(models.Model):
    attempt = models.ForeignKey(
        ExamAttempt,
        on_delete=models.CASCADE,
        related_name='visit_events',
    )
    question = models.ForeignKey(
        Question,
        on_delete=models.PROTECT,
        related_name='visit_events',
    )
    entered_at = models.DateTimeField(default=timezone.now)
    duration_seconds = models.PositiveIntegerField(default=0)
    action = models.CharField(max_length=30, blank=True, default='visit')

    class Meta:
        ordering = ['entered_at', 'id']


class ExamQueueEntry(models.Model):
    STATUS_WAITING = 'waiting'
    STATUS_ADMITTED = 'admitted'
    STATUS_CHOICES = [
        (STATUS_WAITING, 'Waiting'),
        (STATUS_ADMITTED, 'Admitted'),
    ]

    online_exam = models.ForeignKey(
        OnlineExam,
        on_delete=models.CASCADE,
        related_name='queue_entries',
    )
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name='exam_queue_entries',
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_WAITING)
    queued_at = models.DateTimeField(auto_now_add=True)
    admitted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = ['online_exam', 'student']
        ordering = ['queued_at', 'id']

    def __str__(self):
        return f"{self.student.admission_number} — {self.online_exam.title} ({self.status})"
