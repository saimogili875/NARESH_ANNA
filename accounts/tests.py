from django.test import TestCase, Client
from django.urls import reverse
from accounts.models import User, Group, Section, AcademicYear, LoginLog
from students.models import Student
from captcha.models import CaptchaStore

class LoginAuditLogsTestCase(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='admin_audit', password='Password123!', role='admin', is_staff=True, is_superuser=True
        )
        self.client = Client()

    def test_successful_login_creates_login_log(self):
        hashkey = CaptchaStore.generate_key()
        captcha_response = CaptchaStore.objects.get(hashkey=hashkey).challenge
        res = self.client.post(reverse('login'), {
            'username': 'admin_audit',
            'password': 'Password123!',
            'human_typed': 'true',
            'captcha_0': hashkey,
            'captcha_1': captcha_response,
        })
        self.assertEqual(res.status_code, 302)
        log = LoginLog.objects.filter(username='admin_audit', status='SUCCESS').first()
        self.assertIsNotNone(log)
        self.assertEqual(log.status, 'SUCCESS')

    def test_failed_login_creates_login_log(self):
        hashkey = CaptchaStore.generate_key()
        captcha_response = CaptchaStore.objects.get(hashkey=hashkey).challenge
        res = self.client.post(reverse('login'), {
            'username': 'admin_audit',
            'password': 'WrongPassword!',
            'human_typed': 'true',
            'captcha_0': hashkey,
            'captcha_1': captcha_response,
        })
        self.assertEqual(res.status_code, 200)
        log = LoginLog.objects.filter(username='admin_audit', status='FAILED').first()
        self.assertIsNotNone(log)
        self.assertEqual(log.failure_reason, 'Invalid password')

    def test_invalid_captcha_returns_200_not_500(self):
        hashkey = CaptchaStore.generate_key()
        res = self.client.post(reverse('login'), {
            'username': 'admin_audit',
            'password': 'Password123!',
            'human_typed': 'true',
            'captcha_0': hashkey,
            'captcha_1': 'WRONG_CAPTCHA',
        })
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Invalid CAPTCHA')

    def test_login_logs_view_accessible_by_admin(self):
        self.client.force_login(self.admin)
        res = self.client.get(reverse('login_logs'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Login Audit Logs')

    def test_group_list_view_renders_successfully(self):
        self.client.force_login(self.admin)
        res = self.client.get(reverse('group_list'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Academic Structure')


class GroupSectionSearchAndDeleteTestCase(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='admin_group_test', password='Password123!', role='admin', is_staff=True, is_superuser=True
        )
        self.client = Client()
        self.client.force_login(self.admin)
        self.ay = AcademicYear.objects.create(
            name='2024-2025', is_active=True, start_date='2024-06-01', end_date='2025-05-31'
        )
        self.grp1 = Group.objects.create(name='MPC Group', code='MPC_TEST')
        self.grp2 = Group.objects.create(name='BiPC Group', code='BIPC_TEST')
        self.sec1 = Section.objects.create(group=self.grp1, year='1', name='A', academic_year=self.ay)
        self.sec2 = Section.objects.create(group=self.grp2, year='2', name='B', academic_year=self.ay)

    def test_group_search_exact_and_partial(self):
        res = self.client.get(reverse('group_list') + '?q=MPC_TEST')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'MPC Group')
        self.assertNotContains(res, 'BiPC Group')

    def test_group_search_case_insensitive_and_whitespace(self):
        res = self.client.get(reverse('group_list') + '?q=%20%20bipc_test%20%20')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'BiPC Group')
        self.assertNotContains(res, 'MPC Group')

    def test_group_search_empty_and_no_matches(self):
        res_empty = self.client.get(reverse('group_list') + '?q=')
        self.assertEqual(res_empty.status_code, 200)
        self.assertContains(res_empty, 'MPC Group')
        self.assertContains(res_empty, 'BiPC Group')

        res_none = self.client.get(reverse('group_list') + '?q=NON_EXISTENT_QUERY')
        self.assertEqual(res_none.status_code, 200)
        self.assertNotContains(res_none, 'MPC Group')

    def test_section_search(self):
        res = self.client.get(reverse('group_list') + '?q=B')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'BiPC Group')

    def test_group_delete_get_request_rejected(self):
        res = self.client.get(reverse('group_delete', args=[self.grp1.pk]))
        self.assertEqual(res.status_code, 405)
        self.assertTrue(Group.objects.filter(pk=self.grp1.pk).exists())

    def test_user_toggle_get_request_rejected(self):
        target_user = User.objects.create_user(username='target_toggle', password='Pass123!', role='staff')
        initial_status = target_user.is_active
        res = self.client.get(reverse('user_toggle', args=[target_user.pk]))
        self.assertEqual(res.status_code, 405)
        target_user.refresh_from_db()
        self.assertEqual(target_user.is_active, initial_status)

    def test_user_reset_password_blank_invalid_rejected(self):
        target_user = User.objects.create_user(username='target_reset', password='OldPass123!', role='staff')
        # Test blank password
        res_blank = self.client.post(reverse('user_reset_password', args=[target_user.pk]), {'password': '   '})
        self.assertEqual(res_blank.status_code, 200)
        self.assertContains(res_blank, 'Password cannot be blank')
        self.assertTrue(target_user.check_password('OldPass123!'))

        # Test common/weak password (violates Django validation rules)
        res_weak = self.client.post(reverse('user_reset_password', args=[target_user.pk]), {'password': '123'})
        self.assertEqual(res_weak.status_code, 200)
        self.assertTrue(target_user.check_password('OldPass123!'))

    def test_missing_credentials_rejection_no_failed_log_or_axes_lockout(self):
        anon_client = Client()
        initial_log_count = LoginLog.objects.filter(username='admin_autofill', status='FAILED').count()
        res = anon_client.post(reverse('login'), {
            'username': '',
            'password': '',
        })
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Please enter both username and password')
        new_log_count = LoginLog.objects.filter(username='admin_autofill', status='FAILED').count()
        self.assertEqual(new_log_count, initial_log_count)



    def test_section_delete_get_request_rejected(self):
        res = self.client.get(reverse('section_delete', args=[self.sec1.pk]))
        self.assertEqual(res.status_code, 405)
        self.assertTrue(Section.objects.filter(pk=self.sec1.pk).exists())

    def test_group_delete_with_students_blocked(self):
        Student.objects.create(
            admission_number='ST101', name='John Doe', section=self.sec1, academic_year=self.ay
        )
        res = self.client.post(reverse('group_delete', args=[self.grp1.pk]), follow=True)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Cannot delete group')
        self.assertTrue(Group.objects.filter(pk=self.grp1.pk).exists())
        self.assertTrue(Student.objects.filter(admission_number='ST101').exists())

    def test_section_delete_with_students_blocked(self):
        Student.objects.create(
            admission_number='ST102', name='Jane Doe', section=self.sec1, academic_year=self.ay
        )
        res = self.client.post(reverse('section_delete', args=[self.sec1.pk]), follow=True)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Cannot delete section')
        self.assertTrue(Section.objects.filter(pk=self.sec1.pk).exists())
        self.assertTrue(Student.objects.filter(admission_number='ST102').exists())

    def test_empty_group_and_section_delete_succeeds(self):
        sec_pk = self.sec1.pk
        res_sec = self.client.post(reverse('section_delete', args=[sec_pk]), follow=True)
        self.assertEqual(res_sec.status_code, 200)
        self.assertFalse(Section.objects.filter(pk=sec_pk).exists())

        grp_pk = self.grp1.pk
        res_grp = self.client.post(reverse('group_delete', args=[grp_pk]), follow=True)
        self.assertEqual(res_grp.status_code, 200)
        self.assertFalse(Group.objects.filter(pk=grp_pk).exists())


from django.test import override_settings

class IPWhitelistMiddlewareTestCase(TestCase):
    @override_settings(
        ALLOWED_CLIENT_IPS=['1.2.3.4'],
        TRUSTED_PROXY_IPS=['10.0.0.1'],
        IP_WHITELIST_EXEMPT_PATHS=['/healthz']
    )
    def test_ip_whitelisting_behind_trusted_proxy(self):
        res_allowed = self.client.get('/login/', REMOTE_ADDR='10.0.0.1', HTTP_X_FORWARDED_FOR='1.2.3.4')
        self.assertEqual(res_allowed.status_code, 200)

        res_blocked = self.client.get('/login/', REMOTE_ADDR='10.0.0.1', HTTP_X_FORWARDED_FOR='5.6.7.8')
        self.assertEqual(res_blocked.status_code, 403)


class SecuritySettingsTestCase(TestCase):
    @override_settings(
        DEBUG=False,
        SESSION_COOKIE_SECURE=True,
        CSRF_COOKIE_SECURE=True,
        SECURE_SSL_REDIRECT=False,
    )
    def test_secure_cookies_in_production_settings(self):
        res = self.client.get('/login/', HTTP_X_FORWARDED_PROTO='https')
        self.assertEqual(res.status_code, 200)
        self.assertIn('csrftoken', res.cookies)
        self.assertTrue(res.cookies['csrftoken']['secure'])


from unittest.mock import patch
from django.contrib.messages.storage.fallback import FallbackStorage
from accounts.admin import GroupAdmin, SectionAdmin
from django.contrib.admin.sites import AdminSite


class GroupDeletionRulesTestCase(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='admin_del_test', password='Password123!', role='admin', is_staff=True, is_superuser=True
        )
        self.staff = User.objects.create_user(
            username='staff_del_test', password='Password123!', role='faculty', is_staff=False, is_superuser=False
        )
        self.client = Client()
        self.client.force_login(self.admin)
        self.ay = AcademicYear.objects.create(
            name='2024-2025', is_active=True, start_date='2024-06-01', end_date='2025-05-31'
        )

    def test_group_with_0_sections_and_0_students_deletes(self):
        grp = Group.objects.create(name='EmptyGroup', code='EMPTY1')
        res = self.client.post(reverse('group_delete', args=[grp.pk]), follow=True)
        self.assertEqual(res.status_code, 200)
        self.assertFalse(Group.objects.filter(pk=grp.pk).exists())

    def test_group_with_sections_and_0_students_needs_confirm(self):
        grp = Group.objects.create(name='GroupWithSec', code='GWSEC1')
        sec = Section.objects.create(group=grp, year='1', name='A', academic_year=self.ay)
        
        # Unconfirmed delete should fail and keep group + section
        res_unconfirmed = self.client.post(reverse('group_delete', args=[grp.pk]), follow=True)
        self.assertEqual(res_unconfirmed.status_code, 200)
        self.assertContains(res_unconfirmed, 'requires confirmation')
        self.assertTrue(Group.objects.filter(pk=grp.pk).exists())
        self.assertTrue(Section.objects.filter(pk=sec.pk).exists())

        # Confirmed delete (confirm=1) should delete section and group
        res_confirmed = self.client.post(reverse('group_delete', args=[grp.pk]), {'confirm': '1'}, follow=True)
        self.assertEqual(res_confirmed.status_code, 200)
        self.assertContains(res_confirmed, 'deleted successfully')
        self.assertFalse(Group.objects.filter(pk=grp.pk).exists())
        self.assertFalse(Section.objects.filter(pk=sec.pk).exists())

    def test_group_with_only_inactive_students_is_blocked(self):
        grp = Group.objects.create(name='InactiveGroup', code='INACT1')
        sec = Section.objects.create(group=grp, year='1', name='A', academic_year=self.ay)
        Student.objects.create(
            admission_number='INACT_01', name='Inactive Sam', section=sec, academic_year=self.ay, is_active=False
        )

        res = self.client.post(reverse('group_delete', args=[grp.pk]), {'confirm': '1'}, follow=True)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Cannot delete group')
        self.assertContains(res, '0 active, 1 inactive')
        self.assertTrue(Group.objects.filter(pk=grp.pk).exists())
        self.assertTrue(Section.objects.filter(pk=sec.pk).exists())

    def test_group_with_active_students_is_blocked(self):
        grp = Group.objects.create(name='ActiveGroup', code='ACT1')
        sec = Section.objects.create(group=grp, year='1', name='A', academic_year=self.ay)
        Student.objects.create(
            admission_number='ACT_01', name='Active Alice', section=sec, academic_year=self.ay, is_active=True
        )

        res = self.client.post(reverse('group_delete', args=[grp.pk]), {'confirm': '1'}, follow=True)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Cannot delete group')
        self.assertTrue(Group.objects.filter(pk=grp.pk).exists())
        self.assertTrue(Section.objects.filter(pk=sec.pk).exists())

    def test_section_with_students_is_blocked(self):
        grp = Group.objects.create(name='SecGroup', code='SECGRP')
        sec = Section.objects.create(group=grp, year='1', name='A', academic_year=self.ay)
        Student.objects.create(
            admission_number='SEC_01', name='Section Student', section=sec, academic_year=self.ay, is_active=True
        )

        res = self.client.post(reverse('section_delete', args=[sec.pk]), follow=True)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Cannot delete section')
        self.assertTrue(Section.objects.filter(pk=sec.pk).exists())

    def test_non_admin_user_gets_denied(self):
        self.client.force_login(self.staff)
        grp = Group.objects.create(name='NonAdminGroup', code='NADMIN')
        res = self.client.post(reverse('group_delete', args=[grp.pk]), {'confirm': '1'})
        self.assertNotEqual(res.status_code, 200)
        self.assertTrue(Group.objects.filter(pk=grp.pk).exists())

    def test_get_request_to_delete_url_rejected(self):
        grp = Group.objects.create(name='GetGroup', code='GETGRP')
        res = self.client.get(reverse('group_delete', args=[grp.pk]))
        self.assertEqual(res.status_code, 405)
        self.assertTrue(Group.objects.filter(pk=grp.pk).exists())

    def test_no_raw_protected_error_text_in_messages(self):
        grp = Group.objects.create(name='RawErrGroup', code='RAWERR')
        sec = Section.objects.create(group=grp, year='1', name='A', academic_year=self.ay)
        Student.objects.create(
            admission_number='RAW_01', name='Raw Student', section=sec, academic_year=self.ay, is_active=True
        )
        res = self.client.post(reverse('group_delete', args=[grp.pk]), {'confirm': '1'}, follow=True)
        self.assertEqual(res.status_code, 200)
        self.assertNotContains(res, 'ProtectedError')
        self.assertNotContains(res, 'Cannot delete group. Deleting the selected group would require')

    def test_admin_bulk_delete_respects_rules(self):
        site = AdminSite()
        admin_obj = GroupAdmin(Group, site)
        
        # 1. Group with students -> blocked
        grp_students = Group.objects.create(name='AdminGrp1', code='AGRP1')
        sec1 = Section.objects.create(group=grp_students, year='1', name='A', academic_year=self.ay)
        Student.objects.create(admission_number='AG1', name='Ag Student', section=sec1, academic_year=self.ay)

        # 2. Group with sections (0 students) -> blocked with clear warning message
        grp_sections = Group.objects.create(name='AdminGrp2', code='AGRP2')
        Section.objects.create(group=grp_sections, year='1', name='A', academic_year=self.ay)

        # 3. Group with 0 sections & 0 students -> deletes
        grp_empty = Group.objects.create(name='AdminGrp3', code='AGRP3')

        req = self.client.get('/').wsgi_request
        req.user = self.admin
        setattr(req, '_messages', FallbackStorage(req))

        admin_obj.delete_queryset(req, Group.objects.filter(pk__in=[grp_students.pk, grp_sections.pk, grp_empty.pk]))

        self.assertTrue(Group.objects.filter(pk=grp_students.pk).exists())
        self.assertTrue(Group.objects.filter(pk=grp_sections.pk).exists())
        self.assertFalse(Group.objects.filter(pk=grp_empty.pk).exists())

    def test_transaction_rollback_on_failure(self):
        grp = Group.objects.create(name='RollbackGroup', code='RBACK')
        sec = Section.objects.create(group=grp, year='1', name='A', academic_year=self.ay)

        with patch.object(Group, 'delete', side_effect=Exception("Database failure during group delete")):
            res = self.client.post(reverse('group_delete', args=[grp.pk]), {'confirm': '1'}, follow=True)
            self.assertEqual(res.status_code, 200)
            self.assertContains(res, 'An unexpected error occurred')

        # Because transaction.atomic() rolled back, section MUST still exist!
        self.assertTrue(Group.objects.filter(pk=grp.pk).exists())
        self.assertTrue(Section.objects.filter(pk=sec.pk).exists())


class EnquiryFormTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def test_enquiry_valid_submission_creates_record_and_redirects(self):
        from .models import Enquiry
        res = self.client.post(reverse('landing'), {
            'name': 'Ravi Kumar',
            'phone': '9876543210',
            'email': 'ravi@example.com',
            'stream': 'MPC',
            'message': 'Looking for 1st year admission details.',
        })
        self.assertEqual(res.status_code, 302)
        self.assertIn('enquiry=sent', res.url)
        self.assertEqual(Enquiry.objects.count(), 1)
        enq = Enquiry.objects.first()
        self.assertEqual(enq.name, 'Ravi Kumar')
        self.assertEqual(enq.phone, '9876543210')
        self.assertEqual(enq.stream, 'MPC')

        follow_res = self.client.get(res.url)
        self.assertEqual(follow_res.status_code, 200)
        self.assertContains(follow_res, 'Thank you! Your enquiry has been received.')

    def test_enquiry_invalid_data_returns_400_and_preserves_input(self):
        from .models import Enquiry
        res = self.client.post(reverse('landing'), {
            'name': '',
            'phone': '123',
            'email': 'not-an-email',
            'stream': 'MPC',
            'message': 'Hello',
        })
        self.assertEqual(res.status_code, 400)
        self.assertEqual(Enquiry.objects.count(), 0)
        self.assertContains(res, 'Please enter your full name.', status_code=400)

    def test_enquiry_honeypot_blocks_spam(self):
        from .models import Enquiry
        res = self.client.post(reverse('landing'), {
            'name': 'Spam Bot',
            'phone': '9876543210',
            'website': 'http://spam.example.com',
        })
        self.assertEqual(res.status_code, 302)
        self.assertEqual(Enquiry.objects.count(), 0)

    def test_enquiry_registered_in_admin(self):
        from django.contrib import admin as django_admin
        from .models import Enquiry
        self.assertIn(Enquiry, django_admin.site._registry)


class LoginSecurityAndRedirectTests(TestCase):
    def setUp(self):
        self.admin_user = User.objects.create_user(
            username='alice_admin', password='Password@123', role='admin'
        )
        self.faculty_user = User.objects.create_user(
            username='bob_faculty', password='Password@123', role='faculty'
        )

    def test_captcha_failure_does_not_trigger_user_login_failed(self):
        with patch('django.contrib.auth.signals.user_login_failed.send') as mock_signal:
            res = self.client.post(reverse('login'), {
                'username': 'alice_admin',
                'password': 'Password@123',
                'captcha_0': 'invalid-key',
                'captcha_1': 'WRONG',
            })
        self.assertEqual(res.status_code, 200)
        mock_signal.assert_not_called()

    def test_axes_lockout_callable_renders_login_with_429(self):
        from django.test import RequestFactory
        from django.contrib.messages.storage.fallback import FallbackStorage
        from django.contrib.sessions.middleware import SessionMiddleware
        from .views import axes_lockout_response

        rf = RequestFactory()
        req = rf.post(reverse('login'), {'username': 'alice_admin'})
        SessionMiddleware(lambda r: None).process_request(req)
        setattr(req, '_messages', FallbackStorage(req))

        res = axes_lockout_response(req, credentials={'username': 'alice_admin'})
        self.assertEqual(res.status_code, 429)
        self.assertIn(b'Too many failed attempts.', res.content)
        self.assertIn(b'value="alice_admin"', res.content)

    def test_username_refilled_and_password_cleared_on_failed_login(self):
        with patch('captcha.fields.CaptchaField.clean', return_value='OK'):
            res = self.client.post(reverse('login'), {
                'username': 'alice_admin',
                'password': 'WrongPassword999',
                'captcha_0': 'k',
                'captcha_1': 'OK',
                'next': '/students/',
            })
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'value="alice_admin"')
        self.assertNotContains(res, 'WrongPassword999')
        self.assertContains(res, 'name="next" value="/students/"')

    def test_valid_next_redirects_after_login(self):
        with patch('captcha.fields.CaptchaField.clean', return_value='OK'):
            res = self.client.post(reverse('login'), {
                'username': 'alice_admin',
                'password': 'Password@123',
                'captcha_0': 'k',
                'captcha_1': 'OK',
                'next': '/students/',
            })
        self.assertRedirects(res, '/students/', fetch_redirect_response=False)

    def test_unsafe_next_ignored_uses_role_redirect(self):
        with patch('captcha.fields.CaptchaField.clean', return_value='OK'):
            res = self.client.post(reverse('login'), {
                'username': 'bob_faculty',
                'password': 'Password@123',
                'captcha_0': 'k',
                'captcha_1': 'OK',
                'next': 'https://evil.example.com/phish',
            })
        self.assertRedirects(res, '/attendance/', fetch_redirect_response=False)


