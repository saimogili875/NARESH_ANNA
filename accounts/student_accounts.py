import io
import secrets
import openpyxl
from django.db import transaction
from django.http import HttpResponse

from .models import User

_PW_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789'


def generate_temp_password(length=10):
    return ''.join(secrets.choice(_PW_ALPHABET) for _ in range(length))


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
            user = User.objects.create_user(
                username=base_username,
                password=temp_password,
                role=User.ROLE_STUDENT,
                first_name=(student.name or '')[:30],
                email=student.email or '',
                must_change_password=True,
            )
            student.user = user
            student.save(update_fields=['user'])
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
