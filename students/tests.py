from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from django.core.files.uploadedfile import SimpleUploadedFile
import openpyxl
import io
from accounts.models import User, AcademicYear, Group, Section
from students.models import Student
from faculty.models import Faculty


class StudentAuthorizationAndImportTest(TestCase):
    def setUp(self):
        self.year = AcademicYear.objects.create(name='2026-2027', start_date='2026-06-01', end_date='2027-05-31', is_active=True)
        self.admin = User.objects.create_user(username='admin_user', password='password123', role='admin')
        self.group, _ = Group.objects.get_or_create(code='MPC', defaults={'name': 'MPC'})
        self.sec_a = Section.objects.create(group=self.group, year='1', name='A', academic_year=self.year)
        self.sec_b = Section.objects.create(group=self.group, year='1', name='B', academic_year=self.year)

        self.student_a = Student.objects.create(name='Student Alpha', admission_number='ADM001', section=self.sec_a, academic_year=self.year, mobile='9876543210')
        self.student_b = Student.objects.create(name='Student Beta', admission_number='ADM002', section=self.sec_b, academic_year=self.year, mobile='9876543211')

        self.fac_user = User.objects.create_user(username='fac_user', password='password123', role='faculty')
        self.fac_profile = Faculty.objects.create(user=self.fac_user, employee_id='EMP101', name='Faculty SecA', subject='Physics', phone='9999999999', date_of_joining=timezone.localdate())
        self.fac_profile.assigned_sections.add(self.sec_a)

        self.client = Client()

    def test_sec_204_student_list_faculty_authorization(self):
        self.client.force_login(self.fac_user)
        # Faculty assigned to Sec A should see Student Alpha, but not Student Beta
        res = self.client.get(reverse('student_list'), HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Student Alpha')
        self.assertNotContains(res, 'Student Beta')

        # Searching for Student Beta (mobile/name) should return no results for Faculty A
        res_search = self.client.get(reverse('student_list') + '?q=Beta', HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(res_search.status_code, 200)
        self.assertNotContains(res_search, 'Student Beta')

    def test_file_201_student_import_excel_limits(self):
        self.client.force_login(self.admin)

        # 1. Oversized file (> 5 MB)
        large_content = b'x' * (5 * 1024 * 1024 + 100)
        large_file = SimpleUploadedFile("large.xlsx", large_content, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        res_large = self.client.post(reverse('student_import'), {'file': large_file})
        self.assertEqual(res_large.status_code, 302)

        # 2. Workbook with too many sheets (> 10 sheets)
        wb_sheets = openpyxl.Workbook()
        for i in range(11):
            wb_sheets.create_sheet(f"Sheet_{i}")
        out_sheets = io.BytesIO()
        wb_sheets.save(out_sheets)
        out_sheets.seek(0)
        file_sheets = SimpleUploadedFile("too_many_sheets.xlsx", out_sheets.read(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        res_sheets = self.client.post(reverse('student_import'), {'file': file_sheets})
        self.assertEqual(res_sheets.status_code, 302)

    def test_protected_media_access(self):
        # Anonymous access to media should be denied
        anon_client = Client()
        res_anon = anon_client.get('/media/students/photos/test.jpg')
        self.assertEqual(res_anon.status_code, 401)

        # Logged in admin access
        self.client.force_login(self.admin)
        res_admin = self.client.get('/media/students/photos/test.jpg')
        self.assertEqual(res_admin.status_code, 404)  # 404 because file doesn't exist on disk, not 401/403

    def test_inline_update_safe_error(self):
        self.client.force_login(self.admin)
        # Attempt to set duplicate admission_number
        res = self.client.post(reverse('student_inline_update', args=[self.student_b.pk]), {
            'field': 'admission_number',
            'value': self.student_a.admission_number
        })
        self.assertEqual(res.status_code, 400)
        data = res.json()
        self.assertFalse(data.get('ok'))
        self.assertNotIn('Traceback', data.get('error', ''))

    def test_student_profile_by_roll_number_and_values(self):
        """Test that /students/2499/ correctly routes to student with admission_number 2499,
        and accurately displays attendance, marks (including 0 marks not showing as AB,
        and unrounded decimal totals), and fee breakdown."""
        from decimal import Decimal
        from attendance.models import Attendance
        from marks.models import Exam, ExamType, ExamCategory, Subject, Mark, ExamSubjectMaxMark
        from fees.models import StudentFee, FeePayment

        # Create student with roll number / admission number 2499
        student_2499 = Student.objects.create(
            name='Naresh Kumar',
            admission_number='2499',
            section=self.sec_a,
            academic_year=self.year,
            mobile='9848012345',
            father_name='Ramesh Kumar',
        )
        self.assertNotEqual(student_2499.pk, 2499)

        # 1. Attendance records: 2 Present, 1 Absent (total 3 days, 66.7%)
        Attendance.objects.create(student=student_2499, date='2026-08-01', status='P', section=self.sec_a)
        Attendance.objects.create(student=student_2499, date='2026-08-02', status='P', section=self.sec_a)
        Attendance.objects.create(student=student_2499, date='2026-08-03', status='A', section=self.sec_a)

        # 2. Exam and Marks
        etype, _ = ExamType.objects.get_or_create(name='Unit Test')
        ecat, _ = ExamCategory.objects.get_or_create(name='Regular')
        sub_maths, _ = Subject.objects.get_or_create(name='Mathematics')
        sub_phy, _ = Subject.objects.get_or_create(name='Physics')
        ecat.subjects.add(sub_maths, sub_phy)

        exam = Exam.objects.create(
            exam_type=etype,
            academic_year=self.year,
            group=self.group,
            category=ecat,
            date='2026-08-10',
            max_marks=100
        )
        # Marks: Maths 85.50 (decimal), Physics 0.00 (present and scored 0)
        Mark.objects.create(student=student_2499, exam=exam, subject=sub_maths, marks_obtained=Decimal('85.50'))
        Mark.objects.create(student=student_2499, exam=exam, subject=sub_phy, marks_obtained=Decimal('0.00'), is_absent=False)

        # 3. Fees: Total 50000, Paid 20000, Pending 30000
        sfee = StudentFee.objects.create(student=student_2499, academic_year=self.year, total_fee=Decimal('50000.00'))
        FeePayment.objects.create(
            student_fee=sfee,
            amount=Decimal('20000.00'),
            payment_date='2026-08-05',
            payment_mode='cash',
            receipt_number='REC-2499-1'
        )

        self.client.force_login(self.admin)
        res = self.client.get('/students/2499/')
        self.assertEqual(res.status_code, 200)

        # Verify Student info
        self.assertContains(res, 'Naresh Kumar')
        self.assertContains(res, '2499')
        self.assertContains(res, 'Ramesh Kumar')

        # Verify Attendance
        self.assertContains(res, '66.7%')

        # Verify Marks: 0 marks must NOT be displayed as AB, and decimal total must be exact
        self.assertContains(res, '85.50/100')
        self.assertContains(res, '0/100')
        self.assertNotContains(res, '<span class="badge bg-secondary">AB</span>')
        self.assertContains(res, '85.50/200')

        # Verify Fees
        self.assertContains(res, '50000')
        self.assertContains(res, '20000')
        self.assertContains(res, '30000')
        self.assertContains(res, 'REC-2499-1')

    def test_detail_pages_staff_classes_fees_attendance(self):
        """Test staff, classes, fees, and attendance detail pages:
        verify they require authentication and return 200 with proper context when logged in."""
        # 1. Unauthenticated checks -> must redirect to login
        anon = Client()
        for url in [
            f'/faculty/{self.fac_profile.pk}/',
            f'/sections/{self.sec_a.pk}/',
            f'/fees/{self.student_a.pk}/',
            f'/attendance/section/{self.sec_a.pk}/',
        ]:
            res = anon.get(url)
            self.assertEqual(res.status_code, 302, f"URL {url} should require login")

        # 2. Authenticated checks as admin
        self.client.force_login(self.admin)

        # Staff detail page
        res_fac = self.client.get(f'/faculty/{self.fac_profile.pk}/')
        self.assertEqual(res_fac.status_code, 200)
        self.assertContains(res_fac, self.fac_profile.name)
        self.assertContains(res_fac, self.fac_profile.employee_id)

        # Classes detail page
        res_sec = self.client.get(f'/sections/{self.sec_a.pk}/')
        self.assertEqual(res_sec.status_code, 200)
        self.assertContains(res_sec, self.sec_a.name)
        self.assertContains(res_sec, self.student_a.name)

        # Fees detail page
        res_fee = self.client.get(f'/fees/{self.student_a.pk}/')
        self.assertEqual(res_fee.status_code, 200)
        self.assertContains(res_fee, self.student_a.name)

        # Attendance detail page
        res_att = self.client.get(f'/attendance/section/{self.sec_a.pk}/')
        self.assertEqual(res_att.status_code, 200)
        self.assertContains(res_att, str(self.sec_a))
        self.assertContains(res_att, self.student_a.name)


