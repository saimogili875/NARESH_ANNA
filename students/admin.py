from django.contrib import admin, messages
from accounts.student_accounts import bulk_create_student_accounts
from .models import Student


@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    list_display = ('admission_number', 'name', 'section', 'email', 'user', 'is_active')
    list_filter = ('is_active', 'academic_year', 'section__group', 'section')
    search_fields = ('admission_number', 'name', 'email', 'mobile')
    raw_id_fields = ('user',)
    actions = ['bulk_create_student_accounts_action']

    @admin.action(description='Create student login accounts & download one-time Excel')
    def bulk_create_student_accounts_action(self, request, queryset):
        response = bulk_create_student_accounts(queryset, filename='student_accounts.xlsx')
        if response is None:
            self.message_user(
                request,
                'No active students without existing login accounts were selected.',
                level=messages.WARNING,
            )
            return None
        return response
