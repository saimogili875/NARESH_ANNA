import io
import openpyxl
from django.contrib.admin.sites import AdminSite
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from accounts.models import AcademicYear, Group, Section, User
from marks.models import Subject
from students.models import Student

from .admin import BatchAdmin
from .models import Batch, Chapter, Question


class Phase2BatchAndQuestionBankTests(TestCase):
    def setUp(self):
        self.ay = AcademicYear.objects.create(
            name='2026-2027',
            is_active=True,
            start_date='2026-06-01',
            end_date='2027-04-30',
        )
        self.group, _ = Group.objects.get_or_create(code='MPC', defaults={'name': 'MPC'})
        self.sec_a = Section.objects.create(group=self.group, year='1', name='A', academic_year=self.ay)
        self.sec_b = Section.objects.create(group=self.group, year='1', name='B', academic_year=self.ay)

        self.s1 = Student.objects.create(
            admission_number='26NRI101', name='Arjun', mobile='9000000001', section=self.sec_a, academic_year=self.ay
        )
        self.s2 = Student.objects.create(
            admission_number='26NRI102', name='Bhavna', mobile='9000000002', section=self.sec_b, academic_year=self.ay
        )

        self.admin_user = User.objects.create_user(
            username='admin_p2', password='Password@123', role=User.ROLE_ADMIN
        )
        self.student_user = User.objects.create_user(
            username='stu_p2', password='Password@123', role=User.ROLE_STUDENT
        )
        self.subject, _ = Subject.objects.get_or_create(name='Physics')
        self.chapter = Chapter.objects.create(subject=self.subject, name='Electrostatics', class_year='2')

    def test_student_gets_403_on_exams_admin_urls(self):
        self.client.force_login(self.student_user)
        urls = [
            reverse('exams_admin_batches'),
            reverse('exams_admin_batch_create'),
            reverse('exams_admin_chapters'),
            reverse('exams_admin_questions'),
            reverse('exams_admin_question_add'),
            reverse('exams_admin_question_upload'),
            reverse('exams_admin_question_template'),
            reverse('exams_admin_api_sections'),
            reverse('exams_admin_api_students'),
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_batch_builder_creates_and_adds_more_students_later(self):
        self.client.force_login(self.admin_user)
        res = self.client.post(reverse('exams_admin_batch_create'), {
            'name': 'JEE Target 2026',
            'academic_year': self.ay.pk,
            'student_ids': [self.s1.pk],
        })
        batch = Batch.objects.get(name='JEE Target 2026')
        self.assertRedirects(res, reverse('exams_admin_batch_edit', args=[batch.pk]), fetch_redirect_response=False)
        self.assertEqual(list(batch.students.values_list('pk', flat=True)), [self.s1.pk])

        # Add s2 later from Section B without losing s1
        self.client.post(reverse('exams_admin_batch_edit', args=[batch.pk]), {
            'name': 'JEE Target 2026',
            'academic_year': self.ay.pk,
            'student_ids': [self.s2.pk],
        })
        self.assertEqual(set(batch.students.values_list('pk', flat=True)), {self.s1.pk, self.s2.pk})

    def test_batch_admin_bulk_create_accounts_excel(self):
        batch = Batch.objects.create(name='Batch Excel', academic_year=self.ay)
        batch.students.add(self.s1, self.s2)

        req = self.client.get('/').wsgi_request
        req.user = self.admin_user
        setattr(req, '_messages', FallbackStorage(req))

        ba = BatchAdmin(Batch, AdminSite())
        res = ba.bulk_create_student_accounts_action(req, Batch.objects.filter(pk=batch.pk))
        self.assertIsNotNone(res)
        wb = openpyxl.load_workbook(io.BytesIO(res.content))
        rows = list(wb.active.iter_rows(values_only=True))
        self.assertEqual(len(rows), 3)  # header + 2 students
        self.s1.refresh_from_db()
        self.s2.refresh_from_db()
        self.assertIsNotNone(self.s1.user)
        self.assertIsNotNone(self.s2.user)

    def test_question_validation_and_form_creation(self):
        bad_single = Question(
            chapter=self.chapter,
            question_type=Question.TYPE_SINGLE,
            text='Test?',
            options={'A': '1', 'B': '2', 'C': '', 'D': '4'},
            correct_answer='A',
        )
        with self.assertRaises(ValidationError):
            bad_single.full_clean()

        bad_num = Question(
            chapter=self.chapter,
            question_type=Question.TYPE_NUMERICAL,
            text='Find x.',
            correct_answer='abc',
        )
        with self.assertRaises(ValidationError):
            bad_num.full_clean()

        self.client.force_login(self.admin_user)
        res = self.client.post(reverse('exams_admin_question_add'), {
            'chapter': self.chapter.pk,
            'topic': 'Gauss Law',
            'difficulty': 'medium',
            'question_type': 'single',
            'text': 'Flux through closed surface is $\\frac{q}{\\varepsilon_0}$.',
            'option_a': '$q/\\varepsilon_0$',
            'option_b': '$0$',
            'option_c': '$2q/\\varepsilon_0$',
            'option_d': '$q/2\\varepsilon_0$',
            'correct_answer': 'A',
            'solution': 'By Gauss law.',
            'ideal_seconds': 90,
            'status': 'ready',
        })
        self.assertRedirects(res, reverse('exams_admin_questions'), fetch_redirect_response=False)
        self.assertEqual(Question.objects.count(), 1)
        q = Question.objects.first()
        self.assertEqual(q.options['A'], '$q/\\varepsilon_0$')

    def test_excel_bulk_upload_validation_preview_and_confirm(self):
        self.client.force_login(self.admin_user)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append([
            'subject', 'class_year', 'chapter', 'topic', 'difficulty',
            'question_type', 'text', 'option_a', 'option_b', 'option_c', 'option_d',
            'correct_answer', 'solution', 'ideal_seconds', 'status',
        ])
        # Valid single choice
        ws.append([
            'Physics', '1', 'Kinematics', 'Motion', 'easy',
            'single', 'Speed of light?', '3e8', '3e6', '3e5', '3e4',
            'A', 'Standard constant', '60', 'ready',
        ])
        # Valid numerical
        ws.append([
            'Physics', '1', 'Kinematics', 'Acceleration', 'medium',
            'numerical', 'If $v=10$ and $t=2$, find $a$.', '', '', '', '',
            '5', '$a=v/t=5$', '90', 'ready',
        ])
        # Invalid row (bad answer for numerical)
        ws.append([
            'Physics', '1', 'Kinematics', 'Bad Row', 'hard',
            'numerical', 'Invalid num?', '', '', '', '',
            'not-a-number', '', '60', 'ready',
        ])

        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        upload = SimpleUploadedFile(
            'questions.xlsx',
            buf.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )

        res_preview = self.client.post(reverse('exams_admin_question_upload'), {'file': upload})
        self.assertEqual(res_preview.status_code, 200)
        self.assertEqual(res_preview.context['valid_count'], 2)
        self.assertEqual(res_preview.context['error_count'], 1)
        self.assertEqual(Question.objects.count(), 0)

        res_confirm = self.client.post(reverse('exams_admin_question_upload'), {'confirm': '1'})
        self.assertRedirects(res_confirm, reverse('exams_admin_questions'), fetch_redirect_response=False)
        self.assertEqual(Question.objects.count(), 2)
        self.assertTrue(Chapter.objects.filter(subject=self.subject, name='Kinematics', class_year='1').exists())


class Phase3DPPTests(TestCase):
    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        from .models import DPP

        self.now = timezone.now()
        self.ay = AcademicYear.objects.create(
            name='2026-2027',
            is_active=True,
            start_date='2026-06-01',
            end_date='2027-04-30',
        )
        self.group, _ = Group.objects.get_or_create(code='MPC', defaults={'name': 'MPC'})
        self.sec = Section.objects.create(group=self.group, year='1', name='A', academic_year=self.ay)

        self.stu_user = User.objects.create_user(
            username='26NRI201', password='Password@123', role=User.ROLE_STUDENT
        )
        self.student = Student.objects.create(
            admission_number='26NRI201', name='Divya', mobile='9000000201',
            section=self.sec, academic_year=self.ay, user=self.stu_user
        )
        self.other_user = User.objects.create_user(
            username='26NRI202', password='Password@123', role=User.ROLE_STUDENT
        )
        self.other_student = Student.objects.create(
            admission_number='26NRI202', name='Other', mobile='9000000202',
            section=self.sec, academic_year=self.ay, user=self.other_user
        )
        self.admin_user = User.objects.create_user(
            username='admin_p3', password='Password@123', role=User.ROLE_ADMIN
        )

        self.batch = Batch.objects.create(name='DPP Batch', academic_year=self.ay)
        self.batch.students.add(self.student)

        self.subject, _ = Subject.objects.get_or_create(name='Physics')
        self.chapter = Chapter.objects.create(subject=self.subject, name='Optics', class_year='2')
        self.q = Question.objects.create(
            chapter=self.chapter,
            question_type=Question.TYPE_SINGLE,
            text='Focal length of plane mirror is?',
            options={'A': 'Zero', 'B': 'Infinity', 'C': '1 m', 'D': '-1 m'},
            correct_answer='B',
            solution='SECRET_SOLUTION_TEXT_123',
            status=Question.STATUS_READY,
        )
        self.dpp1 = DPP.objects.create(
            title='Optics DPP 1',
            chapter=self.chapter,
            visible_from=self.now - timedelta(hours=1),
            visible_until=self.now + timedelta(hours=5),
            is_published=False,
            show_solutions=False,
        )
        self.dpp1.questions.add(self.q)
        self.dpp1.batches.add(self.batch)

        self.dpp2 = DPP.objects.create(
            title='Optics DPP 2',
            chapter=self.chapter,
            is_published=False,
            show_solutions=False,
        )
        self.dpp2.batches.add(self.batch)

    def test_student_gets_403_on_dpp_admin_urls(self):
        self.client.force_login(self.stu_user)
        self.assertEqual(self.client.get(reverse('exams_admin_dpps')).status_code, 403)
        self.assertEqual(self.client.post(reverse('exams_admin_dpp_bulk_action')).status_code, 403)

    def test_dpp_bulk_publish_hide_and_release_solutions_and_browser_security(self):
        # Student cannot see unpublished DPP
        self.client.force_login(self.stu_user)
        self.assertEqual(self.client.get(reverse('exam_dpp_detail', args=[self.dpp1.pk])).status_code, 404)

        # Admin multi-selects dpp1 & dpp2 and publishes in one action
        self.client.force_login(self.admin_user)
        res = self.client.post(reverse('exams_admin_dpp_bulk_action'), {
            'dpp_ids': [self.dpp1.pk, self.dpp2.pk],
            'action': 'publish',
        })
        self.assertRedirects(res, reverse('exams_admin_dpps'), fetch_redirect_response=False)
        self.dpp1.refresh_from_db()
        self.dpp2.refresh_from_db()
        self.assertTrue(self.dpp1.is_published)
        self.assertTrue(self.dpp2.is_published)

        # Other student not in batch gets 404
        self.client.force_login(self.other_user)
        self.assertEqual(self.client.get(reverse('exam_dpp_detail', args=[self.dpp1.pk])).status_code, 404)

        # Assigned student sees DPP, but solution/answer are NOT sent while show_solutions=False
        self.client.force_login(self.stu_user)
        res_view = self.client.get(reverse('exam_dpp_detail', args=[self.dpp1.pk]))
        self.assertEqual(res_view.status_code, 200)
        self.assertNotContains(res_view, 'SECRET_SOLUTION_TEXT_123')
        self.assertNotContains(res_view, 'Correct Answer:')

        # Admin releases solutions in one action
        self.client.force_login(self.admin_user)
        self.client.post(reverse('exams_admin_dpp_bulk_action'), {
            'dpp_ids': [self.dpp1.pk],
            'action': 'release_solutions',
        })

        # Now student sees answer & solution
        self.client.force_login(self.stu_user)
        res_sol = self.client.get(reverse('exam_dpp_detail', args=[self.dpp1.pk]))
        self.assertContains(res_sol, 'SECRET_SOLUTION_TEXT_123')
        self.assertContains(res_sol, 'Correct Answer:')

        # Admin hides DPP in one action -> student gets 404 again
        self.client.force_login(self.admin_user)
        self.client.post(reverse('exams_admin_dpp_bulk_action'), {
            'dpp_ids': [self.dpp1.pk],
            'action': 'hide',
        })
        self.client.force_login(self.stu_user)
        self.assertEqual(self.client.get(reverse('exam_dpp_detail', args=[self.dpp1.pk])).status_code, 404)


class Phase4ExamBuilderTests(TestCase):
    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        from .models import ExamTemplate, ExamTemplateSection

        self.now = timezone.now()
        self.admin_user = User.objects.create_user(
            username='admin_p4', password='Password@123', role=User.ROLE_ADMIN
        )
        self.stu_user = User.objects.create_user(
            username='stu_p4', password='Password@123', role=User.ROLE_STUDENT
        )
        self.physics, _ = Subject.objects.get_or_create(name='Physics')
        self.chapter = Chapter.objects.create(subject=self.physics, name='Waves', class_year='1')
        self.q1 = Question.objects.create(
            chapter=self.chapter,
            question_type=Question.TYPE_SINGLE,
            text='Wave question 1?',
            options={'A': '1', 'B': '2', 'C': '3', 'D': '4'},
            correct_answer='A',
            solution='HIDDEN_SOL_P4',
            status=Question.STATUS_READY,
        )
        self.q2 = Question.objects.create(
            chapter=self.chapter,
            question_type=Question.TYPE_NUMERICAL,
            text='Wave numerical 1?',
            correct_answer='42',
            solution='HIDDEN_NUM_SOL_P4',
            status=Question.STATUS_READY,
        )
        self.template = ExamTemplate.objects.create(name='Mini Test', duration_minutes=30)
        ExamTemplateSection.objects.create(
            template=self.template,
            subject=self.physics,
            question_type=Question.TYPE_SINGLE,
            question_count=1,
            marks_correct=4,
            marks_wrong=1,
            order=1,
        )
        ExamTemplateSection.objects.create(
            template=self.template,
            subject=self.physics,
            question_type=Question.TYPE_NUMERICAL,
            question_count=1,
            marks_correct=4,
            marks_wrong=0,
            order=2,
        )

    def test_student_gets_403_on_exam_builder_urls(self):
        self.client.force_login(self.stu_user)
        for url in (
            reverse('exams_admin_templates'),
            reverse('exams_admin_template_add'),
            reverse('exams_admin_online_exams'),
            reverse('exams_admin_online_exam_add'),
        ):
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_jee_main_preset_seed(self):
        from .presets import ensure_jee_main_preset
        tpl, created = ensure_jee_main_preset()
        self.assertTrue(created)
        self.assertEqual(tpl.duration_minutes, 180)
        self.assertEqual(tpl.sections.count(), 6)
        self.assertEqual(tpl.total_questions(), 75)
        self.assertEqual(tpl.total_marks(), 300)

    def test_publish_blocked_until_question_counts_match_and_preview_hides_answers(self):
        from .models import OnlineExam, OnlineExamQuestion
        exam = OnlineExam.objects.create(
            title='Mini Physics Test',
            template=self.template,
            window_start=self.now,
            window_end=self.now + __import__('datetime').timedelta(hours=2),
            duration_minutes=30,
        )
        # Only 1 of 2 required questions assigned -> publish blocked
        OnlineExamQuestion.objects.create(online_exam=exam, question=self.q1, order=1)

        self.client.force_login(self.admin_user)
        self.client.post(reverse('exams_admin_online_exam_publish', args=[exam.pk]), {'action': 'publish'})
        exam.refresh_from_db()
        self.assertFalse(exam.is_published)

        exam.is_published = True
        with self.assertRaises(ValidationError):
            exam.full_clean()
        exam.is_published = False

        # Assign missing numerical question -> publish succeeds
        OnlineExamQuestion.objects.create(online_exam=exam, question=self.q2, order=2)
        self.client.post(reverse('exams_admin_online_exam_publish', args=[exam.pk]), {'action': 'publish'})
        exam.refresh_from_db()
        self.assertTrue(exam.is_published)

        # Preview as student renders questions without leaking solutions
        res_prev = self.client.get(reverse('exams_admin_online_exam_preview', args=[exam.pk]))
        self.assertEqual(res_prev.status_code, 200)
        self.assertContains(res_prev, 'Wave question 1?')
        self.assertNotContains(res_prev, 'HIDDEN_SOL_P4')
        self.assertNotContains(res_prev, 'HIDDEN_NUM_SOL_P4')


class Phase5CBTScreenTests(TestCase):
    def setUp(self):
        import json
        from datetime import timedelta
        from django.utils import timezone
        from .models import ExamTemplate, ExamTemplateSection, OnlineExam, OnlineExamQuestion

        self.now = timezone.now()
        self.ay = AcademicYear.objects.create(
            name='2026-2027',
            is_active=True,
            start_date='2026-06-01',
            end_date='2027-04-30',
        )
        self.group, _ = Group.objects.get_or_create(code='MPC', defaults={'name': 'MPC'})
        self.sec = Section.objects.create(group=self.group, year='1', name='A', academic_year=self.ay)
        self.stu_user = User.objects.create_user(
            username='26NRI501', password='Password@123', role=User.ROLE_STUDENT
        )
        self.student = Student.objects.create(
            admission_number='26NRI501', name='Sita', mobile='9000000501',
            section=self.sec, academic_year=self.ay, user=self.stu_user
        )
        self.batch = Batch.objects.create(name='CBT Batch', academic_year=self.ay)
        self.batch.students.add(self.student)

        self.physics, _ = Subject.objects.get_or_create(name='Physics')
        self.chapter = Chapter.objects.create(subject=self.physics, name='Mechanics', class_year='1')
        self.q1 = Question.objects.create(
            chapter=self.chapter,
            question_type=Question.TYPE_SINGLE,
            text='Force formula?',
            options={'A': 'ma', 'B': 'mv', 'C': 'm/a', 'D': 'a/m'},
            correct_answer='A',
            solution='SECRET_CBT_SOL_1',
            status=Question.STATUS_READY,
        )
        self.q2 = Question.objects.create(
            chapter=self.chapter,
            question_type=Question.TYPE_NUMERICAL,
            text='2 + 3 = ?',
            correct_answer='5',
            solution='SECRET_CBT_SOL_2',
            status=Question.STATUS_READY,
        )

        self.template = ExamTemplate.objects.create(name='CBT Template', duration_minutes=60)
        ExamTemplateSection.objects.create(
            template=self.template, subject=self.physics,
            question_type=Question.TYPE_SINGLE, question_count=1, marks_correct=4, marks_wrong=1, order=1
        )
        ExamTemplateSection.objects.create(
            template=self.template, subject=self.physics,
            question_type=Question.TYPE_NUMERICAL, question_count=1, marks_correct=4, marks_wrong=0, order=2
        )

        self.exam = OnlineExam.objects.create(
            title='CBT Physics Test',
            template=self.template,
            window_start=self.now - timedelta(minutes=5),
            window_end=self.now + timedelta(minutes=120),
            duration_minutes=60,
            late_entry_minutes=30,
            is_published=True,
        )
        self.exam.batches.add(self.batch)
        OnlineExamQuestion.objects.create(online_exam=self.exam, question=self.q1, order=1)
        OnlineExamQuestion.objects.create(online_exam=self.exam, question=self.q2, order=2)

    def test_instructions_start_autosave_tab_switch_resume_and_no_answer_leak(self):
        import json
        from .models import AttemptAnswer, ExamAttempt, QuestionVisitEvent

        self.client.force_login(self.stu_user)
        # GET instructions
        res_inst = self.client.get(reverse('exam_instructions', args=[self.exam.pk]))
        self.assertEqual(res_inst.status_code, 200)
        self.assertContains(res_inst, 'Paper Pattern')

        # POST without declaration -> stays on instructions
        res_no_decl = self.client.post(reverse('exam_instructions', args=[self.exam.pk]), {})
        self.assertEqual(res_no_decl.status_code, 200)
        self.assertEqual(ExamAttempt.objects.count(), 0)

        # POST with declaration -> creates attempt and redirects to CBT screen
        res_start = self.client.post(reverse('exam_instructions', args=[self.exam.pk]), {'declaration': '1'})
        self.assertRedirects(res_start, reverse('exam_take', args=[self.exam.pk]), fetch_redirect_response=False)
        attempt = ExamAttempt.objects.get(online_exam=self.exam, student=self.student)
        self.assertEqual(attempt.status, ExamAttempt.STATUS_IN_PROGRESS)

        # CBT screen must NOT contain solutions or answers
        res_cbt = self.client.get(reverse('exam_take', args=[self.exam.pk]))
        self.assertEqual(res_cbt.status_code, 200)
        self.assertNotContains(res_cbt, 'SECRET_CBT_SOL_1')
        self.assertNotContains(res_cbt, 'SECRET_CBT_SOL_2')

        # Autosave answer + visit event
        res_save = self.client.post(
            reverse('exam_autosave', args=[self.exam.pk]),
            data=json.dumps({
                'items': [{
                    'question_id': self.q1.pk,
                    'selected_answer': 'A',
                    'state': 'answered',
                    'delta_seconds': 25,
                    'action': 'save_next',
                }]
            }),
            content_type='application/json',
        )
        self.assertEqual(res_save.status_code, 200)
        ans1 = AttemptAnswer.objects.get(attempt=attempt, question=self.q1)
        self.assertEqual(ans1.selected_answer, 'A')
        self.assertEqual(ans1.state, 'answered')
        self.assertEqual(ans1.time_spent_seconds, 25)
        self.assertEqual(QuestionVisitEvent.objects.filter(attempt=attempt, question=self.q1).count(), 1)

        # Tab switch logging
        res_tab = self.client.post(
            reverse('exam_tab_switch', args=[self.exam.pk]),
            data=json.dumps({'reason': 'visibilitychange'}),
            content_type='application/json',
        )
        self.assertEqual(res_tab.status_code, 200)
        attempt.refresh_from_db()
        self.assertEqual(attempt.tab_switch_count, 1)

        # Resume after refresh -> saved answer is in payload
        res_resume = self.client.get(reverse('exam_take', args=[self.exam.pk]))
        self.assertContains(res_resume, '"selected_answer": "A"')

    def test_late_entry_blocked_and_server_auto_submit(self):
        from datetime import timedelta
        from .models import ExamAttempt

        self.client.force_login(self.stu_user)
        # Move window_start back past late_entry_minutes
        self.exam.window_start = self.now - timedelta(minutes=45)
        self.exam.late_entry_minutes = 15
        self.exam.save(update_fields=['window_start', 'late_entry_minutes'])

        res_late = self.client.post(reverse('exam_instructions', args=[self.exam.pk]), {'declaration': '1'})
        self.assertEqual(res_late.status_code, 200)
        self.assertEqual(ExamAttempt.objects.count(), 0)

        # Create an expired in_progress attempt -> server auto-submits on next access
        attempt = ExamAttempt.objects.create(
            online_exam=self.exam,
            student=self.student,
            status=ExamAttempt.STATUS_IN_PROGRESS,
            started_at=self.now - timedelta(minutes=70),
            server_end_time=self.now - timedelta(minutes=10),
        )
        res_take = self.client.get(reverse('exam_take', args=[self.exam.pk]))
        self.assertRedirects(res_take, reverse('exam_home'), fetch_redirect_response=False)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, ExamAttempt.STATUS_SUBMITTED)
        self.assertTrue(attempt.auto_submitted)


