from django.contrib import messages

from .student_accounts import reset_student_passwords


class ResetStudentPasswordsMixin:
    """Admin action for models whose selection maps to a set of students."""

    def students_for(self, queryset):
        raise NotImplementedError

    def has_reset_student_passwords_permission(self, request):
        return request.user.has_perm('accounts.change_user')

    def reset_student_passwords_action(self, request, queryset):
        result = reset_student_passwords(self.students_for(queryset))
        self.message_user(
            request,
            f"Default password set: {result['reset']} reset, {result['created']} created.",
            level=messages.SUCCESS,
        )
        if result['skipped']:
            self.message_user(
                request, 'Skipped ' + '; '.join(result['skipped']), level=messages.WARNING,
            )

    reset_student_passwords_action.short_description = 'Reset student passwords to the default'
    reset_student_passwords_action.allowed_permissions = ('reset_student_passwords',)
