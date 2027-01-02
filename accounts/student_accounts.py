import io
import secrets
import openpyxl
from django.db import transaction
from django.http import HttpResponse

from students.models import Student

from .models import User

DEFAULT_STUDENT_PASSWORD = 'srinri@2026'


def generate_temp_password(length=10):
    return DEFAULT_STUDENT_PASSWORD


def _create_student_user(student, username, password):
    user = User.objects.create_user(
        username=username,
        password=password,
        role=User.ROLE_STUDENT,
        first_name=(student.name or '')[:30],
        email=student.email or '',
        must_change_password=True,
    )
    student.user = user
    student.save(update_fields=['user'])
    return user


def _is_resettable(user):
    """Only plain student accounts may have their password reset."""
    return user.role == User.ROLE_STUDENT and not user.is_superuser and not user.is_staff


def reset_student_passwords(students_qs=None, dry_run=False):
    """Give students DEFAULT_STUDENT_PASSWORD and force a change at next login.

    Active students without an account get one (username = admission number).
    With students_qs=None every student-role account is reset; otherwise only
    accounts belonging to the active students in students_qs.
    Admin, faculty, accounts, staff and superuser accounts are never modified.

    Returns {'created': int, 'linked': int, 'reset': int, 'skipped': [str, ...]}.
    """
    scope = Student.objects.all() if students_qs is None else students_qs
    active = scope.filter(is_active=True)
    result = {'created': 0, 'linked': 0, 'reset': 0, 'skipped': []}

    with transaction.atomic():
        accounts = User.objects.filter(
            role=User.ROLE_STUDENT, is_superuser=False, is_staff=False,
        )
        if students_qs is not None:
            accounts = accounts.filter(student_profile__in=active)
        # Evaluate before creating accounts, so new ones are not counted twice.
        to_reset = list(accounts)

        for student in active.select_related('user').order_by('admission_number'):
            if student.user:
                if not _is_resettable(student.user):
                    result['skipped'].append(
                        f'{student.admission_number}: linked to a non-student account'
                    )
                continue

            username = student.admission_number.strip()
            if not username:
                result['skipped'].append(f'Student #{student.pk}: blank admission number')
                continue

            existing = User.objects.filter(username__iexact=username).first()
            if existing is None:
                if not dry_run:
                    _create_student_user(student, username, DEFAULT_STUDENT_PASSWORD)
                result['created'] += 1
            elif _is_resettable(existing) and not Student.objects.filter(user=existing).exists():
                if not dry_run:
                    student.user = existing
                    student.save(update_fields=['user'])
                if existing not in to_reset:
                    to_reset.append(existing)
                result['linked'] += 1
            else:
                result['skipped'].append(
                    f'{student.admission_number}: username already used by another account'
                )

        if not dry_run:
            for user in to_reset:
                user.set_password(DEFAULT_STUDENT_PASSWORD)
                user.must_change_password = True
                user.save(update_fields=['password', 'must_change_password'])
        result['reset'] = len(to_reset)

    return result


def bulk_create_student_accounts(students_qs, filename='student_accounts.xlsx'):
    """Create student User accounts with random temporary passwords for students without accounts.

    Returns an HttpResponse containing the one-time Excel workbook, or None if no accounts were created.
    Plaintext temporary passwords are never persisted and exist only in the returned response.
    """
    eligible = (
        students_qs.filter(is_active=True, user__isnull=True)
        .select_related('section__group')
        .order_by('admission_number')
    )

    rows = []
    with transaction.atomic():
        for student in eligible:
            base_username = student.admission_number.strip()
            if not base_username or User.objects.filter(username=base_username).exists():
                continue
            temp_password = generate_temp_password()
            user = _create_student_user(student, base_username, temp_password)
            rows.append((
                student.admission_number,
                student.name,
                str(student.section or ''),
                user.username,
                temp_password,
            ))

    if not rows:
        return None

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Student Accounts'
    ws.append(['Admission Number', 'Student Name', 'Section', 'Username', 'Temporary Password'])
    for row in rows:
        ws.append(list(row))

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    response = HttpResponse(
        buf.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response['Cache-Control'] = 'no-store'
    return response
