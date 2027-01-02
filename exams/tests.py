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
        with self.assertNumQueries(6):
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

        # 4. Direct Excel upload on OnlineExam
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
        res_up = self.client.post(reverse('exams_admin_online_exam_upload', args=[exam.pk]), {'file': upload})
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