class Phase6WaitingRoomTests(TestCase):
    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        from .models import ExamTemplate, ExamTemplateSection, OnlineExam, OnlineExamQuestion

        self.now = timezone.now()
        self.ay = AcademicYear.objects.create(
            name='2026-2027',
            is_active=True,
            start_date='2026-06-01',
            end_date='2027-04-30',
        )
        self.group, _ = Group.objects.get_or_create(code='MPC', defaults={'name': 'MPC'})
        self.sec = Section.objects.create(group=self.group, year='1', name='A', academic_year=self.ay)
        self.batch = Batch.objects.create(name='Queue Batch', academic_year=self.ay)

        self.students = []
        for idx in range(1, 4):
            u = User.objects.create_user(
                username=f'26NRI60{idx}', password='Password@123', role=User.ROLE_STUDENT
            )
            st = Student.objects.create(
                admission_number=f'26NRI60{idx}', name=f'Stu {idx}', mobile=f'900000060{idx}',
                section=self.sec, academic_year=self.ay, user=u
            )
            self.batch.students.add(st)
            self.students.append((u, st))

        self.physics, _ = Subject.objects.get_or_create(name='Physics')
        self.chapter = Chapter.objects.create(subject=self.physics, name='Thermodynamics', class_year='1')
        self.q1 = Question.objects.create(
            chapter=self.chapter,
            question_type=Question.TYPE_SINGLE,
            text='First law of thermodynamics?',
            options={'A': 'dQ=dU+dW', 'B': 'dQ=0', 'C': 'PV=nRT', 'D': 'None'},
            correct_answer='A',
            status=Question.STATUS_READY,
        )
        self.template = ExamTemplate.objects.create(name='Queue Template', duration_minutes=60)
        ExamTemplateSection.objects.create(
            template=self.template, subject=self.physics,
            question_type=Question.TYPE_SINGLE, question_count=1, marks_correct=4, marks_wrong=1, order=1
        )
        self.exam = OnlineExam.objects.create(
            title='Queued Physics Exam',
            template=self.template,
            window_start=self.now - timedelta(minutes=2),
            window_end=self.now + timedelta(minutes=90),
            duration_minutes=60,
            late_entry_minutes=30,
            is_published=True,
        )
        self.exam.batches.add(self.batch)
        OnlineExamQuestion.objects.create(online_exam=self.exam, question=self.q1, order=1)

    def test_waiting_room_rate_limit_position_and_timer_starts_only_when_admitted(self):
        from datetime import timedelta
        from django.test import override_settings
        from django.utils import timezone
        from .models import ExamAttempt, ExamQueueEntry

        with override_settings(MAX_STARTS_PER_MINUTE=2):
            # First 2 students admitted immediately
            for i in range(2):
                u, _ = self.students[i]
                self.client.force_login(u)
                res = self.client.post(reverse('exam_instructions', args=[self.exam.pk]), {'declaration': '1'})
                self.assertRedirects(res, reverse('exam_take', args=[self.exam.pk]), fetch_redirect_response=False)

            # 3rd student goes to waiting room; timer has NOT started yet
            u3, s3 = self.students[2]
            self.client.force_login(u3)
            res3 = self.client.post(reverse('exam_instructions', args=[self.exam.pk]), {'declaration': '1'})
            self.assertRedirects(res3, reverse('exam_waiting_room', args=[self.exam.pk]), fetch_redirect_response=False)
            self.assertFalse(ExamAttempt.objects.filter(online_exam=self.exam, student=s3).exists())

            res_wr = self.client.get(reverse('exam_waiting_room', args=[self.exam.pk]))
            self.assertEqual(res_wr.status_code, 200)
            self.assertContains(res_wr, '#1')

            res_poll = self.client.get(reverse('exam_waiting_status', args=[self.exam.pk]))
            self.assertEqual(res_poll.json(), {'admitted': False, 'position': 1})

            # Age earlier admissions past 1 minute -> 3rd student admitted and timer starts now
            ExamQueueEntry.objects.filter(
                online_exam=self.exam, status=ExamQueueEntry.STATUS_ADMITTED
            ).update(admitted_at=timezone.now() - timedelta(seconds=65))

            res_poll2 = self.client.get(reverse('exam_waiting_status', args=[self.exam.pk]))
            data2 = res_poll2.json()
            self.assertTrue(data2['admitted'])
            attempt3 = ExamAttempt.objects.get(online_exam=self.exam, student=s3)
            self.assertLessEqual(attempt3.server_end_time, self.exam.window_end)

    def test_paper_load_minimal_queries(self):
        u1, _ = self.students[0]
        self.client.force_login(u1)
        self.client.post(reverse('exam_instructions', args=[self.exam.pk]), {'declaration': '1'})
        with self.assertNumQueries(10):
            res = self.client.get(reverse('exam_take', args=[self.exam.pk]))
        self.assertEqual(res.status_code, 200)


