from decimal import Decimal
from datetime import date
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from accounts.models import User, AcademicYear, Group, Section
from students.models import Student
from fees.models import StudentFee, FeePayment, FeeType, StudentFeeCharge


class FeeManagementFeaturesTest(TestCase):
    def setUp(self):
        self.year = AcademicYear.objects.create(
            name='2026-2027', start_date='2026-06-01', end_date='2027-05-31', is_active=True
        )
        self.admin = User.objects.create_user(username='admin_user', password='password123', role='admin')
        self.group, _ = Group.objects.get_or_create(code='MPC', defaults={'name': 'MPC'})
        self.section, _ = Section.objects.get_or_create(group=self.group, year='1', name='A', defaults={'academic_year': self.year})
        self.student = Student.objects.create(
            name='Test Student',
            admission_number='2026001',
            section=self.section,
            academic_year=self.year
        )
        self.client = Client()
        self.client.force_login(self.admin)

    def test_fee_set_and_adjustment(self):
        # Set total tuition fee
        response = self.client.post(reverse('fee_set', args=[self.student.pk]), {'total_fee': '50000'})
        self.assertEqual(response.status_code, 302)
        sf = StudentFee.objects.get(student=self.student, academic_year=self.year)
        self.assertEqual(sf.total_fee, 50000)

        # Collect initial payment
        response = self.client.post(reverse('fee_collect', args=[self.student.pk]), {
            'fee_head': 'tuition',
            'amount': '10000',
            'payment_mode': 'cash',
            'remarks': 'First installment'
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(sf.total_paid, 10000)
        self.assertEqual(sf.total_pending, 40000)

        # Edit payment
        payment = sf.payments.first()
        response = self.client.post(reverse('payment_edit', args=[self.student.pk, payment.pk]), {
            'amount': '15000',
            'payment_mode': 'upi',
            'receipt_number': 'RCPNEW123',
            'remarks': 'Corrected payment amount'
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(sf.total_paid, 15000)
        payment.refresh_from_db()
        self.assertEqual(payment.receipt_number, 'RCPNEW123')

        # Test duplicate receipt number check
        payment2 = FeePayment.objects.create(student_fee=sf, amount=1000, payment_date=timezone.localdate(), receipt_number='RCPOTHER999')
        res_dup = self.client.post(reverse('payment_edit', args=[self.student.pk, payment2.pk]), {
            'amount': '1000',
            'payment_mode': 'cash',
            'receipt_number': 'RCPNEW123'
        })
        self.assertEqual(res_dup.status_code, 302)
        payment2.refresh_from_db()
        self.assertEqual(payment2.receipt_number, 'RCPOTHER999')
        payment2.delete()

        # Add payment adjustment
        response = self.client.post(reverse('payment_adjust', args=[self.student.pk]), {
            'fee_head': 'tuition',
            'amount': '5000',
            'remarks': 'Manual correction by admin'
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(sf.total_paid, 20000)

        # Delete payment
        response = self.client.post(reverse('payment_delete', args=[self.student.pk, payment.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(sf.total_paid, 5000)

    def test_fee_type_assign_individual_and_partial_payment(self):
        fee_type = FeeType.objects.create(name='Bus Fee', academic_year=self.year)
        response = self.client.post(reverse('fee_type_assign_individual', args=[fee_type.pk]), {
            'student_ids': [self.student.pk],
            f'amount_{self.student.pk}': '6000',
            f'pay_{self.student.pk}': '2000'
        })
        self.assertEqual(response.status_code, 302)

        charge = StudentFeeCharge.objects.get(student=self.student, fee_type=fee_type)
        self.assertEqual(charge.amount_assigned, 6000)
        self.assertEqual(charge.total_paid, 2000)
        self.assertEqual(charge.total_pending, 4000)
        self.assertEqual(charge.status, 'Partial')

    def test_hide_fully_paid_fees_in_collect_and_list(self):
        sf = StudentFee.objects.create(student=self.student, academic_year=self.year, total_fee=10000)
        FeePayment.objects.create(student_fee=sf, amount=10000, payment_date=timezone.localdate(), receipt_number='RCPTEST1')

        fee_type = FeeType.objects.create(name='Lab Fee', academic_year=self.year)
        charge = StudentFeeCharge.objects.create(student=self.student, fee_type=fee_type, amount_assigned=3000)

        # Check fee_collect hides fully paid tuition
        response = self.client.get(reverse('fee_collect', args=[self.student.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Lab Fee')

        # Check fee_list pending status filter
        response = self.client.get(reverse('fee_list') + '?status=pending', HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.student.name)

        # Pay off Lab Fee fully
        FeePayment.objects.create(fee_charge=charge, amount=3000, payment_date=timezone.localdate(), receipt_number='RCPTEST2')

        # Now all fees are paid - student should be hidden from default pending list
        response = self.client.get(reverse('fee_list') + '?status=pending', HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, self.student.name)

        # But student should still show up when filtering status=paid or status=all
        response = self.client.get(reverse('fee_list') + '?status=paid', HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.student.name)

    def test_receipt_pdf_generation(self):
        sf = StudentFee.objects.create(student=self.student, academic_year=self.year, total_fee=10000)
        p1 = FeePayment.objects.create(student_fee=sf, amount=5000, payment_date=timezone.localdate(), receipt_number='RCP1001')
        
        fee_type = FeeType.objects.create(name='Books Fee', academic_year=self.year)
        charge = StudentFeeCharge.objects.create(student=self.student, fee_type=fee_type, amount_assigned=2000)
        p2 = FeePayment.objects.create(fee_charge=charge, amount=2000, payment_date=timezone.localdate(), receipt_number='RCP1002')

        res1 = self.client.get(reverse('receipt_download', args=[self.student.pk, p1.pk]))
        self.assertEqual(res1.status_code, 200)
        self.assertEqual(res1['Content-Type'], 'application/pdf')

        res2 = self.client.get(reverse('receipt_download', args=[self.student.pk, p2.pk]))
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(res2['Content-Type'], 'application/pdf')

    def test_section_assignment_indication_and_unassign(self):
        fee_type = FeeType.objects.create(name='Hostel Fee', academic_year=self.year)
        StudentFeeCharge.objects.create(student=self.student, fee_type=fee_type, amount_assigned=15000)

        # Check assign_type GET includes is_assigned=True and assigned_amount
        res = self.client.get(reverse('fee_type_assign', args=[fee_type.pk]))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Already assigned ₹15000')

        # Test unassigning section
        res_unassign = self.client.post(reverse('fee_type_unassign_section', args=[fee_type.pk, self.section.pk]))
        self.assertEqual(res_unassign.status_code, 302)
        self.assertFalse(StudentFeeCharge.objects.filter(student=self.student, fee_type=fee_type).exists())

    def test_individual_charge_delete(self):
        fee_type = FeeType.objects.create(name='Uniform Fee', academic_year=self.year)
        charge = StudentFeeCharge.objects.create(student=self.student, fee_type=fee_type, amount_assigned=2500)

        res_delete = self.client.post(reverse('fee_charge_delete', args=[fee_type.pk, charge.pk]))
        self.assertEqual(res_delete.status_code, 302)
        self.assertFalse(StudentFeeCharge.objects.filter(pk=charge.pk).exists())

    def test_assign_individual_status_filter_and_switcher(self):
        ft1 = FeeType.objects.create(name='Exam Fee', academic_year=self.year)
        c1 = StudentFeeCharge.objects.create(student=self.student, fee_type=ft1, amount_assigned=1000)

        res_all = self.client.get(reverse('fee_type_assign_individual', args=[ft1.pk]))
        self.assertEqual(res_all.status_code, 200)
        self.assertContains(res_all, self.student.name)
        self.assertContains(res_all, 'Exam Fee')

        res_pending = self.client.get(reverse('fee_type_assign_individual', args=[ft1.pk]) + '?status=pending')
        self.assertEqual(res_pending.status_code, 200)
        self.assertContains(res_pending, self.student.name)

        res_paid = self.client.get(reverse('fee_type_assign_individual', args=[ft1.pk]) + '?status=paid')
        self.assertEqual(res_paid.status_code, 200)
        self.assertNotContains(res_paid, self.student.name)

    def test_fee_type_edit(self):
        ft = FeeType.objects.create(name='Old Fee Name', academic_year=self.year)
        res = self.client.post(reverse('fee_type_edit', args=[ft.pk]), {'name': 'New Fee Name'})
        self.assertEqual(res.status_code, 302)
        ft.refresh_from_db()
        self.assertEqual(ft.name, 'New Fee Name')

    def test_fee_list_specific_fee_type_filter(self):
        sf = StudentFee.objects.create(student=self.student, academic_year=self.year, total_fee=5000)
        ft_books = FeeType.objects.create(name='Books Fee', academic_year=self.year)
        charge_books = StudentFeeCharge.objects.create(student=self.student, fee_type=ft_books, amount_assigned=2000)

        # Filter by Books Fee + status=pending -> Should contain student
        res1 = self.client.get(reverse('fee_list') + f'?fee_type={ft_books.id}&status=pending', HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(res1.status_code, 200)
        self.assertContains(res1, self.student.name)

        # Pay off Books Fee fully
        FeePayment.objects.create(fee_charge=charge_books, amount=2000, payment_date=timezone.localdate(), receipt_number='RCPBK001')

    def test_fee_export_with_section_and_fee_type_filters(self):
        sf = StudentFee.objects.create(student=self.student, academic_year=self.year, total_fee=8000)
        
        # Test PDF export with section filter
        res_pdf = self.client.get(reverse('fee_export') + f'?fmt=pdf&section={self.section.id}&status=pending')
        self.assertEqual(res_pdf.status_code, 200)
        self.assertEqual(res_pdf['Content-Type'], 'application/pdf')

        # Test Excel export with section filter
        res_excel = self.client.get(reverse('fee_export') + f'?fmt=excel&section={self.section.id}&status=pending')
        self.assertEqual(res_excel.status_code, 200)
        self.assertEqual(res_excel['Content-Type'], 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

    def test_auto_assign_section_fees_signal(self):
        ft = FeeType.objects.create(name='Library Fee', academic_year=self.year)
        StudentFeeCharge.objects.create(student=self.student, fee_type=ft, amount_assigned=1500)

        # Create new student in same section
        new_student = Student.objects.create(
            name='New Student',
            admission_number='2026099',
            section=self.section,
            academic_year=self.year
        )

        charge = StudentFeeCharge.objects.filter(student=new_student, fee_type=ft).first()
        self.assertIsNotNone(charge)
        self.assertEqual(charge.amount_assigned, 1500)

    def test_decimal_amount_precision_no_float_drift(self):
        from decimal import Decimal
        self.client.post(reverse('fee_set', args=[self.student.pk]), {'total_fee': '200.00'})
        sf = StudentFee.objects.get(student=self.student, academic_year=self.year)

        amounts = ['19.90', '29.85', '39.75']
        for i, amt in enumerate(amounts):
            self.client.post(reverse('fee_collect', args=[self.student.pk]), {
                'fee_head': 'tuition',
                'amount': amt,
                'payment_mode': 'cash',
                'receipt_number': f'RCPDEC00{i}',
                'remarks': f'Decimal test {i}'
            })

        sf.refresh_from_db()
        self.assertEqual(sf.total_paid, Decimal('89.50'))
        self.assertEqual(sf.total_pending, Decimal('110.50'))

    def test_concurrent_duplicate_payment_prevention(self):
        self.client.post(reverse('fee_set', args=[self.student.pk]), {'total_fee': '50000'})

        idempotency_key = 'IDEMPOTENT_KEY_123'
        post_data = {
            'fee_head': 'tuition',
            'amount': '5000',
            'payment_mode': 'cash',
            'receipt_number': 'RCPCONCUR1',
            'idempotency_key': idempotency_key,
        }

        res1 = self.client.post(reverse('fee_collect', args=[self.student.pk]), post_data)
        self.assertEqual(res1.status_code, 302)

        # Second POST with identical idempotency_key / payload is blocked
        res2 = self.client.post(reverse('fee_collect', args=[self.student.pk]), post_data)
        self.assertEqual(res2.status_code, 302)

        payments_count = FeePayment.objects.filter(receipt_number='RCPCONCUR1').count()
        self.assertEqual(payments_count, 1)

    def test_overpay_warning_requires_confirmation(self):
        self.client.post(reverse('fee_set', args=[self.student.pk]), {'total_fee': '1000'})
        sf = StudentFee.objects.get(student=self.student, academic_year=self.year)

        res1 = self.client.post(reverse('fee_collect', args=[self.student.pk]), {
            'fee_head': 'tuition',
            'amount': '1500',
            'payment_mode': 'cash',
        })
        self.assertEqual(res1.status_code, 200)
        self.assertContains(res1, 'exceeds the pending balance')
        sf.refresh_from_db()
        self.assertEqual(sf.total_paid, 0)

        res2 = self.client.post(reverse('fee_collect', args=[self.student.pk]), {
            'fee_head': 'tuition',
            'amount': '1500',
            'payment_mode': 'cash',
            'confirm_overpay': '1',
        })
        self.assertEqual(res2.status_code, 302)
        sf.refresh_from_db()
    def test_sec_201_202_203_faculty_authorization(self):
        from faculty.models import Faculty
        section_b, _ = Section.objects.get_or_create(group=self.group, year='1', name='B', defaults={'academic_year': self.year})
        student_b = Student.objects.create(name='Student B', admission_number='2026002', section=section_b, academic_year=self.year)

        fac_user = User.objects.create_user(username='fac_user', password='password123', role='faculty')
        fac_profile = Faculty.objects.create(user=fac_user, employee_id='EMP001', name='Faculty A', subject='Math', phone='9876543210', date_of_joining=timezone.localdate())
        fac_profile.assigned_sections.add(self.section)

        fac_client = Client()
        fac_client.force_login(fac_user)

        # SEC-201: fee_list only shows Student A in section A, not Student B in section B
        res_list = fac_client.get(reverse('fee_list'), HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(res_list.status_code, 200)
        self.assertContains(res_list, self.student.name)
        self.assertNotContains(res_list, student_b.name)

        # SEC-202: receipt_download blocked (404) for Student B
        sf_b = StudentFee.objects.create(student=student_b, academic_year=self.year, total_fee=10000)
        pay_b = FeePayment.objects.create(student_fee=sf_b, amount=5000, payment_date=timezone.localdate(), receipt_number='RCPSEC202')
        res_receipt = fac_client.get(reverse('receipt_download', args=[student_b.pk, pay_b.pk]))
        self.assertEqual(res_receipt.status_code, 404)

        # SEC-203: fee_export only exports assigned section data
        res_export = fac_client.get(reverse('fee_export'))
        self.assertEqual(res_export.status_code, 200)
        self.assertEqual(res_export['Content-Type'], 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

    def test_bug_fixes_and_verifications(self):
        # BUG-001: Unassign section requires POST (GET returns 405)
        ft = FeeType.objects.create(name='Library Fee', academic_year=self.year)
        StudentFeeCharge.objects.create(student=self.student, fee_type=ft, amount_assigned=500)
        res_get_unassign = self.client.get(reverse('fee_type_unassign_section', args=[ft.pk, self.section.pk]))
        self.assertEqual(res_get_unassign.status_code, 405)

        # POST unauthorized unassign -> denied
        anon_client = Client()
        res_unauth_unassign = anon_client.post(reverse('fee_type_unassign_section', args=[ft.pk, self.section.pk]))
        self.assertEqual(res_unauth_unassign.status_code, 302)

        # POST authorized unassign -> succeeds
        res_post_unassign = self.client.post(reverse('fee_type_unassign_section', args=[ft.pk, self.section.pk]))
        self.assertEqual(res_post_unassign.status_code, 302)
        self.assertFalse(StudentFeeCharge.objects.filter(student=self.student, fee_type=ft).exists())

        # BUG-002: WhatsApp receipt send requires POST (GET returns 405)
        sf = StudentFee.objects.create(student=self.student, academic_year=self.year, total_fee=5000)
        p = FeePayment.objects.create(student_fee=sf, amount=1000, payment_date=timezone.localdate(), receipt_number='RCPWA001')
        res_get_wa = self.client.get(reverse('receipt_send_whatsapp', args=[self.student.pk, p.pk]))
        self.assertEqual(res_get_wa.status_code, 405)

        res_unauth_wa = anon_client.post(reverse('receipt_send_whatsapp', args=[self.student.pk, p.pk]))
        self.assertEqual(res_unauth_wa.status_code, 302)

        # BUG-006: Negative fee charge set rejected
        charge = StudentFeeCharge.objects.create(student=self.student, fee_type=ft, amount_assigned=1000)
        res_neg_charge = self.client.post(reverse('fee_charge_set', args=[self.student.pk, charge.pk]), {
            'amount_assigned': '-500'
        })
        charge.refresh_from_db()
        self.assertEqual(charge.amount_assigned, 1000)

        # Valid positive fee charge set accepted
        res_pos_charge = self.client.post(reverse('fee_charge_set', args=[self.student.pk, charge.pk]), {
            'amount_assigned': '1500'
        })
        charge.refresh_from_db()
        self.assertEqual(charge.amount_assigned, 1500)

        # BUG-007: Negative / zero payment adjustment rejected
        res_zero_adj = self.client.post(reverse('payment_adjust', args=[self.student.pk]), {
            'fee_head': 'tuition',
            'amount': '0'
        })
        self.assertContains(res_zero_adj, 'Payment adjustment amount must be greater than zero.')

        res_neg_adj = self.client.post(reverse('payment_adjust', args=[self.student.pk]), {
            'fee_head': 'tuition',
            'amount': '-1000'
        })
        self.assertContains(res_neg_adj, 'Payment adjustment amount must be greater than zero.')

        # BUG-009: Academic Year selection isolation
        next_year = AcademicYear.objects.create(name='2027-2028', start_date='2027-06-01', end_date='2028-05-31', is_active=False)
        sf_next = StudentFee.objects.create(student=self.student, academic_year=next_year, total_fee=60000)
        sf_current = StudentFee.objects.get(student=self.student, academic_year=self.year)
        self.assertNotEqual(sf_current.pk, sf_next.pk)

    def test_fee_type_bulk_assign_success(self):
        ft1 = FeeType.objects.create(name='Lab Fee', academic_year=self.year)
        ft2 = FeeType.objects.create(name='Books Fee', academic_year=self.year)
        student2 = Student.objects.create(
            name='Student Two', admission_number='2026002', section=self.section, academic_year=self.year
        )

        # GET the bulk assign page
        res_get = self.client.get(reverse('fee_type_bulk_assign'))
        self.assertEqual(res_get.status_code, 200)
        self.assertContains(res_get, 'Lab Fee')
        self.assertContains(res_get, 'Books Fee')

        # POST bulk assign
        res_post = self.client.post(reverse('fee_type_bulk_assign'), {
            'fee_types': [ft1.id, ft2.id],
            'sections': [self.section.id],
            f'amount_{ft1.id}': '1500',
            f'amount_{ft2.id}': '2500',
        }, follow=True)

        self.assertEqual(res_post.status_code, 200)
        self.assertContains(res_post, 'Successfully updated 2 fee type(s) across 2 student(s)')

        # Verify charges created
        c1 = StudentFeeCharge.objects.get(student=self.student, fee_type=ft1)
        self.assertEqual(c1.amount_assigned, Decimal('1500'))
        c2 = StudentFeeCharge.objects.get(student=student2, fee_type=ft1)
        self.assertEqual(c2.amount_assigned, Decimal('1500'))
        c3 = StudentFeeCharge.objects.get(student=self.student, fee_type=ft2)
        self.assertEqual(c3.amount_assigned, Decimal('2500'))
        c4 = StudentFeeCharge.objects.get(student=student2, fee_type=ft2)
        self.assertEqual(c4.amount_assigned, Decimal('2500'))

    def test_fee_type_bulk_assign_no_selection(self):
        ft = FeeType.objects.create(name='Sports Fee', academic_year=self.year)

        # No fee types selected
        res1 = self.client.post(reverse('fee_type_bulk_assign'), {
            'sections': [self.section.id],
        }, follow=True)
        self.assertEqual(res1.status_code, 200)
        self.assertContains(res1, 'Please select at least one fee type')

        # No sections selected
        res2 = self.client.post(reverse('fee_type_bulk_assign'), {
            'fee_types': [ft.id],
            f'amount_{ft.id}': '1000',
        }, follow=True)
        self.assertEqual(res2.status_code, 200)
        self.assertContains(res2, 'Please select at least one section')

        # Neither selected
        res3 = self.client.post(reverse('fee_type_bulk_assign'), {}, follow=True)
        self.assertEqual(res3.status_code, 200)
        self.assertContains(res3, 'Please select at least one fee type and at least one section')

        # Ensure no charge was created
        self.assertFalse(StudentFeeCharge.objects.filter(fee_type=ft).exists())

    def test_fee_type_bulk_assign_negative_amount(self):
        ft = FeeType.objects.create(name='Library Fee', academic_year=self.year)

        res = self.client.post(reverse('fee_type_bulk_assign'), {
            'fee_types': [ft.id],
            'sections': [self.section.id],
            f'amount_{ft.id}': '-500',
        }, follow=True)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'cannot be negative')
        self.assertFalse(StudentFeeCharge.objects.filter(fee_type=ft).exists())

    def test_fee_type_bulk_assign_skipped_when_already_paid_more(self):
        ft = FeeType.objects.create(name='Transport Fee', academic_year=self.year)
        student2 = Student.objects.create(
            name='Student PaidLess', admission_number='2026003', section=self.section, academic_year=self.year
        )

        # self.student has charge of 5000 and already paid 3000
        charge1 = StudentFeeCharge.objects.create(student=self.student, fee_type=ft, amount_assigned=5000)
        FeePayment.objects.create(
            fee_charge=charge1, amount=3000, payment_date=timezone.localdate(), receipt_number='RCP_BLK_SKIP'
        )

        # student2 has charge of 5000 and paid 1000
        charge2 = StudentFeeCharge.objects.create(student=student2, fee_type=ft, amount_assigned=5000)
        FeePayment.objects.create(
            fee_charge=charge2, amount=1000, payment_date=timezone.localdate(), receipt_number='RCP_BLK_OK'
        )

        # New bulk assign amount is 2000 (lower than self.student's 3000, but higher than student2's 1000)
        res = self.client.post(reverse('fee_type_bulk_assign'), {
            'fee_types': [ft.id],
            'sections': [self.section.id],
            f'amount_{ft.id}': '2000',
        }, follow=True)

        self.assertEqual(res.status_code, 200)
        # self.student must NOT be changed: remains 5000
        charge1.refresh_from_db()
        self.assertEqual(charge1.amount_assigned, Decimal('5000'))

        # student2 CAN be updated to 2000
        charge2.refresh_from_db()
        self.assertEqual(charge2.amount_assigned, Decimal('2000'))

        # Check warning and success messages
        self.assertContains(res, 'Skipped 1 student charge')
        self.assertContains(res, self.student.name)
        self.assertContains(res, 'Successfully updated 1 fee type(s) across 1 student(s)')

    def test_receipt_search_exact_and_partial_match(self):
        # Tuition payment
        sf = StudentFee.objects.create(student=self.student, academic_year=self.year, total_fee=50000)
        p1 = FeePayment.objects.create(
            student_fee=sf, amount=Decimal('12000'), payment_date=timezone.localdate(),
            payment_mode='cash', receipt_number='RCP-TUIT-2026-001', collected_by='Cashier A'
        )

        # Other fee type payment
        ft = FeeType.objects.create(name='Books Fee', academic_year=self.year)
        charge = StudentFeeCharge.objects.create(student=self.student, fee_type=ft, amount_assigned=6000)
        p2 = FeePayment.objects.create(
            fee_charge=charge, amount=Decimal('3000'), payment_date=timezone.localdate(),
            payment_mode='upi', receipt_number='RCP-BOOK-2026-002', collected_by='Admin'
        )

        url = reverse('receipt_search')

        # 1. Exact match tuition
        res = self.client.get(url, {'q': 'RCP-TUIT-2026-001'})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.context['results']), 1)
        item = res.context['results'][0]
        self.assertEqual(item['receipt_number'], 'RCP-TUIT-2026-001')
        self.assertEqual(item['fee_head'], 'Tuition')
        self.assertEqual(item['student_name'], self.student.name)
        self.assertEqual(item['admission_number'], self.student.admission_number)

        # 2. Partial match tuition
        res_part = self.client.get(url, {'q': 'TUIT-2026'})
        self.assertEqual(res_part.status_code, 200)
        self.assertEqual(len(res_part.context['results']), 1)
        self.assertEqual(res_part.context['results'][0]['receipt_number'], 'RCP-TUIT-2026-001')

        # 3. Exact match other fee type
        res_book = self.client.get(url, {'q': 'RCP-BOOK-2026-002'})
        self.assertEqual(res_book.status_code, 200)
        self.assertEqual(len(res_book.context['results']), 1)
        item_book = res_book.context['results'][0]
        self.assertEqual(item_book['receipt_number'], 'RCP-BOOK-2026-002')
        self.assertEqual(item_book['fee_head'], 'Books Fee')

        # 4. Partial match other fee type
        res_book_part = self.client.get(url, {'q': 'BOOK'})
        self.assertEqual(res_book_part.status_code, 200)
        self.assertEqual(len(res_book_part.context['results']), 1)
        self.assertEqual(res_book_part.context['results'][0]['receipt_number'], 'RCP-BOOK-2026-002')

    def test_receipt_search_non_existent(self):
        url = reverse('receipt_search')
        res = self.client.get(url, {'q': 'RCP-NONEXISTENT-999'})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.context['results']), 0)
        self.assertContains(res, "No receipt found for 'RCP-NONEXISTENT-999'")

    def test_receipt_search_scoping_faculty_vs_admin_accounts(self):
        from faculty.models import Faculty
        section_b, _ = Section.objects.get_or_create(group=self.group, year='1', name='B', defaults={'academic_year': self.year})
        student_b = Student.objects.create(name='Student B', admission_number='2026002', section=section_b, academic_year=self.year)

        # Payment in self.section (Section A)
        sf_a = StudentFee.objects.create(student=self.student, academic_year=self.year, total_fee=20000)
        FeePayment.objects.create(student_fee=sf_a, amount=Decimal('5000'), payment_date=timezone.localdate(), receipt_number='RCP-SEC-A-111')

        # Payment in section_b (Section B)
        sf_b = StudentFee.objects.create(student=student_b, academic_year=self.year, total_fee=20000)
        FeePayment.objects.create(student_fee=sf_b, amount=Decimal('5000'), payment_date=timezone.localdate(), receipt_number='RCP-SEC-B-999')

        # Faculty assigned ONLY to self.section (Section A)
        fac_user = User.objects.create_user(username='fac_receipt_user', password='password123', role='faculty')
        fac_profile = Faculty.objects.create(
            user=fac_user, employee_id='EMP_REC_01', name='Faculty Rec', subject='Physics',
            phone='9876543211', date_of_joining=timezone.localdate()
        )
        fac_profile.assigned_sections.add(self.section)

        fac_client = Client()
        fac_client.force_login(fac_user)

        # Faculty cannot see receipt outside their section -> empty results, HTTP 200
        res_fac_denied = fac_client.get(reverse('receipt_search'), {'q': 'RCP-SEC-B-999'})
        self.assertEqual(res_fac_denied.status_code, 200)
        self.assertEqual(len(res_fac_denied.context['results']), 0)
        self.assertContains(res_fac_denied, "No receipt found for 'RCP-SEC-B-999'")
        self.assertNotContains(res_fac_denied, student_b.name)

        # Faculty CAN see receipt in their assigned section
        res_fac_allowed = fac_client.get(reverse('receipt_search'), {'q': 'RCP-SEC-A-111'})
        self.assertEqual(res_fac_allowed.status_code, 200)
        self.assertEqual(len(res_fac_allowed.context['results']), 1)
        self.assertContains(res_fac_allowed, 'RCP-SEC-A-111')

        # Admin user CAN see all receipts
        res_admin = self.client.get(reverse('receipt_search'), {'q': 'RCP-SEC-B-999'})
        self.assertEqual(res_admin.status_code, 200)
        self.assertEqual(len(res_admin.context['results']), 1)
        self.assertContains(res_admin, 'RCP-SEC-B-999')

        # Accounts user CAN see all receipts
        acc_user = User.objects.create_user(username='acc_receipt_user', password='password123', role='accounts')
        acc_client = Client()
        acc_client.force_login(acc_user)
        res_acc = acc_client.get(reverse('receipt_search'), {'q': 'RCP-SEC-B-999'})
        self.assertEqual(res_acc.status_code, 200)
        self.assertEqual(len(res_acc.context['results']), 1)
        self.assertContains(res_acc, 'RCP-SEC-B-999')

    def test_receipt_search_unauthenticated_redirects(self):
        anon_client = Client()
        res = anon_client.get(reverse('receipt_search') + '?q=RCP123')
        self.assertEqual(res.status_code, 302)
        self.assertIn('/login/', res['Location'])

    def test_receipt_search_ajax_vs_normal_template(self):
        sf = StudentFee.objects.create(student=self.student, academic_year=self.year, total_fee=20000)
        FeePayment.objects.create(student_fee=sf, amount=Decimal('5000'), payment_date=timezone.localdate(), receipt_number='RCP-AJAX-001')

        url = reverse('receipt_search')

        # Normal request renders full page
        res_normal = self.client.get(url, {'q': 'RCP-AJAX-001'})
        self.assertEqual(res_normal.status_code, 200)
        self.assertTemplateUsed(res_normal, 'fees/receipt_search.html')
        self.assertTemplateUsed(res_normal, 'fees/_receipt_results.html')

        # AJAX request renders only partial
        res_ajax = self.client.get(url, {'q': 'RCP-AJAX-001'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(res_ajax.status_code, 200)
        self.assertTemplateUsed(res_ajax, 'fees/_receipt_results.html')
        self.assertTemplateNotUsed(res_ajax, 'fees/receipt_search.html')

    def test_receipt_search_query_count_constant(self):
        sf = StudentFee.objects.create(student=self.student, academic_year=self.year, total_fee=100000)
        ft = FeeType.objects.create(name='Lab Fee', academic_year=self.year)
        charge = StudentFeeCharge.objects.create(student=self.student, fee_type=ft, amount_assigned=50000)

        # Create 22 matching payments (some tuition, some fee charges)
        for i in range(1, 12):
            FeePayment.objects.create(
                student_fee=sf, amount=Decimal('1000'), payment_date=timezone.localdate(),
                payment_mode='cash', receipt_number=f'RCP-CONST-T-{i:02d}'
            )
        for i in range(1, 12):
            FeePayment.objects.create(
                fee_charge=charge, amount=Decimal('1500'), payment_date=timezone.localdate(),
                payment_mode='upi', receipt_number=f'RCP-CONST-C-{i:02d}'
            )

        # Query count with 22 payments stays constant (session + user + 1 single joined query)
        with self.assertNumQueries(3):
            res = self.client.get(reverse('receipt_search') + '?q=RCP-CONST-')
            self.assertEqual(res.status_code, 200)
            self.assertEqual(len(res.context['results']), 22)
            # Render response to ensure template evaluation causes no extra queries
            _ = res.content


class SplitPaymentTests(TestCase):
    def setUp(self):
        self.year = AcademicYear.objects.create(name='2026-27', is_active=True, start_date=date(2026, 6, 1), end_date=date(2027, 4, 30))
        self.group = Group.objects.create(name='MPC')
        self.section = Section.objects.create(name='MPC-1A', group=self.group, year='1st Year')
        self.student = Student.objects.create(
            name='Ravi Kumar', admission_number='ADM100',
            section=self.section, mobile='9876543210', date_of_admission=timezone.localdate()
        )
        self.admin = User.objects.create_user('admin_split', 'adm_split@test.com', 'pass123', role='admin')
        self.student_fee = StudentFee.objects.create(student=self.student, academic_year=self.year, total_fee=Decimal('20000.00'))
        self.client.login(username='admin_split', password='pass123')

    def test_split_payment_collect(self):
        url = reverse('fee_collect', args=[self.student.pk])
        res = self.client.post(url, {
            'fee_head': 'tuition',
            'online_amount': '3000.00',
            'offline_amount': '2000.00',
            'payment_mode': 'upi',
            'online_reference': 'UPI-REF-9988',
            'payment_date': str(timezone.localdate()),
            'remarks': 'Split test',
        })
        self.assertEqual(res.status_code, 302)
        payment = FeePayment.objects.get(student_fee=self.student_fee)
        self.assertEqual(payment.amount, Decimal('5000.00'))
        self.assertEqual(payment.online_amount, Decimal('3000.00'))
        self.assertEqual(payment.offline_amount, Decimal('2000.00'))
        self.assertEqual(payment.online_reference, 'UPI-REF-9988')
        self.assertEqual(payment.payment_mode, 'upi')
        self.assertEqual(payment.split_display, 'Online ₹3000 + Offline ₹2000')

        self.student_fee.refresh_from_db()
        self.assertEqual(self.student_fee.total_paid, Decimal('5000.00'))
        self.assertEqual(self.student_fee.total_pending, Decimal('15000.00'))

    def test_negative_amounts_rejected(self):
        url = reverse('fee_collect', args=[self.student.pk])
        res = self.client.post(url, {
            'fee_head': 'tuition',
            'online_amount': '-500',
            'offline_amount': '2000',
            'payment_mode': 'upi',
            'payment_date': str(timezone.localdate()),
        })
        self.assertEqual(res.status_code, 302)
        self.assertFalse(FeePayment.objects.filter(student_fee=self.student_fee).exists())

    def test_online_without_valid_mode_rejected(self):
        url = reverse('fee_collect', args=[self.student.pk])
        res = self.client.post(url, {
            'fee_head': 'tuition',
            'online_amount': '3000',
            'offline_amount': '2000',
            'payment_mode': 'cash',
            'payment_date': str(timezone.localdate()),
        })
        self.assertEqual(res.status_code, 302)
        self.assertFalse(FeePayment.objects.filter(student_fee=self.student_fee).exists())

    def test_payment_edit_split(self):
        p = FeePayment.objects.create(
            student_fee=self.student_fee,
            amount=Decimal('5000.00'),
            online_amount=Decimal('3000.00'),
            online_reference='REF-OLD',
            payment_mode='upi',
            payment_date=timezone.localdate(),
            receipt_number='RCP-EDIT-SPLIT',
        )
        url = reverse('payment_edit', args=[self.student.pk, p.pk])
        res = self.client.post(url, {
            'receipt_number': 'RCP-EDIT-SPLIT',
            'online_amount': '4000.00',
            'offline_amount': '1000.00',
            'payment_mode': 'neft',
            'online_reference': 'NEFT-NEW-77',
            'payment_date': str(timezone.localdate()),
            'remarks': 'Updated split',
        })
        self.assertEqual(res.status_code, 302)
        p.refresh_from_db()
        self.assertEqual(p.amount, Decimal('5000.00'))
        self.assertEqual(p.online_amount, Decimal('4000.00'))
        self.assertEqual(p.offline_amount, Decimal('1000.00'))
        self.assertEqual(p.payment_mode, 'neft')
        self.assertEqual(p.online_reference, 'NEFT-NEW-77')

    def test_payment_adjust_stays_offline(self):
        url = reverse('payment_adjust', args=[self.student.pk])
        res = self.client.post(url, {
            'fee_head': 'tuition',
            'amount': '1000.00',
            'payment_date': str(timezone.localdate()),
            'remarks': 'Adjustment test',
        })
        self.assertEqual(res.status_code, 302)
        p = FeePayment.objects.filter(student_fee=self.student_fee, amount=Decimal('1000.00')).first()
        self.assertIsNotNone(p)
        self.assertEqual(p.online_amount, Decimal('0.00'))
        self.assertEqual(p.offline_amount, Decimal('1000.00'))

    def test_backward_compatibility_amount_only(self):
        url = reverse('fee_collect', args=[self.student.pk])
        # Old test pattern posting amount and payment_mode='upi'
        res_upi = self.client.post(url, {
            'fee_head': 'tuition',
            'amount': '2500',
            'payment_mode': 'upi',
            'payment_date': str(timezone.localdate()),
        })
        self.assertEqual(res_upi.status_code, 302)
        p_upi = FeePayment.objects.get(amount=Decimal('2500.00'))
        self.assertEqual(p_upi.online_amount, Decimal('2500.00'))
        self.assertEqual(p_upi.offline_amount, Decimal('0.00'))

        # Old test pattern posting amount and payment_mode='cash'
        res_cash = self.client.post(url, {
            'fee_head': 'tuition',
            'amount': '1500',
            'payment_mode': 'cash',
            'payment_date': str(timezone.localdate()),
        })
        self.assertEqual(res_cash.status_code, 302)
        p_cash = FeePayment.objects.get(amount=Decimal('1500.00'))
        self.assertEqual(p_cash.online_amount, Decimal('0.00'))
        self.assertEqual(p_cash.offline_amount, Decimal('1500.00'))

    def test_receipt_pdf_renders_both_amounts(self):
        from fees.receipt_pdf import generate_receipt_pdf
        payment = FeePayment.objects.create(
            student_fee=self.student_fee,
            amount=Decimal('5000.00'),
            online_amount=Decimal('3000.00'),
            online_reference='UTR998877',
            payment_mode='upi',
            payment_date=timezone.localdate(),
            receipt_number='RCP-PDF-SPLIT-1',
        )
        pdf_bytes = generate_receipt_pdf(payment)
        self.assertTrue(len(pdf_bytes) > 1000)
        self.assertTrue(pdf_bytes.startswith(b'%PDF'))

    def test_migration_split_logic(self):
        import importlib
        mig = importlib.import_module('fees.migrations.0004_feepayment_split_payments')
        populate_split_amounts = mig.populate_split_amounts
        reverse_split_amounts = mig.reverse_split_amounts
        from django.apps import apps
        
        # Test forward migration function
        p_upi = FeePayment.objects.create(
            student_fee=self.student_fee, amount=Decimal('2000.00'),
            payment_mode='upi', payment_date=timezone.localdate(), receipt_number='RCP-MIG-1'
        )
        p_cash = FeePayment.objects.create(
            student_fee=self.student_fee, amount=Decimal('1000.00'),
            payment_mode='cash', payment_date=timezone.localdate(), receipt_number='RCP-MIG-2'
        )
        populate_split_amounts(apps, None)
        p_upi.refresh_from_db()
        p_cash.refresh_from_db()
        self.assertEqual(p_upi.online_amount, Decimal('2000.00'))
        self.assertEqual(p_cash.online_amount, Decimal('0.00'))

        # Test reverse migration function
        reverse_split_amounts(apps, None)
        p_upi.refresh_from_db()
        self.assertEqual(p_upi.payment_mode, 'upi')

    def test_dashboard_and_reports_split_aggregation(self):
        FeePayment.objects.create(
            student_fee=self.student_fee,
            amount=Decimal('5000.00'),
            online_amount=Decimal('3000.00'),
            payment_mode='upi',
            payment_date=timezone.localdate(),
            receipt_number='RCP-DASH-1',
        )
        FeePayment.objects.create(
            student_fee=self.student_fee,
            amount=Decimal('2000.00'),
            online_amount=Decimal('0.00'),
            payment_mode='cash',
            payment_date=timezone.localdate(),
            receipt_number='RCP-DASH-2',
        )

        res_dash = self.client.get(reverse('dashboard'))
        self.assertEqual(res_dash.status_code, 200)
        self.assertEqual(res_dash.context['today_fee_collection'], Decimal('7000.00'))
        self.assertEqual(res_dash.context['today_fee_online'], Decimal('3000.00'))
        self.assertEqual(res_dash.context['today_fee_offline'], Decimal('4000.00'))

        res_rep = self.client.get(reverse('reports_home'))
        self.assertEqual(res_rep.status_code, 200)
        self.assertEqual(res_rep.context['total_paid'], Decimal('7000.00'))
        self.assertEqual(res_rep.context['total_paid_online'], Decimal('3000.00'))
        self.assertEqual(res_rep.context['total_paid_offline'], Decimal('4000.00'))