class FacultyPublicAccessTests(TestCase):
    def setUp(self):
        self.faculty_user = User.objects.create_user(
            username='fac_public', password='Password@123', role='faculty'
        )
        self.client.force_login(self.faculty_user)

    def test_faculty_can_access_landing_page(self):
        res = self.client.get('/')
        self.assertEqual(res.status_code, 200)

    def test_faculty_can_access_privacy_page(self):
        res = self.client.get('/privacy/')
        self.assertEqual(res.status_code, 200)

    def test_faculty_opening_login_redirects_to_attendance_without_error(self):
        res = self.client.get('/login/', follow=False)
        self.assertRedirects(res, '/attendance/', fetch_redirect_response=False)
        storage = list(res.wsgi_request._messages) if hasattr(res.wsgi_request, '_messages') else []
        self.assertEqual(storage, [])

    def test_faculty_blocked_from_dashboard(self):
        res = self.client.get('/dashboard/', follow=True)
        self.assertRedirects(res, '/attendance/')
        self.assertContains(res, 'You do not have access to this page.')


class StudentPhase1Tests(TestCase):
    def setUp(self):
        self.ay = AcademicYear.objects.create(
            name='2026-2027',
            is_active=True,
            start_date='2026-06-01',
            end_date='2027-04-30',
        )
        self.group, _ = Group.objects.get_or_create(code='MPC', defaults={'name': 'MPC'})
        self.section = Section.objects.create(
            group=self.group, year='1', name='A', academic_year=self.ay
        )
        self.student_user = User.objects.create_user(
            username='26NRI0001',
            password='TempPass123',
            role=User.ROLE_STUDENT,
            must_change_password=False,
        )
        self.student = Student.objects.create(
            admission_number='26NRI0001',
            name='Kiran Kumar',
            mobile='9876543210',
            email='kiran@example.com',
            section=self.section,
            academic_year=self.ay,
            user=self.student_user,
        )

    def test_student_gets_403_on_every_staff_url(self):
        self.client.force_login(self.student_user)
        staff_urls = [
            '/dashboard/',
            '/dashboard/recent-admissions/',
            '/dashboard/transactions/',
            '/groups/',
            '/groups/add/',
            '/sections/add/',
            '/users/',
            '/users/add/',
            '/login-logs/',
            '/students/',
            '/students/add/',
            '/students/export/',
            '/attendance/',
            '/marks/',
            '/fees/',
            '/faculty/',
            '/reports/',
            '/lab/',
            '/misc/',
            '/whatsapp/status/',
            '/whatsapp/analytics/',
            '/chatbot/',
            '/swecha/',
            '/admin/',
            '/media/students/photos/test.jpg',
        ]
        for url in staff_urls:
            with self.subTest(url=url):
                res = self.client.get(url)
                self.assertEqual(res.status_code, 403, f'Expected 403 for student on {url}, got {res.status_code}')

        # /exam/ is allowed
        res_exam = self.client.get('/exam/')
        self.assertEqual(res_exam.status_code, 200)

    def test_login_with_admission_number_and_forced_password_change(self):
        self.student_user.must_change_password = True
        self.student_user.save(update_fields=['must_change_password'])

        res = self.client.post('/exam/login/', {
            'admission_number': '26nri0001',
            'password': 'TempPass123',
        })
        self.assertRedirects(res, '/exam/change-password/', fetch_redirect_response=False)

        # Visiting /exam/ while must_change_password=True redirects to change-password
        res_home = self.client.get('/exam/')
        self.assertRedirects(res_home, '/exam/change-password/', fetch_redirect_response=False)

        # Changing password clears flag and allows /exam/
        res_cp = self.client.post('/exam/change-password/', {
            'old_password': 'TempPass123',
            'new_password1': 'NewStrongPass#99',
            'new_password2': 'NewStrongPass#99',
        })
        self.assertRedirects(res_cp, '/exam/', fetch_redirect_response=False)
        self.student_user.refresh_from_db()
        self.assertFalse(self.student_user.must_change_password)
        self.assertEqual(self.client.get('/exam/').status_code, 200)

    def test_single_active_session_per_student(self):
        from django.test import Client
        c1 = Client()
        c2 = Client()

        res1 = c1.post('/exam/login/', {
            'admission_number': '26NRI0001',
            'password': 'TempPass123',
        })
        self.assertRedirects(res1, '/exam/', fetch_redirect_response=False)
        self.assertEqual(c1.get('/exam/').status_code, 200)

        # Second login from another client invalidates first session
        res2 = c2.post('/exam/login/', {
            'admission_number': '26NRI0001',
            'password': 'TempPass123',
        })
        self.assertRedirects(res2, '/exam/', fetch_redirect_response=False)
        self.assertEqual(c2.get('/exam/').status_code, 200)

        res1_after = c1.get('/exam/')
        self.assertRedirects(res1_after, '/exam/login/?next=/exam/', fetch_redirect_response=False)

    def test_google_signin_allows_saved_student_email_and_blocks_unknown_email(self):
        from django.test import override_settings

        with override_settings(GOOGLE_OAUTH_CLIENT_ID='cid', GOOGLE_OAUTH_CLIENT_SECRET='csec'):
            # 1. Unknown email -> rejected, no self sign-up
            session = self.client.session
            session['google_oauth_state'] = 'state123'
            session.save()
            with patch('accounts.student_views.requests.post') as m_post, \
                 patch('accounts.student_views.requests.get') as m_get:
                m_post.return_value.json.return_value = {'access_token': 'tok'}
                m_post.return_value.raise_for_status = lambda: None
                m_get.return_value.json.return_value = {'email': 'stranger@example.com', 'email_verified': True}
                m_get.return_value.raise_for_status = lambda: None

                res = self.client.get('/exam/google-callback/?state=state123&code=abc')
                self.assertRedirects(res, '/exam/login/', fetch_redirect_response=False)
                self.assertFalse(User.objects.filter(email='stranger@example.com').exists())

            # 2. Saved student email -> allowed
            session = self.client.session
            session['google_oauth_state'] = 'state456'
            session.save()
            with patch('accounts.student_views.requests.post') as m_post, \
                 patch('accounts.student_views.requests.get') as m_get:
                m_post.return_value.json.return_value = {'access_token': 'tok'}
                m_post.return_value.raise_for_status = lambda: None
                m_get.return_value.json.return_value = {'email': 'KIRAN@example.com', 'email_verified': True}
                m_get.return_value.raise_for_status = lambda: None

                res = self.client.get('/exam/google-callback/?state=state456&code=abc')
                self.assertRedirects(res, '/exam/', fetch_redirect_response=False)

    def test_bulk_create_student_accounts_excel_download_once(self):
        import io
        import openpyxl
        from django.contrib.admin.sites import AdminSite
        from django.contrib.messages.storage.fallback import FallbackStorage
        from .admin import SectionAdmin

        s2 = Student.objects.create(
            admission_number='26NRI0002',
            name='Meena Reddy',
            mobile='9876543211',
            section=self.section,
            academic_year=self.ay,
        )
        admin_user = User.objects.create_superuser(
            username='super_adm', password='Password@123', email='adm@example.com'
        )
        req = self.client.get('/').wsgi_request
        req.user = admin_user
        setattr(req, '_messages', FallbackStorage(req))

        sec_admin = SectionAdmin(Section, AdminSite())
        res = sec_admin.bulk_create_student_accounts_action(req, Section.objects.filter(pk=self.section.pk))
        self.assertIsNotNone(res)
        self.assertEqual(
            res['Content-Type'],
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )

        s2.refresh_from_db()
        self.assertIsNotNone(s2.user)
        self.assertEqual(s2.user.role, User.ROLE_STUDENT)
        self.assertTrue(s2.user.must_change_password)

        wb = openpyxl.load_workbook(io.BytesIO(res.content))
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        self.assertEqual(len(rows), 2)  # header + s2 (s1 already had account)
        self.assertEqual(rows[1][0], '26NRI0002')
        temp_pw = rows[1][4]
        self.assertEqual(temp_pw, 'srinri@2026')
        self.assertTrue(s2.user.check_password(temp_pw))

        # Running again skips s2 because account already exists
        res2 = sec_admin.bulk_create_student_accounts_action(req, Section.objects.filter(pk=self.section.pk))
        self.assertIsNone(res2)