class Phase7ResultsAndAnalysisTests(TestCase):
    def setUp(self):
        from datetime import date, timedelta
        from decimal import Decimal
        from django.utils import timezone
        from marks.models import Exam as MarksExam, ExamCategory, ExamType
        from .models import ExamTemplate, ExamTemplateSection, OnlineExam, OnlineExamQuestion

        self.now = timezone.now()
        self.ay = AcademicYear.objects.create(
            name='2026-2027',
            is_active=True,
            start_date='2026-06-01',
            end_date='2027-04-30',
        )
        self.group, _ = Group.objects.get_or_create(code='MPC', defaults={'name': 'MPC'})
        self.sec = Section.objects.create(group=self.group, year='1', name='A', academic_year=self.ay)

        self.admin_user = User.objects.create_user(
            username='admin_p7', password='Password@123', role=User.ROLE_ADMIN
        )
        self.stu_user = User.objects.create_user(
            username='26NRI701', password='Password@123', role=User.ROLE_STUDENT
        )
        self.student = Student.objects.create(
            admission_number='26NRI701', name='Lakshmi', mobile='9000000701',
            section=self.sec, academic_year=self.ay, user=self.stu_user
        )
        self.other_user = User.objects.create_user(
            username='26NRI702', password='Password@123', role=User.ROLE_STUDENT
        )
        self.other_student = Student.objects.create(
            admission_number='26NRI702', name='OtherStudent', mobile='9000000702',
            section=self.sec, academic_year=self.ay, user=self.other_user
        )

        self.batch = Batch.objects.create(name='Result Batch', academic_year=self.ay)
        self.batch.students.add(self.student, self.other_student)

        self.physics, _ = Subject.objects.get_or_create(name='Physics')
        self.maths, _ = Subject.objects.get_or_create(name='Maths')
        self.ch_phy = Chapter.objects.create(subject=self.physics, name='Current Electricity', class_year='2')
        self.ch_mat = Chapter.objects.create(subject=self.maths, name='Calculus', class_year='2')

        self.q_phy = Question.objects.create(
            chapter=self.ch_phy, difficulty=Question.DIFF_EASY, question_type=Question.TYPE_SINGLE,
            text='Ohm law?', options={'A': 'V=IR', 'B': 'V=I/R', 'C': 'I=VR', 'D': 'None'},
            correct_answer='A', solution='SOL_PHY_7', ideal_seconds=60, status=Question.STATUS_READY,
        )
        self.q_mat = Question.objects.create(
            chapter=self.ch_mat, difficulty=Question.DIFF_HARD, question_type=Question.TYPE_NUMERICAL,
            text='d/dx(x^2) at x=3?', correct_answer='6', solution='SOL_MAT_7',
            ideal_seconds=60, status=Question.STATUS_READY,
        )

        etype, _ = ExamType.objects.get_or_create(name='Weekend Test')
        ecat, _ = ExamCategory.objects.get_or_create(name='JEE Main')
        self.marks_exam = MarksExam.objects.create(
            exam_type=etype, custom_name='Grand Test P7', academic_year=self.ay,
            group=self.group, category=ecat, date=date.today(), max_marks=100,
        )

        self.template = ExamTemplate.objects.create(name='P7 Template', duration_minutes=60)
        ExamTemplateSection.objects.create(
            template=self.template, subject=self.physics,
            question_type=Question.TYPE_SINGLE, question_count=1, marks_correct=4, marks_wrong=1, order=1
        )
        ExamTemplateSection.objects.create(
            template=self.template, subject=self.maths,
            question_type=Question.TYPE_NUMERICAL, question_count=1, marks_correct=4, marks_wrong=1, order=2
        )

        self.exam = OnlineExam.objects.create(
            title='Grand Test P7',
            template=self.template,
            window_start=self.now - timedelta(minutes=5),
            window_end=self.now + timedelta(minutes=90),
            duration_minutes=60,
            late_entry_minutes=30,
            shuffle_questions=False,
            shuffle_options=False,
            is_published=True,
            result_released=False,
            linked_marks_exam=self.marks_exam,
        )
        self.exam.batches.add(self.batch)
        OnlineExamQuestion.objects.create(online_exam=self.exam, question=self.q_phy, order=1)
        OnlineExamQuestion.objects.create(online_exam=self.exam, question=self.q_mat, order=2)

    def test_scoring_marks_sync_analysis_and_admin_export(self):
        import json
        from decimal import Decimal
        from marks.models import Mark
        from .models import ExamAttempt

        self.client.force_login(self.stu_user)
        self.client.post(reverse('exam_instructions', args=[self.exam.pk]), {'declaration': '1'})

        # Physics correct (+4, 30s -> Perfect), Maths wrong (-1, 90s -> Wasted)
        self.client.post(
            reverse('exam_autosave', args=[self.exam.pk]),
            data=json.dumps({
                'items': [
                    {'question_id': self.q_phy.pk, 'selected_answer': 'A', 'state': 'answered', 'delta_seconds': 30, 'action': 'save_next'},
                    {'question_id': self.q_mat.pk, 'selected_answer': '99', 'state': 'answered', 'delta_seconds': 90, 'action': 'save_next'},
                ]
            }),
            content_type='application/json',
        )
        self.client.post(reverse('exam_submit', args=[self.exam.pk]), {'auto': '0'})

        attempt = ExamAttempt.objects.get(online_exam=self.exam, student=self.student)
        self.assertEqual(attempt.total_score, Decimal('3.00'))
        self.assertEqual(attempt.subject_scores, {'Physics': 4.0, 'Maths': -1.0})

        # Verify marks.Mark sync
        m_phy = Mark.objects.get(student=self.student, exam=self.marks_exam, subject=self.physics)
        m_mat = Mark.objects.get(student=self.student, exam=self.marks_exam, subject=self.maths)
        self.assertEqual(m_phy.marks_obtained, Decimal('4.00'))
        self.assertEqual(m_mat.marks_obtained, Decimal('-1.00'))

        # Before result_released -> student cannot view solutions/results
        res_blocked = self.client.get(reverse('exam_result', args=[self.exam.pk]))
        self.assertRedirects(res_blocked, reverse('exam_home'), fetch_redirect_response=False)

        # Student gets 403 on admin results
        self.assertEqual(self.client.get(reverse('exams_admin_online_exam_results', args=[self.exam.pk])).status_code, 403)

        # Release results
        self.exam.result_released = True
        self.exam.save(update_fields=['result_released'])

        res_detail = self.client.get(reverse('exam_result', args=[self.exam.pk]))
        self.assertEqual(res_detail.status_code, 200)
        self.assertContains(res_detail, 'SOL_PHY_7')
        self.assertContains(res_detail, 'SOL_MAT_7')
        self.assertEqual(res_detail.context['accuracy'], 50.0)
        self.assertEqual(res_detail.context['quality_counts']['perfect'], 1)
        self.assertEqual(res_detail.context['quality_counts']['wasted'], 1)

        # New visual analytics route renders real data only (and no other-student comparison)
        res_analytics = self.client.get(reverse('exam_result_analytics', args=[self.exam.pk]))
        self.assertEqual(res_analytics.status_code, 200)
        self.assertContains(res_analytics, 'Grand Test P7')
        self.assertContains(res_analytics, 'Score Potential')
        self.assertContains(res_analytics, 'Current Electricity')
        self.assertContains(res_analytics, 'Calculus')
        self.assertNotContains(res_analytics, 'OtherStudent')
        self.assertNotContains(res_analytics, 'Top 10%ile')

        # Overall analysis shows student's own trend & weak chapters, no other student
        res_overall = self.client.get(reverse('exam_overall_analysis'))
        self.assertEqual(res_overall.status_code, 200)
        self.assertContains(res_overall, 'Grand Test P7')
        self.assertContains(res_overall, 'Calculus')
        self.assertNotContains(res_overall, 'OtherStudent')

        # Admin per-batch result table & Excel export
        self.client.force_login(self.admin_user)
        res_adm = self.client.get(f"{reverse('exams_admin_online_exam_results', args=[self.exam.pk])}?batch_id={self.batch.pk}")
        self.assertEqual(res_adm.status_code, 200)
        self.assertContains(res_adm, 'Lakshmi')
        self.assertContains(res_adm, 'OtherStudent')

        res_xlsx = self.client.get(f"{reverse('exams_admin_online_exam_results', args=[self.exam.pk])}?batch_id={self.batch.pk}&export=xlsx")
        self.assertEqual(res_xlsx.status_code, 200)
        wb = openpyxl.load_workbook(io.BytesIO(res_xlsx.content))
        rows = list(wb.active.iter_rows(values_only=True))
        self.assertEqual(len(rows), 3)  # header + 2 students in batch

    def test_online_exam_direct_students_across_different_sections(self):
        from datetime import timedelta
        from .models import OnlineExam, OnlineExamQuestion

        sec_b = Section.objects.create(group=self.group, year='1', name='B', academic_year=self.ay)
        u_b = User.objects.create_user(username='26NRI799', password='Password@123', role=User.ROLE_STUDENT)
        st_b = Student.objects.create(
            admission_number='26NRI799', name='SecB Student', mobile='9000000799',
            section=sec_b, academic_year=self.ay, user=u_b,
        )

        self.client.force_login(self.admin_user)
        res = self.client.post(reverse('exams_admin_online_exam_add'), {
            'title': 'Selected Multi-Section Exam',
            'exam_type': 'mock',
            'template': self.template.pk,
            'window_start': (self.now - timedelta(minutes=5)).strftime('%Y-%m-%dT%H:%M'),
            'window_end': (self.now + timedelta(minutes=90)).strftime('%Y-%m-%dT%H:%M'),
            'duration_minutes': 60,
            'late_entry_minutes': 30,
            'direct_students_submitted': '1',
            'student_ids': [self.student.pk, st_b.pk],
        })
        created_exam = OnlineExam.objects.get(title='Selected Multi-Section Exam')
        self.assertRedirects(res, reverse('exams_admin_online_exam_questions', args=[created_exam.pk]), fetch_redirect_response=False)
        self.assertEqual(set(created_exam.students.values_list('pk', flat=True)), {self.student.pk, st_b.pk})

        OnlineExamQuestion.objects.create(online_exam=created_exam, question=self.q_phy, order=1)
        OnlineExamQuestion.objects.create(online_exam=created_exam, question=self.q_mat, order=2)
        created_exam.is_published = True
        created_exam.save(update_fields=['is_published'])

        # Selected students (from Sec A & Sec B) can access; unselected other_student gets 404
        self.client.force_login(self.stu_user)
        self.assertEqual(self.client.get(reverse('exam_instructions', args=[created_exam.pk])).status_code, 200)
        self.client.force_login(u_b)
        self.assertEqual(self.client.get(reverse('exam_instructions', args=[created_exam.pk])).status_code, 200)
        self.client.force_login(self.other_user)
        self.assertEqual(self.client.get(reverse('exam_instructions', args=[created_exam.pk])).status_code, 404)

    def test_template_page_add_subject_api_and_student_403(self):
        self.client.force_login(self.stu_user)
        self.assertEqual(
            self.client.post(reverse('exams_admin_api_subject_add'), {'name': 'Biology'}).status_code,
            403,
        )

        self.client.force_login(self.admin_user)
        res = self.client.post(reverse('exams_admin_api_subject_add'), {'name': 'Biology'})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data['created'])
        self.assertEqual(data['name'], 'Biology')
        self.assertTrue(Subject.objects.filter(name='Biology').exists())

        res_get = self.client.get(reverse('exams_admin_template_add'))
        self.assertContains(res_get, 'Add Section Row')
        self.assertContains(res_get, 'Create Subject')

    def test_direct_quick_add_excel_upload_and_dpp_import_on_exam_and_dpp(self):
        from datetime import timedelta
        from .models import DPP, OnlineExam, OnlineExamQuestion

        exam = OnlineExam.objects.create(
            title='Direct Add Exam',
            template=self.template,
            window_start=self.now - timedelta(minutes=5),
            window_end=self.now + timedelta(minutes=90),
            duration_minutes=60,
        )
        dpp = DPP.objects.create(title='Direct DPP', chapter=self.ch_phy, is_published=True)

        # Student gets 403 on all 4 new endpoints
        self.client.force_login(self.stu_user)
        for url in (
            reverse('exams_admin_online_exam_quick_add', args=[exam.pk]),
            reverse('exams_admin_online_exam_upload', args=[exam.pk]),
            reverse('exams_admin_online_exam_import_dpp', args=[exam.pk]),
            reverse('exams_admin_dpp_quick_add', args=[dpp.pk]),
        ):
            self.assertEqual(self.client.post(url, {}).status_code, 403)

        self.client.force_login(self.admin_user)

        # 1. Quick-add a single-choice question directly to the DPP
        res_dpp_qa = self.client.post(reverse('exams_admin_dpp_quick_add', args=[dpp.pk]), {
            'question_type': 'single',
            'difficulty': 'easy',
            'text': 'DPP direct question?',
            'option_a': '10',
            'option_b': '20',
            'option_c': '30',
            'option_d': '40',
            'correct_answer': 'B',
            'solution': 'Because B.',
        })
        self.assertRedirects(res_dpp_qa, reverse('exams_admin_dpp_edit', args=[dpp.pk]), fetch_redirect_response=False)
        self.assertEqual(dpp.questions.count(), 1)

        # 2. Import matching question from that DPP into the OnlineExam
        res_imp = self.client.post(reverse('exams_admin_online_exam_import_dpp', args=[exam.pk]), {
            'dpp_id': dpp.pk,
        })
        self.assertRedirects(res_imp, reverse('exams_admin_online_exam_questions', args=[exam.pk]), fetch_redirect_response=False)
        self.assertEqual(exam.exam_questions.count(), 1)

        # 3. Quick-add a numerical Maths question directly on the OnlineExam
        res_exam_qa = self.client.post(reverse('exams_admin_online_exam_quick_add', args=[exam.pk]), {
            'subject_id': self.maths.pk,
            'question_type': 'numerical',
            'chapter_name': 'Matrices',
            'class_year': '2',
            'difficulty': 'medium',
            'text': 'Det of identity matrix?',
            'correct_answer': '1',
            'ideal_seconds': '60',
        })
        self.assertRedirects(res_exam_qa, reverse('exams_admin_online_exam_questions', args=[exam.pk]), fetch_redirect_response=False)
        self.assertEqual(exam.exam_questions.count(), 2)
        self.assertEqual(exam.validate_question_counts(), [])

        # Exam can now be published!
        self.client.post(reverse('exams_admin_online_exam_publish', args=[exam.pk]), {'action': 'publish'})
        exam.refresh_from_db()
        self.assertTrue(exam.is_published)

        # 4. Direct Excel upload on OnlineExam (raise Physics section limit to 2 so upload fits template)
        sec_phy = exam.template.sections.filter(subject=self.physics).first()
        if sec_phy:
            sec_phy.question_count = 2
            sec_phy.save(update_fields=['question_count'])
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append([
            'subject', 'class_year', 'chapter', 'topic', 'difficulty',
            'question_type', 'text', 'option_a', 'option_b', 'option_c', 'option_d',
            'correct_answer', 'solution', 'ideal_seconds', 'status',
        ])
        ws.append([
            'Physics', '1', 'Kinematics', 'Motion', 'easy',
            'single', 'Excel direct Q?', 'A1', 'B1', 'C1', 'D1',
            'A', 'Sol', '60', 'ready',
        ])
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        upload = SimpleUploadedFile(
            'direct.xlsx', buf.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        res_prev = self.client.post(reverse('exams_admin_online_exam_upload', args=[exam.pk]), {'file': upload})
        self.assertEqual(res_prev.status_code, 200)
        res_up = self.client.post(reverse('exams_admin_online_exam_upload', args=[exam.pk]), {
            'action': 'confirm',
            'upload_token': res_prev.context['upload_token'],
        })
        self.assertRedirects(res_up, reverse('exams_admin_online_exam_questions', args=[exam.pk]), fetch_redirect_response=False)
        self.assertEqual(exam.exam_questions.count(), 3)

    def test_seed_jee_mock_command_creates_valid_75_question_exam(self):
        from django.core.management import call_command
        from .models import OnlineExam

        call_command('seed_jee_mock', title='JEE Main Seeded Verification')
        exam = OnlineExam.objects.get(title='JEE Main Seeded Verification')
        self.assertTrue(exam.is_published)
        self.assertEqual(exam.duration_minutes, 180)
        self.assertEqual(exam.exam_questions.count(), 75)
        self.assertEqual(exam.validate_question_counts(), [])
        for eq in exam.exam_questions.select_related('question'):
            eq.question.full_clean()


class ExitExamAndBlockersTests(TestCase):
    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        from .models import ExamTemplate, ExamTemplateSection, OnlineExam, OnlineExamQuestion

        self.now = timezone.now()
        self.ay = AcademicYear.objects.create(
            name='2026-2027',
            is_active=True,
            start_date='2026-06-01',
            end_date='2027-04-30',
        )
        self.group, _ = Group.objects.get_or_create(code='MPC', defaults={'name': 'MPC'})
        self.sec = Section.objects.create(group=self.group, year='1', name='A', academic_year=self.ay)

        self.admin_user = User.objects.create_user(
            username='admin_exit', password='Password@123', role=User.ROLE_ADMIN
        )
        self.stu_user = User.objects.create_user(
            username='26NRI801', password='Password@123', role=User.ROLE_STUDENT
        )
        self.student = Student.objects.create(
            admission_number='26NRI801', name='Exit Student', mobile='9000000801',
            section=self.sec, academic_year=self.ay, user=self.stu_user,
        )
        self.other_user = User.objects.create_user(
            username='26NRI802', password='Password@123', role=User.ROLE_STUDENT
        )
        self.other_student = Student.objects.create(
            admission_number='26NRI802', name='Unassigned Student', mobile='9000000802',
            section=self.sec, academic_year=self.ay, user=self.other_user,
        )

        self.batch = Batch.objects.create(name='Exit Batch', academic_year=self.ay)
        self.batch.students.add(self.student)

        self.physics, _ = Subject.objects.get_or_create(name='Physics')
        self.chapter = Chapter.objects.create(subject=self.physics, name='Optics Exit', class_year='2')
        self.q1 = Question.objects.create(
            chapter=self.chapter,
            question_type=Question.TYPE_SINGLE,
            text='Exit Q1?',
            options={'A': '1', 'B': '2', 'C': '3', 'D': '4'},
            correct_answer='A',
            solution='Exit Sol 1',
            status=Question.STATUS_READY,
        )
        self.template = ExamTemplate.objects.create(name='Exit Template', duration_minutes=180)
        ExamTemplateSection.objects.create(
            template=self.template, subject=self.physics,
            question_type=Question.TYPE_SINGLE, question_count=1, marks_correct=4, marks_wrong=1, order=1,
        )

    def test_session_expiry_skipped_for_active_attempt_and_extended(self):
        from datetime import timedelta
        from accounts.models import LoginSession
        from .models import ExamAttempt, OnlineExam, OnlineExamQuestion

        exam = OnlineExam.objects.create(
            title='3hr Exit Exam',
            exam_type=OnlineExam.TYPE_EXIT,
            template=self.template,
            window_start=self.now - timedelta(minutes=5),
            window_end=self.now + timedelta(minutes=200),
            duration_minutes=180,
            late_entry_minutes=30,
            is_published=True,
        )
        exam.batches.add(self.batch)
        OnlineExamQuestion.objects.create(online_exam=exam, question=self.q1, order=1)

        self.client.force_login(self.stu_user)
        # Create an old LoginSession (> 120 min ago)
        ls = LoginSession.objects.create(
            user=self.stu_user, ip_address='127.0.0.1', device_info='Test', login_role='student'
        )
        LoginSession.objects.filter(pk=ls.pk).update(login_time=self.now - timedelta(minutes=130))
        sess = self.client.session
        sess['login_session_id'] = ls.pk
        sess.save()

        # Without active attempt, SessionExpiryMiddleware logs student out
        res_expired = self.client.get('/exam/')
        self.assertRedirects(res_expired, '/login/', fetch_redirect_response=False)

        # Re-login and create an in_progress attempt -> SessionExpiryMiddleware skips expiry on /exam/
        self.client.force_login(self.stu_user)
        ls2 = LoginSession.objects.create(
            user=self.stu_user, ip_address='127.0.0.1', device_info='Test', login_role='student'
        )
        LoginSession.objects.filter(pk=ls2.pk).update(login_time=self.now - timedelta(minutes=130))
        sess = self.client.session
        sess['login_session_id'] = ls2.pk
        sess.save()

        attempt = ExamAttempt.objects.create(
            online_exam=exam,
            student=self.student,
            status=ExamAttempt.STATUS_IN_PROGRESS,
            started_at=self.now - timedelta(minutes=10),
            server_end_time=self.now + timedelta(minutes=170),
            question_order=[self.q1.pk],
        )
        from .models import AttemptAnswer
        AttemptAnswer.objects.create(attempt=attempt, question=self.q1)

        res_take = self.client.get(reverse('exam_take', args=[exam.pk]))
        self.assertEqual(res_take.status_code, 200)
        # Session extended beyond default 7200s (170*60 + 600 = 10800s)
        self.assertGreater(self.client.session.get_expiry_age(), 7200)

    def test_storage_agnostic_photo_and_question_image_without_path(self):
        from datetime import timedelta
        from unittest.mock import PropertyMock, patch
        from .models import ExamAttempt, OnlineExam, OnlineExamQuestion

        exam = OnlineExam.objects.create(
            title='S3 Image Test',
            template=self.template,
            window_start=self.now - timedelta(minutes=5),
            window_end=self.now + timedelta(minutes=60),
            duration_minutes=60,
            is_published=True,
        )
        exam.batches.add(self.batch)
        OnlineExamQuestion.objects.create(online_exam=exam, question=self.q1, order=1)
        ExamAttempt.objects.create(
            online_exam=exam, student=self.student, status=ExamAttempt.STATUS_IN_PROGRESS,
            server_end_time=self.now + timedelta(minutes=60), question_order=[self.q1.pk],
        )

        # Simulate S3 storage where .path raises NotImplementedError and .open('rb') returns bytes
        self.student.photo.name = 'students/photos/s3_test.jpg'
        self.student.save(update_fields=['photo'])
        self.q1.image.name = 'exams/questions/s3_q.png'
        self.q1.save(update_fields=['image'])

        self.client.force_login(self.stu_user)
        with patch('django.db.models.fields.files.FieldFile.path', new_callable=PropertyMock) as mock_path, \
             patch('django.db.models.fields.files.FieldFile.open', side_effect=lambda *a, **kw: io.BytesIO(b'IMGDATA')):
            mock_path.side_effect = NotImplementedError('S3 has no local path')
            res_photo = self.client.get(reverse('exam_my_photo'))
            self.assertEqual(res_photo.status_code, 200)
            self.assertEqual(b''.join(res_photo.streaming_content), b'IMGDATA')

            res_qimg = self.client.get(reverse('exam_question_image', args=[self.q1.pk]))
            self.assertEqual(res_qimg.status_code, 200)
            self.assertEqual(b''.join(res_qimg.streaming_content), b'IMGDATA')

        # Unassigned student gets 403 on question image
        self.client.force_login(self.other_user)
        self.assertEqual(self.client.get(reverse('exam_question_image', args=[self.q1.pk])).status_code, 403)

    def test_submit_applies_pending_items_within_30s_and_rejects_after_30s(self):
        import json
        from datetime import timedelta
        from decimal import Decimal
        from .models import AttemptAnswer, ExamAttempt, OnlineExam, OnlineExamQuestion

        exam = OnlineExam.objects.create(
            title='Pending Submit Exam',
            template=self.template,
            window_start=self.now - timedelta(minutes=65),
            window_end=self.now + timedelta(minutes=60),
            duration_minutes=60,
            is_published=True,
        )
        exam.batches.add(self.batch)
        OnlineExamQuestion.objects.create(online_exam=exam, question=self.q1, order=1)

        # Within 30s grace -> pending_items applied and scored
        att1 = ExamAttempt.objects.create(
            online_exam=exam, student=self.student, status=ExamAttempt.STATUS_IN_PROGRESS,
            started_at=self.now - timedelta(minutes=60),
            server_end_time=self.now - timedelta(seconds=10),
            question_order=[self.q1.pk],
        )
        AttemptAnswer.objects.create(attempt=att1, question=self.q1)

        self.client.force_login(self.stu_user)
        res = self.client.post(reverse('exam_submit', args=[exam.pk]), {
            'auto': '1',
            'pending_items': json.dumps([{
                'question_id': self.q1.pk,
                'selected_answer': 'A',
                'state': 'answered',
                'delta_seconds': 15,
                'action': 'submit',
            }]),
        })
        self.assertRedirects(res, reverse('exam_home'), fetch_redirect_response=False)
        att1.refresh_from_db()
        self.assertEqual(att1.status, ExamAttempt.STATUS_SUBMITTED)
        self.assertEqual(att1.total_score, Decimal('4.00'))

        # Beyond 30s grace -> pending_items ignored (score stays 0.00)
        self.batch.students.add(self.other_student)
        att2 = ExamAttempt.objects.create(
            online_exam=exam, student=self.other_student, status=ExamAttempt.STATUS_IN_PROGRESS,
            started_at=self.now - timedelta(minutes=65),
            server_end_time=self.now - timedelta(seconds=45),
            question_order=[self.q1.pk],
        )
        AttemptAnswer.objects.create(attempt=att2, question=self.q1)
        self.client.force_login(self.other_user)
        self.client.post(reverse('exam_submit', args=[exam.pk]), {
            'auto': '1',
            'pending_items': json.dumps([{
                'question_id': self.q1.pk,
                'selected_answer': 'A',
                'state': 'answered',
                'delta_seconds': 15,
                'action': 'submit',
            }]),
        })
        att2.refresh_from_db()
        self.assertEqual(att2.status, ExamAttempt.STATUS_SUBMITTED)
        self.assertEqual(att2.total_score, Decimal('0.00'))

    def test_online_exam_results_finalizes_expired_in_progress_attempts(self):
        from datetime import timedelta
        from decimal import Decimal
        from .models import AttemptAnswer, ExamAttempt, OnlineExam, OnlineExamQuestion

        exam = OnlineExam.objects.create(
            title='Results Finalize Exam',
            template=self.template,
            window_start=self.now - timedelta(minutes=90),
            window_end=self.now + timedelta(minutes=30),
            duration_minutes=60,
            is_published=True,
        )
        exam.batches.add(self.batch)
        OnlineExamQuestion.objects.create(online_exam=exam, question=self.q1, order=1)
        att = ExamAttempt.objects.create(
            online_exam=exam, student=self.student, status=ExamAttempt.STATUS_IN_PROGRESS,
            started_at=self.now - timedelta(minutes=70),
            server_end_time=self.now - timedelta(minutes=10),
            question_order=[self.q1.pk],
        )
        AttemptAnswer.objects.create(attempt=att, question=self.q1, selected_answer='A', state='answered')

        self.client.force_login(self.admin_user)
        res = self.client.get(f"{reverse('exams_admin_online_exam_results', args=[exam.pk])}?batch_id={self.batch.pk}")
        self.assertEqual(res.status_code, 200)
        att.refresh_from_db()
        self.assertEqual(att.status, ExamAttempt.STATUS_SUBMITTED)
        self.assertTrue(att.auto_submitted)
        self.assertEqual(att.total_score, Decimal('4.00'))

    def test_exit_exam_home_card_states_and_instructions(self):
        from datetime import timedelta
        from .models import ExamAttempt, OnlineExam, OnlineExamQuestion

        # 1. Upcoming exit exam -> shown in Exit Exam card with countdown, no Start button, not repeated in Online Exams
        exit_ex = OnlineExam.objects.create(
            title='Final Exit Test',
            exam_type=OnlineExam.TYPE_EXIT,
            template=self.template,
            window_start=self.now + timedelta(hours=2),
            window_end=self.now + timedelta(hours=5),
            duration_minutes=180,
            late_entry_minutes=15,
            is_published=True,
        )
        exit_ex.batches.add(self.batch)
        OnlineExamQuestion.objects.create(online_exam=exit_ex, question=self.q1, order=1)

        # Unassigned student does NOT see Exit Exam card
        self.client.force_login(self.other_user)
        res_unassigned = self.client.get('/exam/')
        self.assertNotContains(res_unassigned, 'Final Exit Test')

        # Assigned student sees upcoming state (no start button)
        self.client.force_login(self.stu_user)
        res_up = self.client.get('/exam/')
        self.assertContains(res_up, 'Exit Exam')
        self.assertContains(res_up, 'Final Exit Test')
        self.assertContains(res_up, 'Starts in')
        self.assertNotContains(res_up, reverse('exam_instructions', args=[exit_ex.pk]))

        # 2. Missed state (past late entry)
        exit_ex.window_start = self.now - timedelta(minutes=30)
        exit_ex.save(update_fields=['window_start'])
        res_missed = self.client.get('/exam/')
        self.assertContains(res_missed, 'Late Entry Closed / Missed')

        # 3. Open state -> Instructions & Start visible, Exit Exam Rules shown on instructions page
        exit_ex.window_start = self.now - timedelta(minutes=5)
        exit_ex.save(update_fields=['window_start'])
        res_open = self.client.get('/exam/')
        self.assertContains(res_open, 'Instructions &amp; Start')
        res_inst = self.client.get(reverse('exam_instructions', args=[exit_ex.pk]))
        self.assertContains(res_inst, 'Exit Exam Rules')
        self.assertContains(res_inst, 'One Attempt Only')

        # 4. In-progress -> Resume
        self.client.post(reverse('exam_instructions', args=[exit_ex.pk]), {'declaration': '1'})
        res_prog = self.client.get('/exam/')
        self.assertContains(res_prog, 'Resume')

        # 5. Submitted -> Awaiting Result (result_released stays False)
        self.client.post(reverse('exam_submit', args=[exit_ex.pk]), {'auto': '0'})
        exit_ex.refresh_from_db()
        self.assertFalse(exit_ex.result_released)
        res_sub = self.client.get('/exam/')
        self.assertContains(res_sub, 'Submitted — Awaiting Result')

        # 6. Released -> score & solutions link
        exit_ex.result_released = True
        exit_ex.save(update_fields=['result_released'])
        res_rel = self.client.get('/exam/')
        self.assertContains(res_rel, 'Solutions (0.00)')


class BatchAnalysisTests(TestCase):
    def setUp(self):
        from datetime import datetime
        from decimal import Decimal
        from zoneinfo import ZoneInfo
        from django.utils import timezone
        from faculty.models import Faculty
        from marks.models import Exam as MarksExam, ExamCategory, ExamType, Mark
        from .models import (
            AttemptAnswer,
            ExamAttempt,
            ExamTemplate,
            ExamTemplateSection,
            OnlineExam,
            OnlineExamQuestion,
            QuestionVisitEvent,
        )

        self.ist = ZoneInfo('Asia/Kolkata')
        self.ay = AcademicYear.objects.create(
            name='2026-2027-BA', is_active=True,
            start_date='2026-06-01', end_date='2027-04-30',
        )
        self.group, _ = Group.objects.get_or_create(code='MPC', defaults={'name': 'MPC'})
        self.sec_a = Section.objects.create(group=self.group, year='1', name='BA-A', academic_year=self.ay)
        self.sec_b = Section.objects.create(group=self.group, year='1', name='BA-B', academic_year=self.ay)
        self.subj, _ = Subject.objects.get_or_create(name='Mathematics')
        self.chap = Chapter.objects.create(subject=self.subj, name='Calculus', class_year='1')
        self.cat_main = ExamCategory.objects.create(name='Weekend Test')
        self.cat_other = ExamCategory.objects.create(name='Grand Test')

        self.admin_user = User.objects.create_user(username='ba_admin', password='pw', role='admin')
        self.fac_user = User.objects.create_user(username='ba_fac', password='pw', role='faculty')
        self.fac = Faculty.objects.create(
            user=self.fac_user, name='Faculty A', phone='9999999901',
            date_of_joining='2026-06-01',
        )
        self.fac.assigned_sections.add(self.sec_a)

        self.u1 = User.objects.create_user(username='BA001', password='pw', role='student')
        self.s1 = Student.objects.create(
            admission_number='BA001', name='Alice', section=self.sec_a,
            academic_year=self.ay, user=self.u1, is_active=True,
        )
        self.s2 = Student.objects.create(
            admission_number='BA002', name='Bob', section=self.sec_a,
            academic_year=self.ay, is_active=True,
        )
        self.s3 = Student.objects.create(
            admission_number='BA003', name='Charlie', section=self.sec_b,
            academic_year=self.ay, is_active=True,
        )

        self.batch = Batch.objects.create(name='Batch Alpha', academic_year=self.ay)
        self.batch.students.add(self.s1, self.s2, self.s3)

        self.q1 = Question.objects.create(
            chapter=self.chap, topic='Limits', difficulty='easy',
            question_type='single', text='Q1 text',
            options={'A': '1', 'B': '2', 'C': '3', 'D': '4'},
            correct_answer='A', ideal_seconds=60, status='ready',
        )
        self.q2 = Question.objects.create(
            chapter=self.chap, topic='Derivatives', difficulty='hard',
            question_type='single', text='Q2 text',
            options={'A': '1', 'B': '2', 'C': '3', 'D': '4'},
            correct_answer='B', ideal_seconds=60, status='ready',
        )

        self.tpl = ExamTemplate.objects.create(name='BA Template', duration_minutes=60)
        ExamTemplateSection.objects.create(
            template=self.tpl, subject=self.subj, question_type='single',
            question_count=2, marks_correct=Decimal('4.00'), marks_wrong=Decimal('1.00'), order=1,
        )

        # Exam 1 on 2026-12-01 IST (closed, unreleased to test staff visibility)
        dt1 = datetime(2026, 12, 1, 10, 0, tzinfo=self.ist)
        self.ex1 = OnlineExam.objects.create(
            title='Day 1 Test', exam_type='mock', category=self.cat_main,
            template=self.tpl, window_start=dt1, window_end=dt1 + timezone.timedelta(hours=2),
            duration_minutes=60, is_published=True, result_released=False,
        )
        self.ex1.batches.add(self.batch)
        OnlineExamQuestion.objects.create(online_exam=self.ex1, question=self.q1, order=1)
        OnlineExamQuestion.objects.create(online_exam=self.ex1, question=self.q2, order=2)

        # Exam 2 on 2026-12-02 IST (closed)
        dt2 = datetime(2026, 12, 2, 10, 0, tzinfo=self.ist)
        self.ex2 = OnlineExam.objects.create(
            title='Day 2 Test', exam_type='mock', category=self.cat_other,
            template=self.tpl, window_start=dt2, window_end=dt2 + timezone.timedelta(hours=2),
            duration_minutes=60, is_published=True, result_released=True,
        )
        self.ex2.batches.add(self.batch)
        OnlineExamQuestion.objects.create(online_exam=self.ex2, question=self.q1, order=1)
        OnlineExamQuestion.objects.create(online_exam=self.ex2, question=self.q2, order=2)

        # Alice: took Exam 1 (4 + 4 = 8/8) and Exam 2 (4 - 1 = 3/8) -> cumulative 11/16 = 68.75%
        a1_1 = ExamAttempt.objects.create(
            online_exam=self.ex1, student=self.s1, status='submitted',
            question_order=[self.q1.pk, self.q2.pk],
            server_end_time=dt1 + timezone.timedelta(hours=1),
            submitted_at=dt1 + timezone.timedelta(minutes=20),
            total_score=Decimal('8.00'),
        )
        AttemptAnswer.objects.create(attempt=a1_1, question=self.q1, selected_answer='A', is_correct=True, marks_awarded=Decimal('4.00'), time_spent_seconds=50)
        AttemptAnswer.objects.create(attempt=a1_1, question=self.q2, selected_answer='B', is_correct=True, marks_awarded=Decimal('4.00'), time_spent_seconds=70)
        QuestionVisitEvent.objects.create(attempt=a1_1, question=self.q1)

        a1_2 = ExamAttempt.objects.create(
            online_exam=self.ex2, student=self.s1, status='submitted',
            question_order=[self.q1.pk, self.q2.pk],
            server_end_time=dt2 + timezone.timedelta(hours=1),
            submitted_at=dt2 + timezone.timedelta(minutes=25),
            total_score=Decimal('3.00'),
        )
        AttemptAnswer.objects.create(attempt=a1_2, question=self.q1, selected_answer='A', is_correct=True, marks_awarded=Decimal('4.00'), time_spent_seconds=50)
        AttemptAnswer.objects.create(attempt=a1_2, question=self.q2, selected_answer='C', is_correct=False, marks_awarded=Decimal('-1.00'), time_spent_seconds=100)

        # Bob: took Exam 1 only (3/8 = 37.5%), missed Exam 2 -> cumulative must be 3/8 = 37.5% (NOT 3/16!)
        a2_1 = ExamAttempt.objects.create(
            online_exam=self.ex1, student=self.s2, status='submitted',
            question_order=[self.q1.pk, self.q2.pk],
            server_end_time=dt1 + timezone.timedelta(hours=1),
            submitted_at=dt1 + timezone.timedelta(minutes=30),
            total_score=Decimal('3.00'),
        )
        AttemptAnswer.objects.create(attempt=a2_1, question=self.q1, selected_answer='A', is_correct=True, marks_awarded=Decimal('4.00'), time_spent_seconds=80)
        AttemptAnswer.objects.create(attempt=a2_1, question=self.q2, selected_answer='D', is_correct=False, marks_awarded=Decimal('-1.00'), time_spent_seconds=100)

        # Charlie (section B): took Exam 1 (8/8)
        a3_1 = ExamAttempt.objects.create(
            online_exam=self.ex1, student=self.s3, status='submitted',
            question_order=[self.q1.pk, self.q2.pk],
            server_end_time=dt1 + timezone.timedelta(hours=1),
            submitted_at=dt1 + timezone.timedelta(minutes=15),
            total_score=Decimal('8.00'),
        )
        AttemptAnswer.objects.create(attempt=a3_1, question=self.q1, selected_answer='A', is_correct=True, marks_awarded=Decimal('4.00'), time_spent_seconds=45)
        AttemptAnswer.objects.create(attempt=a3_1, question=self.q2, selected_answer='B', is_correct=True, marks_awarded=Decimal('4.00'), time_spent_seconds=45)
        self.a1_2 = a1_2

        # Paper test (one linked to ex1 -> excluded, one standalone -> included)
        et, _ = ExamType.objects.get_or_create(name='Weekend')
        me_linked = MarksExam.objects.create(
            exam_type=et, academic_year=self.ay, group=self.group,
            category=self.cat_main, date=dt1.date(), max_marks=100,
        )
        self.ex1.linked_marks_exam = me_linked
        self.ex1.save(update_fields=['linked_marks_exam'])
        Mark.objects.create(student=self.s1, exam=me_linked, subject=self.subj, marks_obtained=Decimal('99.00'))

        me_paper = MarksExam.objects.create(
            exam_type=et, custom_name='Offline Paper 1', academic_year=self.ay, group=self.group,
            category=self.cat_main, date=dt2.date(), max_marks=100,
        )
        Mark.objects.create(student=self.s1, exam=me_paper, subject=self.subj, marks_obtained=Decimal('85.00'))

    def test_cumulative_absent_and_daily_filters(self):
        self.client.force_login(self.admin_user)
        url = reverse('exams_admin_batch_analysis', args=[self.batch.pk])

        # Cumulative (admin sees all 3 students + unreleased Day 1 Test)
        res = self.client.get(url, {'view': 'cumulative'})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Alice')
        self.assertContains(res, 'Bob')
        self.assertContains(res, 'Charlie')
        # Bob's cumulative % is 37.5% (absent Exam 2 NOT counted as 0)
        rows_by_adm = {r['admission_number']: r for r in res.context['student_rows']}
        self.assertEqual(rows_by_adm['BA002']['score_pct'], 37.5)
        self.assertEqual(rows_by_adm['BA002']['tests_missed'], 1)
        self.assertEqual(rows_by_adm['BA001']['score_pct'], 68.75)

        # Daily filter for 2026-12-01 IST shows Day 1 Test only
        res_d1 = self.client.get(url, {'view': 'daily', 'date': '2026-12-01'})
        self.assertEqual(res_d1.status_code, 200)
        self.assertEqual(len(res_d1.context['exams_list']), 1)
        self.assertEqual(res_d1.context['exams_list'][0].title, 'Day 1 Test')

        # Category filter
        res_cat = self.client.get(url, {'view': 'cumulative', 'category': str(self.cat_other.pk)})
        self.assertEqual(len(res_cat.context['exams_list']), 1)
        self.assertEqual(res_cat.context['exams_list'][0].title, 'Day 2 Test')

    def test_faculty_section_scoping_and_exports(self):
        self.client.force_login(self.fac_user)
        url = reverse('exams_admin_batch_analysis', args=[self.batch.pk])

        # Faculty sees Alice & Bob (sec_a), NOT Charlie (sec_b), and sees scope banner
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Showing figures for your assigned sections only')
        self.assertContains(res, 'Alice')
        self.assertContains(res, 'Bob')
        self.assertNotContains(res, 'Charlie')

        # Faculty requesting Charlie's student_id or compare_ids gets 403
        res_403 = self.client.get(url, {'student_id': str(self.s3.pk)})
        self.assertEqual(res_403.status_code, 403)
        res_cmp_403 = self.client.get(url, {'compare_ids': [str(self.s1.pk), str(self.s3.pk)]})
        self.assertEqual(res_cmp_403.status_code, 403)

        # Excel export for faculty contains only Alice & Bob
        res_xls = self.client.get(url, {'export': 'excel'})
        self.assertEqual(res_xls.status_code, 200)
        wb = openpyxl.load_workbook(io.BytesIO(res_xls.content))
        sheet_text = ' '.join(str(c.value) for row in wb.active.iter_rows() for c in row if c.value is not None)
        self.assertIn('Alice', sheet_text)
        self.assertNotIn('Charlie', sheet_text)

        # PDF export for Alice succeeds
        res_pdf = self.client.get(url, {'student_id': str(self.s1.pk), 'export': 'pdf'})
        self.assertEqual(res_pdf.status_code, 200)
        self.assertEqual(res_pdf['Content-Type'], 'application/pdf')
        self.assertTrue(res_pdf.content.startswith(b'%PDF'))

    def test_paper_tests_excludes_linked_exam_and_student_page_unchanged(self):
        self.client.force_login(self.admin_user)
        url = reverse('exams_admin_batch_analysis', args=[self.batch.pk])
        res_paper = self.client.get(url, {'tab': 'paper'})
        self.assertEqual(res_paper.status_code, 200)
        self.assertContains(res_paper, 'Offline Paper 1')
        self.assertContains(res_paper, '85.0')
        self.assertNotContains(res_paper, '99.00')

        # Student analytics page still works identically via shared service
        self.client.force_login(self.u1)
        res_stu = self.client.get(reverse('exam_result_analytics', args=[self.ex2.pk]))
        self.assertEqual(res_stu.status_code, 200)
        self.assertContains(res_stu, 'Day 2 Test')


class ExamQuestionUploadAndStorageTests(TestCase):
    def setUp(self):
        from datetime import timedelta
        from decimal import Decimal
        from django.utils import timezone
        from .models import ExamTemplate, ExamTemplateSection, OnlineExam, OnlineExamQuestion

        self.ay = AcademicYear.objects.create(
            name='2026-2027-UP', is_active=True,
            start_date='2026-06-01', end_date='2027-04-30',
        )
        self.group, _ = Group.objects.get_or_create(code='MPC', defaults={'name': 'MPC'})
        self.sec = Section.objects.create(group=self.group, year='1', name='UP-A', academic_year=self.ay)
        self.subj, _ = Subject.objects.get_or_create(name='Physics')
        self.admin_user = User.objects.create_user(username='up_admin', password='pw', role='admin')
        self.stu_user = User.objects.create_user(username='UP001', password='pw', role='student')
        self.student = Student.objects.create(
            admission_number='UP001', name='Upload Student', section=self.sec,
            academic_year=self.ay, user=self.stu_user, is_active=True,
        )
        self.batch = Batch.objects.create(name='Upload Batch', academic_year=self.ay)
        self.batch.students.add(self.student)

        self.tpl = ExamTemplate.objects.create(name='Upload Tpl', duration_minutes=60)
        ExamTemplateSection.objects.create(
            template=self.tpl, subject=self.subj, question_type='single',
            question_count=5, marks_correct=Decimal('4.00'), marks_wrong=Decimal('1.00'), order=1,
        )
        now = timezone.now()
        self.exam = OnlineExam.objects.create(
            title='Upload Exam', exam_type='mock', template=self.tpl,
            window_start=now - timedelta(hours=1), window_end=now + timedelta(hours=2),
            duration_minutes=60, is_published=True,
        )
        self.exam.batches.add(self.batch)
        self.upload_url = reverse('exams_admin_online_exam_upload', args=[self.exam.pk])

    def _make_xlsx(self, rows):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['subject', 'class_year', 'chapter', 'topic', 'difficulty', 'question_type', 'text',
                   'option_a', 'option_b', 'option_c', 'option_d', 'correct_answer', 'ideal_seconds', 'solution'])
        for r in rows:
            ws.append(r)
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        return SimpleUploadedFile('questions.xlsx', buf.getvalue(),
                                  content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

    def _make_png_bytes(self, color=(200, 50, 50)):
        from PIL import Image
        buf = io.BytesIO()
        Image.new('RGB', (20, 20), color=color).save(buf, format='PNG')
        return buf.getvalue()

    def _make_zip(self, files_dict):
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as zf:
            for fname, data in files_dict.items():
                zf.writestr(fname, data)
        buf.seek(0)
        return SimpleUploadedFile('images.zip', buf.getvalue(), content_type='application/zip')

    def test_valid_upload_with_images_preview_and_confirm(self):
        self.client.force_login(self.admin_user)
        xlsx = self._make_xlsx([
            ['Physics', '1', 'Kinematics', 'Motion', 'easy', 'single', 'Line1\nLine2', '1', '2', '3', '4', 'A', 60, 'Sol1'],
            ['Physics', '1', 'Dynamics', 'Force', 'medium', 'single', 'Second Q', '5', '6', '7', '8', 'B', 90, 'Sol2'],
        ])
        zfile = self._make_zip({'Q1.png': self._make_png_bytes()})

        res_prev = self.client.post(self.upload_url, {'file': xlsx, 'images_zip': zfile})
        self.assertEqual(res_prev.status_code, 200)
        self.assertFalse(res_prev.context['has_errors'])
        token = res_prev.context['upload_token']
        self.assertTrue(token)
        self.assertEqual(self.exam.exam_questions.count(), 0)

        res_conf = self.client.post(self.upload_url, {'action': 'confirm', 'upload_token': token}, follow=True)
        self.assertEqual(res_conf.status_code, 200)
        eqs = list(self.exam.exam_questions.select_related('question').order_by('order'))
        self.assertEqual(len(eqs), 2)
        self.assertEqual(eqs[0].question.text, 'Line1\nLine2')
        self.assertTrue(bool(eqs[0].question.image.name))
        self.assertFalse(bool(eqs[1].question.image.name))

        # Duplicate upload of same questions + images must be blocked
        xlsx_dup = self._make_xlsx([
            ['Physics', '1', 'Kinematics', 'Motion', 'easy', 'single', 'Line1\nLine2', '1', '2', '3', '4', 'A', 60, 'Sol1'],
        ])
        zfile_dup = self._make_zip({'Q1.png': self._make_png_bytes()})
        res_dup = self.client.post(self.upload_url, {'file': xlsx_dup, 'images_zip': zfile_dup})
        self.assertEqual(res_dup.status_code, 200)
        self.assertTrue(res_dup.context['has_errors'])
        self.assertContains(res_dup, 'Duplicate question')

    def test_one_bad_row_and_unmatched_image_import_nothing(self):
        self.client.force_login(self.admin_user)
        xlsx = self._make_xlsx([
            ['Physics', '1', 'Kinematics', '', 'easy', 'single', 'Valid Q', '1', '2', '3', '4', 'A', 60, ''],
            ['Physics', '1', 'Kinematics', '', 'easy', 'single', 'Bad Q', '1', '2', '3', '4', 'Z', 60, ''],
        ])
        res_bad = self.client.post(self.upload_url, {'file': xlsx})
        self.assertEqual(res_bad.status_code, 200)
        self.assertTrue(res_bad.context['has_errors'])
        self.assertEqual(res_bad.context['upload_token'], '')
        self.assertEqual(self.exam.exam_questions.count(), 0)

        xlsx_ok = self._make_xlsx([
            ['Physics', '1', 'Kinematics', '', 'easy', 'single', 'Only Q1', '1', '2', '3', '4', 'A', 60, ''],
        ])
        z_unmatched = self._make_zip({'Q5.png': self._make_png_bytes()})
        res_unm = self.client.post(self.upload_url, {'file': xlsx_ok, 'images_zip': z_unmatched})
        self.assertTrue(res_unm.context['has_errors'])
        self.assertContains(res_unm, 'does not match any data row')
        self.assertEqual(self.exam.exam_questions.count(), 0)

    def test_upload_blocked_when_attempt_exists_and_s3_storage_without_path(self):
        from unittest.mock import patch
        from .models import ExamAttempt, OnlineExamQuestion

        chap = Chapter.objects.create(subject=self.subj, name='Optics', class_year='1')
        q = Question.objects.create(
            chapter=chap, question_type='single', text='Optics Q',
            options={'A': '1', 'B': '2', 'C': '3', 'D': '4'},
            correct_answer='A', status='ready',
        )
        q.image.save('q_s3.png', SimpleUploadedFile('q_s3.png', self._make_png_bytes(), content_type='image/png'))
        OnlineExamQuestion.objects.create(online_exam=self.exam, question=q, order=1)
        self.student.photo.save('stu_s3.png', SimpleUploadedFile('stu_s3.png', self._make_png_bytes(), content_type='image/png'))

        ExamAttempt.objects.create(
            online_exam=self.exam, student=self.student, status='in_progress',
            server_end_time=self.exam.window_end,
        )

        # Admin upload blocked once student has attempt
        self.client.force_login(self.admin_user)
        xlsx = self._make_xlsx([
            ['Physics', '1', 'Optics', '', 'easy', 'single', 'New Q', '1', '2', '3', '4', 'A', 60, ''],
        ])
        res_blk = self.client.post(self.upload_url, {'file': xlsx}, follow=True)
        self.assertContains(res_blk, 'Upload blocked')

        # S3-style storage where .path raises NotImplementedError works via .open('rb')
        from django.core.files.base import File
        from django.core.files.storage import FileSystemStorage
        png_bytes = self._make_png_bytes()
        self.client.force_login(self.stu_user)
        with patch.object(FileSystemStorage, 'path', side_effect=NotImplementedError('S3 has no .path')), \
             patch.object(FileSystemStorage, '_open', return_value=File(io.BytesIO(png_bytes))):
            r_img = self.client.get(reverse('exam_question_image', args=[q.pk]))
            self.assertEqual(r_img.status_code, 200)
            r_pho = self.client.get(reverse('exam_my_photo'))
            self.assertEqual(r_pho.status_code, 200)


class BatchResetStudentPasswordsActionTests(TestCase):
    def test_action_through_admin_page_resets_batch_students(self):
        ay = AcademicYear.objects.create(
            name='2026-2027-BR', is_active=True, start_date='2026-06-01', end_date='2027-04-30',
        )
        batch = Batch.objects.create(name='Reset Batch', academic_year=ay)
        student = Student.objects.create(
            admission_number='26NRI0201', name='Batch Student',
            mobile='9876543210', academic_year=ay,
        )
        batch.students.add(student)
        admin_user = User.objects.create_superuser(
            username='root_reset', password='KeepMe#123', email='r@example.com',
        )
        self.client.force_login(admin_user)

        res = self.client.post(reverse('admin:exams_batch_changelist'), {
            'action': 'reset_student_passwords_action',
            '_selected_action': [batch.pk],
        })

        self.assertEqual(res.status_code, 302)
        student.refresh_from_db()
        self.assertTrue(student.user.check_password('srinri@2026'))
        admin_user.refresh_from_db()
        self.assertTrue(admin_user.check_password('KeepMe#123'))


class StudentDetailsCardTests(TestCase):
    def setUp(self):
        from datetime import date, timedelta
        from decimal import Decimal
        from django.utils import timezone
        from .models import ExamAttempt, ExamTemplate, ExamTemplateSection, OnlineExam

        self.ay = AcademicYear.objects.create(
            name='2026-2027-SD', is_active=True, start_date='2026-06-01', end_date='2027-04-30',
        )
        self.group, _ = Group.objects.get_or_create(code='MPC', defaults={'name': 'MPC'})
        self.sec = Section.objects.create(group=self.group, year='1', name='SD-A', academic_year=self.ay)
        self.subj, _ = Subject.objects.get_or_create(name='Physics')

        self.u1 = User.objects.create_user(username='26SD001', password='pw', role='student')
        self.s1 = Student.objects.create(
            admission_number='26SD001',
            hall_ticket_number='HT-99881',
            name='Ananya Sharma',
            father_name='Ramesh Sharma',
            mobile='9876500001',
            aadhaar='123456789012',
            apaar_id='APAAR-1111',
            address='123 Secret Lane',
            date_of_birth=date(2009, 5, 14),
            section=self.sec,
            academic_year=self.ay,
            user=self.u1,
            is_active=True,
        )
        self.u2 = User.objects.create_user(username='26SD002', password='pw', role='student')
        self.s2 = Student.objects.create(
            admission_number='26SD002',
            hall_ticket_number='HT-77777',
            name='Vikram Rao',
            father_name='Suresh Rao',
            mobile='9876500002',
            section=self.sec,
            academic_year=self.ay,
            user=self.u2,
            is_active=True,
        )

        self.batch = Batch.objects.create(name='SD Batch', academic_year=self.ay)
        self.batch.students.add(self.s1, self.s2)

        self.tpl = ExamTemplate.objects.create(name='SD Tpl', duration_minutes=60)
        ExamTemplateSection.objects.create(
            template=self.tpl, subject=self.subj, question_type='single',
            question_count=1, marks_correct=Decimal('4.00'), marks_wrong=Decimal('1.00'), order=1,
        )
        now = timezone.now()
        self.exam = OnlineExam.objects.create(
            title='SD Grand Test', exam_type='mock', template=self.tpl,
            window_start=now - timedelta(hours=2), window_end=now + timedelta(hours=2),
            duration_minutes=60, is_published=True, result_released=True,
        )
        self.exam.batches.add(self.batch)

        ExamAttempt.objects.create(
            online_exam=self.exam, student=self.s1, status='submitted',
            server_end_time=now + timedelta(hours=1), submitted_at=now,
            total_score=Decimal('4.00'),
        )
        ExamAttempt.objects.create(
            online_exam=self.exam, student=self.s2, status='submitted',
            server_end_time=now + timedelta(hours=1), submitted_at=now,
            total_score=Decimal('0.00'),
        )

    def test_cards_show_logged_in_student_only_and_hide_sensitive_fields(self):
        self.client.force_login(self.u1)
        for url_name in ('exam_result', 'exam_result_analytics'):
            res = self.client.get(reverse(url_name, args=[self.exam.pk]))
            self.assertEqual(res.status_code, 200)
            self.assertContains(res, 'Student Details')
            self.assertContains(res, 'Ananya Sharma')
            self.assertContains(res, '26SD001')
            self.assertContains(res, 'HT-99881')
            self.assertContains(res, 'Ramesh Sharma')
            self.assertContains(res, 'SD-A')
            self.assertContains(res, 'SD Grand Test')
            # No photo -> no broken img tag for exam_my_photo
            self.assertNotContains(res, reverse('exam_my_photo'))
            # Other student's details must not appear
            self.assertNotContains(res, 'Vikram Rao')
            self.assertNotContains(res, 'HT-77777')
            # Sensitive fields must not appear
            self.assertNotContains(res, '123456789012')
            self.assertNotContains(res, 'APAAR-1111')
            self.assertNotContains(res, '9876500001')
            self.assertNotContains(res, '123 Secret Lane')

        # Even if URL has query params trying to spoof another admission_number, it is ignored
        res_spoof = self.client.get(reverse('exam_result', args=[self.exam.pk]), {'admission_number': '26SD002'})
        self.assertContains(res_spoof, 'Ananya Sharma')
        self.assertNotContains(res_spoof, 'Vikram Rao')
