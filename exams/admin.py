from django.contrib import admin, messages
from django.utils import timezone
from accounts.admin_actions import ResetStudentPasswordsMixin
from accounts.student_accounts import bulk_create_student_accounts
from students.models import Student
from .models import (
    AttemptAnswer,
    Batch,
    Chapter,
    DPP,
    ExamAttempt,
    ExamQueueEntry,
    ExamTemplate,
    ExamTemplateSection,
    OnlineExam,
    OnlineExamQuestion,
    Question,
    QuestionVisitEvent,
)


@admin.register(Batch)
class BatchAdmin(ResetStudentPasswordsMixin, admin.ModelAdmin):
    list_display = ('name', 'academic_year', 'student_count', 'created_at')
    list_filter = ('academic_year',)
    search_fields = ('name',)
    filter_horizontal = ('students',)
    actions = ['bulk_create_student_accounts_action', 'reset_student_passwords_action']

    def students_for(self, queryset):
        return Student.objects.filter(exam_batches__in=queryset).distinct()

    @admin.display(description='Students')
    def student_count(self, obj):
        return obj.students.count()

    @admin.action(description='Create student login accounts & download one-time Excel')
    def bulk_create_student_accounts_action(self, request, queryset):
        students_qs = Student.objects.filter(exam_batches__in=queryset).distinct()
        response = bulk_create_student_accounts(students_qs, filename='batch_student_accounts.xlsx')
        if response is None:
            self.message_user(
                request,
                'No active students without existing login accounts were found in the selected batch(es).',
                level=messages.WARNING,
            )
            return None
        return response


@admin.register(Chapter)
class ChapterAdmin(admin.ModelAdmin):
    list_display = ('name', 'subject', 'class_year')
    list_filter = ('subject', 'class_year')
    search_fields = ('name', 'subject__name')


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ('short_text', 'chapter', 'topic', 'question_type', 'difficulty', 'status', 'ideal_seconds')
    list_filter = ('status', 'question_type', 'difficulty', 'chapter__subject', 'chapter__class_year')
    search_fields = ('text', 'topic', 'chapter__name')

    @admin.display(description='Question')
    def short_text(self, obj):
        return obj.text[:70] + ('...' if len(obj.text) > 70 else '')


@admin.register(DPP)
class DPPAdmin(admin.ModelAdmin):
    list_display = ('title', 'chapter', 'is_published', 'show_solutions', 'visible_from', 'visible_until', 'question_count')
    list_filter = ('is_published', 'show_solutions', 'chapter__subject', 'batches')
    search_fields = ('title', 'chapter__name')
    filter_horizontal = ('questions', 'batches')
    actions = ['publish_dpps', 'hide_dpps', 'release_solutions', 'hide_solutions']

    @admin.display(description='Questions')
    def question_count(self, obj):
        return obj.questions.count()

    @admin.action(description='Publish selected DPPs')
    def publish_dpps(self, request, queryset):
        now = timezone.now()
        queryset.filter(visible_from__isnull=True).update(visible_from=now)
        updated = queryset.update(is_published=True)
        self.message_user(request, f'Published {updated} DPP(s).', level=messages.SUCCESS)

    @admin.action(description='Hide selected DPPs')
    def hide_dpps(self, request, queryset):
        updated = queryset.update(is_published=False)
        self.message_user(request, f'Hidden {updated} DPP(s).', level=messages.SUCCESS)

    @admin.action(description='Release solutions for selected DPPs')
    def release_solutions(self, request, queryset):
        updated = queryset.update(show_solutions=True)
        self.message_user(request, f'Released solutions for {updated} DPP(s).', level=messages.SUCCESS)

    @admin.action(description='Hide solutions for selected DPPs')
    def hide_solutions(self, request, queryset):
        updated = queryset.update(show_solutions=False)
        self.message_user(request, f'Hid solutions for {updated} DPP(s).', level=messages.SUCCESS)


class ExamTemplateSectionInline(admin.TabularInline):
    model = ExamTemplateSection
    extra = 1


@admin.register(ExamTemplate)
class ExamTemplateAdmin(admin.ModelAdmin):
    list_display = ('name', 'duration_minutes', 'total_questions', 'total_marks')
    inlines = [ExamTemplateSectionInline]


class OnlineExamQuestionInline(admin.TabularInline):
    model = OnlineExamQuestion
    extra = 0
    raw_id_fields = ('question',)


@admin.register(OnlineExam)
class OnlineExamAdmin(admin.ModelAdmin):
    list_display = ('title', 'exam_type', 'category', 'template', 'window_start', 'window_end', 'duration_minutes', 'is_published', 'result_released')
    list_filter = ('exam_type', 'category', 'is_published', 'result_released', 'template')
    filter_horizontal = ('batches',)
    inlines = [OnlineExamQuestionInline]


@admin.register(ExamAttempt)
class ExamAttemptAdmin(admin.ModelAdmin):
    list_display = ('student', 'online_exam', 'status', 'started_at', 'server_end_time', 'submitted_at', 'auto_submitted', 'tab_switch_count', 'total_score')
    list_filter = ('status', 'auto_submitted', 'online_exam')
    search_fields = ('student__admission_number', 'student__name', 'online_exam__title')


@admin.register(ExamQueueEntry)
class ExamQueueEntryAdmin(admin.ModelAdmin):
    list_display = ('student', 'online_exam', 'status', 'queued_at', 'admitted_at')
    list_filter = ('status', 'online_exam')