class DefaultStudentPasswordTests(TestCase):
    DEFAULT = 'srinri@2026'

    def setUp(self):
        self.ay = AcademicYear.objects.create(
            name='2026-2027-DP', is_active=True, start_date='2026-06-01', end_date='2027-04-30',
        )
        self.group, _ = Group.objects.get_or_create(code='MPC', defaults={'name': 'MPC'})
        self.section = Section.objects.create(
            group=self.group, year='1', name='DP-A', academic_year=self.ay,
        )
        self.new_student = self._student('26NRI0101')
        self.old_user = User.objects.create_user(
            username='26NRI0102', password='ChosenPass#1', role=User.ROLE_STUDENT,
        )
        self.old_student = self._student('26NRI0102', user=self.old_user)
        self.protected = [
            User.objects.create_user(username='adm_dp', password='KeepMe#123', role=User.ROLE_ADMIN),
            User.objects.create_user(username='fac_dp', password='KeepMe#123', role=User.ROLE_FACULTY),
            User.objects.create_user(username='acc_dp', password='KeepMe#123', role=User.ROLE_ACCOUNTS),
            User.objects.create_user(
                username='root_dp', password='KeepMe#123', role=User.ROLE_STUDENT, is_superuser=True,
            ),
            User.objects.create_user(
                username='stf_dp', password='KeepMe#123', role=User.ROLE_STUDENT, is_staff=True,
            ),
        ]

    def _student(self, admission_number, **extra):
        extra.setdefault('section', self.section)
        return Student.objects.create(
            admission_number=admission_number, name='Test Student',
            mobile='9876543210', academic_year=self.ay, **extra,
        )

    def _run(self, *args):
        from io import StringIO
        from django.core.management import call_command
        out = StringIO()
        call_command('reset_student_passwords', *args, stdout=out)
        return out.getvalue()

    def _snapshot(self):
        return list(User.objects.filter(pk__in=[u.pk for u in self.protected])
                    .order_by('pk').values_list('password', 'must_change_password', 'role'))

    def test_new_student_account_gets_default_password(self):
        self._run()
        self.new_student.refresh_from_db()
        user = self.new_student.user
        self.assertEqual(user.username, '26NRI0101')
        self.assertEqual(user.role, User.ROLE_STUDENT)
        self.assertTrue(user.must_change_password)
        self.assertTrue(user.check_password(self.DEFAULT))

    def test_existing_student_account_is_reset(self):
        self._run()
        self.old_user.refresh_from_db()
        self.assertTrue(self.old_user.check_password(self.DEFAULT))
        self.assertTrue(self.old_user.must_change_password)

    def test_admin_faculty_and_superuser_untouched(self):
        self._student('adm_dp')
        self._student('26NRI0103', user=self.protected[1])
        before = self._snapshot()
        output = self._run()
        self.assertEqual(self._snapshot(), before)
        self.assertIn('skipped 2.', output)

    def test_inactive_student_gets_no_account(self):
        inactive = self._student('26NRI0104', is_active=False)
        self._run()
        inactive.refresh_from_db()
        self.assertIsNone(inactive.user)

    def test_orphaned_student_account_is_linked_and_reset(self):
        orphan = User.objects.create_user(
            username='26NRI0101', password='Old#12345', role=User.ROLE_STUDENT,
        )
        self.assertIn('created 0, linked 1, reset 2', self._run())
        self.new_student.refresh_from_db()
        orphan.refresh_from_db()
        self.assertEqual(self.new_student.user, orphan)
        self.assertTrue(orphan.check_password(self.DEFAULT))

    def test_dry_run_changes_nothing(self):
        users_before = User.objects.count()
        output = self._run('--dry-run')
        self.assertIn('DRY RUN', output)
        self.assertEqual(User.objects.count(), users_before)
        self.old_user.refresh_from_db()
        self.assertTrue(self.old_user.check_password('ChosenPass#1'))

    def test_student_can_log_in_at_exam_login(self):
        self._run()
        for admission_number in ('26nri0101', '26NRI0102'):
            with self.subTest(admission_number=admission_number):
                client = Client()
                res = client.post('/exam/login/', {
                    'admission_number': admission_number, 'password': self.DEFAULT,
                })
                self.assertRedirects(res, '/exam/change-password/', fetch_redirect_response=False)
                self.assertIn('_auth_user_id', client.session)

    def test_section_action_only_resets_selected_section_and_requires_perm(self):
        from unittest.mock import patch
        from django.contrib.admin.sites import AdminSite
        from django.test import RequestFactory
        from .admin import SectionAdmin

        other = Section.objects.create(
            group=self.group, year='1', name='DP-B', academic_year=self.ay,
        )
        outside_user = User.objects.create_user(
            username='26NRI0105', password='ChosenPass#1', role=User.ROLE_STUDENT,
        )
        self._student('26NRI0105', user=outside_user, section=other)
        before = self._snapshot()

        model_admin = SectionAdmin(Section, AdminSite())
        with patch.object(model_admin, 'message_user'):
            model_admin.reset_student_passwords_action(
                None, Section.objects.filter(pk=self.section.pk),
            )

        outside_user.refresh_from_db()
        self.old_user.refresh_from_db()
        self.assertTrue(outside_user.check_password('ChosenPass#1'))
        self.assertTrue(self.old_user.check_password(self.DEFAULT))
        self.assertEqual(self._snapshot(), before)

        staff = User.objects.create_user(username='viewer_dp', password='x', is_staff=True)
        request = RequestFactory().get('/admin/')
        request.user = staff
        self.assertFalse(model_admin.has_reset_student_passwords_permission(request))
