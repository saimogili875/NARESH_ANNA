from decimal import Decimal, InvalidOperation
from django.shortcuts import render, redirect, get_object_or_404
from django.conf import settings
from django.http import HttpResponse
from django.contrib import messages
from django.db.models import Q, Sum
from django.utils import timezone
import uuid
from .models import StudentFee, FeePayment, FeeType, StudentFeeCharge
from .receipt_pdf import generate_receipt_pdf, save_receipt_pdf
from students.models import Student
from accounts.models import AcademicYear
from accounts.decorators import admin_accounts_required, all_roles_required
from accounts.utils import _get_faculty_sections
from whatsapp.services import send_whatsapp_media
from django.views.decorators.http import require_POST
from datetime import datetime, date as Date

def parse_flexible_date(date_str, fallback=None):
    if not date_str:
        return fallback or timezone.localdate()
    date_str = str(date_str).strip()
    formats = ['%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%Y/%m/%d', '%d.%m.%Y']
    for fmt in formats:
        try:
            return datetime.strptime(date_str, fmt).date()
        except ValueError:
            pass
    try:
        return Date.fromisoformat(date_str)
    except ValueError:
        return fallback or timezone.localdate()

def _get_scoped_student(user, pk):
    """Scope student lookup: Admin/Accounts see all students; faculty see only their assigned sections."""
    if user.is_superuser or getattr(user, 'role', None) in ['admin', 'accounts']:
        base_qs = Student.objects.all()
    else:
        allowed_sections = _get_faculty_sections(user)
        base_qs = Student.objects.filter(section__in=allowed_sections)
    student = base_qs.filter(admission_number=str(pk)).first()
    if not student:
        student = get_object_or_404(base_qs, pk=pk)
    return student

@admin_accounts_required
def fee_type_manage(request):
    active_years = AcademicYear.objects.filter(is_active=True)
    active_year = active_years.first()
    if not active_year:
        messages.error(request, "No active academic year found.")
        return redirect('fee_list')

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        ay_id = request.POST.get('academic_year')
        target_year = AcademicYear.objects.filter(pk=ay_id).first() if ay_id else active_year

        if name and target_year:
            fee_type, created = FeeType.objects.get_or_create(name=name, academic_year=target_year)
            if created:
                messages.success(request, f"Fee type '{name}' created for {target_year}. You can now assign it to sections.")
            else:
                messages.warning(request, f"Fee type '{name}' already exists for {target_year}.")
        return redirect('fee_type_manage')

    ay_filter = request.GET.get('academic_year', '')
    if ay_filter:
        fee_types = FeeType.objects.filter(academic_year_id=ay_filter).order_by('-created_at')
    else:
        fee_types = FeeType.objects.all().order_by('-created_at')
    
    # Calculate stats per fee type
    for ft in fee_types:
        charges = StudentFeeCharge.objects.filter(fee_type=ft).prefetch_related('payments')
        ft.total_assigned = sum(c.amount_assigned for c in charges)
        ft.total_paid = sum(c.total_paid for c in charges)
        ft.total_pending = ft.total_assigned - ft.total_paid

    # Calculate overall Tuition Fee stats
    if ay_filter:
        tuition_fees = StudentFee.objects.filter(academic_year_id=ay_filter).prefetch_related('payments')
    else:
        tuition_fees = StudentFee.objects.all().prefetch_related('payments')
    tuition_stats = {
        'name': 'Tuition Fee (Core Fee)',
        'total_assigned': sum(sf.total_fee for sf in tuition_fees),
        'total_paid': sum(sf.total_paid for sf in tuition_fees),
        'total_pending': sum(sf.total_pending for sf in tuition_fees),
    }

    return render(request, 'fees/manage_types.html', {
        'active_year': active_year,
        'active_years': active_years,
        'fee_types': fee_types,
        'tuition_stats': tuition_stats,
        'ay_filter': ay_filter,
    })


@admin_accounts_required
def fee_type_bulk_assign(request):
    active_year = AcademicYear.objects.filter(is_active=True).first()
    academic_years = AcademicYear.objects.all().order_by('-start_date')

    ay_id = request.GET.get('academic_year') or request.POST.get('academic_year')
    if ay_id:
        selected_year = AcademicYear.objects.filter(pk=ay_id).first()
    else:
        selected_year = active_year or academic_years.first()

    if not selected_year:
        messages.error(request, "No active academic year found.")
        return redirect('fee_type_manage')

    from accounts.models import Section
    sections = Section.objects.select_related('group').all().order_by('group__name', 'year', 'name')
    fee_types = FeeType.objects.filter(academic_year=selected_year).order_by('name')

    if request.method == 'POST':
        fee_type_ids = request.POST.getlist('fee_types')
        section_ids = request.POST.getlist('sections')

        # 1. Validate selection
        if not fee_type_ids or not section_ids:
            if not fee_type_ids and not section_ids:
                messages.error(request, 'Please select at least one fee type and at least one section.')
            elif not fee_type_ids:
                messages.error(request, 'Please select at least one fee type.')
            else:
                messages.error(request, 'Please select at least one section.')
            return redirect(f"{request.path}?academic_year={selected_year.id}")

        selected_fee_types = list(FeeType.objects.filter(id__in=fee_type_ids, academic_year=selected_year))
        if not selected_fee_types:
            messages.error(request, 'No valid fee types selected.')
            return redirect(f"{request.path}?academic_year={selected_year.id}")

        # 2. Validate amounts: non-negative, valid numbers, every checked fee type has an amount
        fee_type_amounts = {}
        for ft in selected_fee_types:
            amount_str = request.POST.get(f'amount_{ft.id}') or request.POST.get(f'amounts[{ft.id}]') or ''
            amount_str = str(amount_str).strip()
            if not amount_str:
                messages.error(request, f"Please enter an amount for checked fee type '{ft.name}'.")
                return redirect(f"{request.path}?academic_year={selected_year.id}")

            try:
                amt = Decimal(amount_str)
            except (InvalidOperation, TypeError, ValueError):
                messages.error(request, f"Please enter a valid numeric fee amount for '{ft.name}'.")
                return redirect(f"{request.path}?academic_year={selected_year.id}")

            if amt < 0:
                messages.error(request, f"Fee amount for '{ft.name}' cannot be negative.")
                return redirect(f"{request.path}?academic_year={selected_year.id}")

            fee_type_amounts[ft.id] = amt

        students = list(Student.objects.filter(is_active=True, section_id__in=section_ids).select_related('section'))
        if not students:
            messages.warning(request, 'No active students found in the selected sections.')
            return redirect('fee_type_manage')

        from django.db import transaction
        updated_students = set()
        updated_fee_types = set()
        skipped_students = []

        with transaction.atomic():
            charges_map = {
                (c.student_id, c.fee_type_id): c
                for c in StudentFeeCharge.objects.filter(
                    student__in=students, fee_type__in=selected_fee_types
                ).prefetch_related('payments')
            }

            for ft in selected_fee_types:
                new_amt = fee_type_amounts[ft.id]
                for student in students:
                    charge = charges_map.get((student.id, ft.id))
                    if charge:
                        paid = charge.total_paid
                        if new_amt < paid:
                            skipped_students.append(f"{student.name} ({ft.name}: paid ₹{paid:.0f})")
                            continue
                        charge.amount_assigned = new_amt
                        charge.save()
                        updated_students.add(student.id)
                        updated_fee_types.add(ft.id)
                    else:
                        StudentFeeCharge.objects.create(
                            student=student,
                            fee_type=ft,
                            amount_assigned=new_amt,
                        )
                        updated_students.add(student.id)
                        updated_fee_types.add(ft.id)

        if updated_students:
            messages.success(
                request,
                f"Successfully updated {len(updated_fee_types)} fee type(s) across {len(updated_students)} student(s)."
            )
        if skipped_students:
            messages.warning(
                request,
                f"Skipped {len(skipped_students)} student charge(s) where amount already paid exceeds new fee: {', '.join(skipped_students)}."
            )

        return redirect('fee_type_manage')

    return render(request, 'fees/bulk_assign_types.html', {
        'selected_year': selected_year,
        'academic_years': academic_years,
        'fee_types': fee_types,
        'sections': sections,
    })


@admin_accounts_required
def fee_type_edit(request, pk):
    fee_type = get_object_or_404(FeeType, pk=pk)

    if request.method == 'POST':
        new_name = request.POST.get('name', '').strip()
        if new_name:
            exists = FeeType.objects.filter(name__iexact=new_name, academic_year=fee_type.academic_year).exclude(pk=pk).exists()
            if exists:
                messages.error(request, f"A fee type named '{new_name}' already exists for {fee_type.academic_year}.")
            else:
                old_name = fee_type.name
                fee_type.name = new_name
                fee_type.save()
                messages.success(request, f"Fee type '{old_name}' renamed to '{new_name}'.")
        return redirect('fee_type_manage')

    return redirect('fee_type_manage')


@admin_accounts_required
def fee_type_assign(request, pk):
    fee_type = get_object_or_404(FeeType, pk=pk)

    from accounts.models import Section
    sections = list(Section.objects.select_related('group').all().order_by('group__name', 'year', 'name'))

    charges = StudentFeeCharge.objects.filter(fee_type=fee_type, student__is_active=True).select_related('student')
    section_charges = {}
    for c in charges:
        sec_id = c.student.section_id
        if sec_id:
            section_charges.setdefault(sec_id, []).append(c)

    for s in sections:
        c_list = section_charges.get(s.id, [])
        if c_list:
            s.is_assigned = True
            s.assigned_amount = c_list[0].amount_assigned
            s.assigned_count = len(c_list)
        else:
            s.is_assigned = False
            s.assigned_amount = 0
            s.assigned_count = 0

    if request.method == 'POST':
        section_ids = request.POST.getlist('sections')
        amount_str = request.POST.get('amount', '0').strip()
        try:
            amount = Decimal(amount_str)
        except (InvalidOperation, TypeError, ValueError):
            messages.error(request, 'Please enter a valid numeric fee amount.')
            return redirect('fee_type_assign', pk=pk)

        if amount < 0:
            messages.error(request, 'Fee amount cannot be negative.')
            return redirect('fee_type_assign', pk=pk)

        if not section_ids:
            messages.error(request, 'Please select at least one section.')
            return redirect('fee_type_assign', pk=pk)

        students = Student.objects.filter(is_active=True, section_id__in=section_ids)
        updated_count = 0
        from django.db import transaction
        with transaction.atomic():
            for student in students:
                charge, _ = StudentFeeCharge.objects.get_or_create(
                    student=student, 
                    fee_type=fee_type,
                    defaults={'amount_assigned': amount}
                )
                charge.amount_assigned = amount
                charge.save()
                updated_count += 1
        
        messages.success(request, f"Fee '{fee_type.name}' updated to ₹{amount:.0f} for {updated_count} students.")
        return redirect('fee_type_manage')

    return render(request, 'fees/assign_type.html', {
        'fee_type': fee_type,
        'sections': sections,
    })


@require_POST
@admin_accounts_required
def fee_type_unassign_section(request, pk, section_id):
    fee_type = get_object_or_404(FeeType, pk=pk)
    from accounts.models import Section
    section = get_object_or_404(Section, pk=section_id)

    charges = StudentFeeCharge.objects.filter(fee_type=fee_type, student__section=section).prefetch_related('payments')
    paid_charges = [c for c in charges if c.total_paid > 0]

    if paid_charges:
        messages.error(request, f"Cannot unassign '{fee_type.name}' from {section} because payments have already been collected for {len(paid_charges)} student(s).")
    else:
        deleted_count, _ = charges.delete()
        messages.success(request, f"Unassigned '{fee_type.name}' from {section} ({deleted_count} student record(s) removed).")

    from django.utils.http import url_has_allowed_host_and_scheme
    next_url = request.POST.get('next') or request.GET.get('next')
    if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        return redirect(next_url)
    return redirect('fee_type_assign', pk=pk)


@admin_accounts_required
def fee_type_assign_individual(request, pk):
    """Assign a fee type to students with a DIFFERENT hand-typed amount per
    student, instead of one bulk amount for a whole section. Also allows recording
    partial/installment payments directly from this screen."""
    fee_type = get_object_or_404(FeeType, pk=pk)

    from accounts.models import Section

    if request.method == 'POST':
        year_filter = request.POST.get('year_filter', '')
        section_filter = request.POST.get('section_filter', '')
        status_filter = request.POST.get('status_filter', '')
        ids = request.POST.getlist('student_ids')
        updated = 0
        payments_collected = 0

        from django.db import transaction
        with transaction.atomic():
            for sid in ids:
                key = f'amount_{sid}'
                pay_key = f'pay_{sid}'
                raw_amt = request.POST.get(key, '').strip() if key in request.POST else ''
                raw_pay = request.POST.get(pay_key, '').strip() if pay_key in request.POST else ''

                student = Student.objects.filter(pk=sid).first()
                if not student:
                    continue

                if raw_amt != '':
                    try:
                        amount = Decimal(raw_amt)
                        if amount >= 0:
                            charge, _ = StudentFeeCharge.objects.get_or_create(
                                student=student, fee_type=fee_type, defaults={'amount_assigned': amount}
                            )
                            charge.amount_assigned = amount
                            charge.save()
                            updated += 1
                    except (InvalidOperation, TypeError, ValueError):
                        pass

                if raw_pay != '':
                    try:
                        pay_amount = Decimal(raw_pay)
                        if pay_amount > 0:
                            charge, _ = StudentFeeCharge.objects.get_or_create(
                                student=student, fee_type=fee_type, defaults={'amount_assigned': 0}
                            )
                            receipt_number = 'RCP' + str(uuid.uuid4())[:8].upper()
                            FeePayment.objects.create(
                                fee_charge=charge,
                                amount=pay_amount,
                                online_amount=Decimal('0.00'),
                                online_reference='',
                                payment_date=timezone.localdate(),
                                payment_mode='cash',
                                receipt_number=receipt_number,
                                collected_by=request.user.get_full_name() or request.user.username,
                                remarks=f"Payment for {fee_type.name} via Manage Fee",
                            )
                            payments_collected += 1
                    except (InvalidOperation, ValueError, TypeError):
                        pass

        msg = f"'{fee_type.name}' updated for {updated} student(s)."
        if payments_collected > 0:
            msg += f" Recorded {payments_collected} partial payment(s)."
        messages.success(request, msg)
        return redirect(f"/fees/types/{pk}/assign-individual/?year={year_filter}&section={section_filter}&status={status_filter}")

    year_filter = request.GET.get('year', '')
    section_filter = request.GET.get('section', '')
    status_filter = request.GET.get('status', '').lower().strip()

    students = Student.objects.filter(is_active=True).select_related('section__group')
    if year_filter:
        students = students.filter(section__year=year_filter)
    if section_filter:
        students = students.filter(section_id=section_filter)
    students = students.order_by('section__group__name', 'section__year', 'section__name', 'name')

    existing_charges = {
        c.student_id: c
        for c in StudentFeeCharge.objects.filter(fee_type=fee_type).prefetch_related('payments')
    }
    student_rows = [{'student': s, 'charge': existing_charges.get(s.pk)} for s in students]

    if status_filter == 'pending':
        student_rows = [r for r in student_rows if r['charge'] and r['charge'].status.lower() == 'pending']
    elif status_filter == 'partial':
        student_rows = [r for r in student_rows if r['charge'] and r['charge'].status.lower() == 'partial']
    elif status_filter == 'paid':
        student_rows = [r for r in student_rows if r['charge'] and r['charge'].status.lower() == 'paid']

    all_fee_types = FeeType.objects.all().order_by('name')
    sections = Section.objects.select_related('group').all().order_by('group__name', 'year', 'name')

    return render(request, 'fees/assign_type_individual.html', {
        'fee_type': fee_type,
        'all_fee_types': all_fee_types,
        'student_rows': student_rows,
        'sections': sections,
        'year_filter': year_filter,
        'section_filter': section_filter,
        'status_filter': status_filter,
    })


from django.views.decorators.http import require_POST


@admin_accounts_required
@require_POST
def fee_charge_delete(request, pk, charge_id):
    fee_type = get_object_or_404(FeeType, pk=pk)
    charge = get_object_or_404(StudentFeeCharge, pk=charge_id, fee_type=fee_type)

    if charge.total_paid > 0:
        messages.error(request, f"Cannot delete '{fee_type.name}' charge for {charge.student.name} because a payment of ₹{charge.total_paid:,.0f} has already been recorded.")
    else:
        student_name = charge.student.name
        charge.delete()
        messages.success(request, f"Removed '{fee_type.name}' charge for {student_name}.")

    year_filter = request.GET.get('year', '')
    section_filter = request.GET.get('section', '')
    status_filter = request.GET.get('status', '')
    return redirect(f"/fees/types/{pk}/assign-individual/?year={year_filter}&section={section_filter}&status={status_filter}")


@admin_accounts_required
def fee_type_delete(request, pk):
    fee_type = get_object_or_404(FeeType, pk=pk)
    
    if request.method == 'POST':
        name = fee_type.name
        if FeePayment.objects.filter(fee_charge__fee_type=fee_type).exists():
            messages.error(request, f"Cannot delete fee type '{name}' because payments have already been recorded on its charges.")
            return redirect('fee_type_manage')
        fee_type.delete()
        messages.success(request, f"Fee type '{name}' has been completely deleted along with all its records.")
        return redirect('fee_type_manage')
        
    return render(request, 'fees/delete_type_confirm.html', {'fee_type': fee_type})


# NOTE FOR FUTURE: The real long-term fix is to store a denormalized `status` field
# and cached `total_paid`/`total_pending` on StudentFee (updated via a post_save signal
# on FeePayment), so status filtering can happen as a DB .filter(status=...) with real
# pagination instead of a full Python classification loop over every matching student on every request.
@all_roles_required
def fee_list(request):
    q = request.GET.get('q', '')
    status_filter = request.GET.get('status', 'pending').lower().strip()
    fee_type_filter = request.GET.get('fee_type', '').strip()
    section_filter = request.GET.get('section', '').strip()
    active_year = AcademicYear.objects.filter(is_active=True).first()

    allowed_sections = _get_faculty_sections(request.user)
    students = Student.objects.filter(is_active=True, section__in=allowed_sections).select_related('section__group')
    if section_filter:
        students = students.filter(section_id=section_filter)
    if q:
        matching_receipt_students = FeePayment.objects.filter(
            receipt_number__icontains=q
        ).values_list('student_fee__student_id', 'fee_charge__student_id')
        receipt_student_ids = {s_id for pair in matching_receipt_students for s_id in pair if s_id}
        students = students.filter(
            Q(name__icontains=q) | Q(admission_number__icontains=q) | Q(pk__in=receipt_student_ids)
        )
    student_list = list(students)
    student_ids = [s.pk for s in student_list]
    student_year_map = {s.pk: (s.academic_year_id or (active_year.pk if active_year else None)) for s in student_list}
    active_ay_ids = {ay_id for ay_id in student_year_map.values() if ay_id}

    fee_types = list(FeeType.objects.all().order_by('created_at'))

    # 1. Compute summary totals via direct DB aggregates BEFORE per-student loop
    summary = StudentFee.objects.filter(
        student_id__in=student_ids,
        academic_year_id__in=active_ay_ids
    ).aggregate(
        total_fee_sum=Sum('total_fee'),
    )
    paid_summary = FeePayment.objects.filter(
        Q(student_fee__student_id__in=student_ids, student_fee__academic_year_id__in=active_ay_ids) |
        Q(fee_charge__student_id__in=student_ids, fee_charge__fee_type__academic_year_id__in=active_ay_ids)
    ).aggregate(total_paid_sum=Sum('amount'))
    charge_summary = StudentFeeCharge.objects.filter(
        student_id__in=student_ids,
        fee_type__academic_year_id__in=active_ay_ids
    ).aggregate(
        total_assigned_sum=Sum('amount_assigned'),
    )

    total_fees = (summary['total_fee_sum'] or 0) + (charge_summary['total_assigned_sum'] or 0)
    total_collected = paid_summary['total_paid_sum'] or 0
    total_pending = total_fees - total_collected

    from accounts.models import Section
    sections = Section.objects.select_related('group').all().order_by('group__name', 'year', 'name')

    is_ajax = request.headers.get('x-requested-with') == 'XMLHttpRequest'
    if not is_ajax:
        return render(request, 'fees/list.html', {
            'fee_data': [],
            'fee_types': fee_types,
            'sections': sections,
            'q': q,
            'status_filter': status_filter,
            'fee_type_filter': fee_type_filter,
            'section_filter': section_filter,
            'total_fees': total_fees,
            'total_collected': total_collected,
            'total_pending': total_pending,
        })

    fee_data = []

    def classify_status(total_fee_or_assigned, total_paid, total_pending):
        if total_fee_or_assigned <= 0:
            return 'not_started' if total_paid <= 0 else 'partial'
        if total_paid <= 0:
            return 'not_started'
        if total_pending <= 0:
            return 'paid'
        return 'partial'

    if student_ids:
        existing_fees = {}
        for sf in StudentFee.objects.filter(
            student_id__in=student_ids
        ).prefetch_related('payments'):
            target_ay_id = student_year_map.get(sf.student_id)
            if target_ay_id and sf.academic_year_id == target_ay_id:
                existing_fees[sf.student_id] = sf

        missing_ids = [pk for pk in student_ids if pk not in existing_fees]
        if missing_ids:
            missing_students = [s for s in student_list if s.pk in missing_ids]
            StudentFee.objects.bulk_create(
                [StudentFee(student_id=s.pk, academic_year_id=s.academic_year_id or (active_year.pk if active_year else None), total_fee=0) for s in missing_students],
                ignore_conflicts=True,
            )
            for sf in StudentFee.objects.filter(
                student_id__in=missing_ids
            ).prefetch_related('payments'):
                target_ay_id = student_year_map.get(sf.student_id)
                if target_ay_id and sf.academic_year_id == target_ay_id:
                    existing_fees[sf.student_id] = sf

        charges_by_student = {}
        if fee_types:
            for c in StudentFeeCharge.objects.filter(
                student_id__in=student_ids
            ).select_related('fee_type').prefetch_related('payments'):
                charges_by_student.setdefault(c.student_id, {})[c.fee_type_id] = c

        for student in student_list:
            sf = existing_fees.get(student.pk)
            if not sf:
                continue
            sf.student = student

            charges_dict = charges_by_student.get(student.pk, {})
            ordered_charges = [charges_dict.get(ft.id) for ft in fee_types]

            # Compute scoped status
            if fee_type_filter == 'tuition':
                row_status = classify_status(sf.total_fee, sf.total_paid, sf.total_pending)
            elif fee_type_filter.isdigit():
                ft_id = int(fee_type_filter)
                target_charge = charges_dict.get(ft_id)
                if target_charge:
                    row_status = classify_status(target_charge.amount_assigned, target_charge.total_paid, target_charge.total_pending)
                else:
                    row_status = classify_status(0, 0, 0)
            else:
                combined_assigned = sf.total_fee + sum(c.amount_assigned for c in ordered_charges if c)
                combined_paid = sf.total_paid + sum(c.total_paid for c in ordered_charges if c)
                combined_pending = sf.total_pending + sum(c.total_pending for c in ordered_charges if c)
                row_status = classify_status(combined_assigned, combined_paid, combined_pending)

            # Filter against status_filter
            if status_filter == 'not_started' and row_status != 'not_started':
                continue
            elif status_filter == 'pending' and row_status not in ('partial', 'not_started'):
                continue
            elif status_filter == 'partial' and row_status != 'partial':
                continue
            elif status_filter == 'paid' and row_status != 'paid':
                continue

            fee_data.append({
                'student_fee': sf,
                'charges': ordered_charges,
                'overall_status': row_status,
            })

    return render(request, 'fees/_list_table.html', {
        'fee_data': fee_data,
        'fee_types': fee_types,
        'sections': sections,
        'q': q,
        'status_filter': status_filter,
        'fee_type_filter': fee_type_filter,
        'section_filter': section_filter,
        'total_fees': total_fees,
        'total_collected': total_collected,
        'total_pending': total_pending,
    })



@admin_accounts_required
def fee_set(request, pk):
    student = get_object_or_404(Student, pk=pk)
    active_year = student.academic_year or AcademicYear.objects.filter(is_active=True).first()
    student_fee = StudentFee.objects.filter(student=student, academic_year=active_year).first()
    if not student_fee:
        student_fee, _ = StudentFee.objects.get_or_create(
            student=student, academic_year=active_year, defaults={'total_fee': 0}
        )
    if request.method == 'POST':
        raw_fee = request.POST.get('total_fee', '0').strip()
        try:
            val = Decimal(raw_fee) if raw_fee else Decimal('0')
            if val < Decimal('0'):
                messages.error(request, 'Total fee cannot be negative.')
                return render(request, 'fees/set_fee.html', {
                    'student': student, 'student_fee': student_fee, 'active_year': active_year,
                })
            student_fee.total_fee = val
        except (InvalidOperation, TypeError, ValueError):
            messages.error(request, 'Invalid fee amount.')
            return render(request, 'fees/set_fee.html', {
                'student': student, 'student_fee': student_fee, 'active_year': active_year,
            })
        student_fee.save()
        messages.success(request, f'Total fee set to ₹{student_fee.total_fee} for {student.name}.')
        from django.utils.http import url_has_allowed_host_and_scheme
        next_url = request.POST.get('next', '').strip()
        if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
            return redirect(next_url)
        return redirect('fee_detail', pk=pk)
    return render(request, 'fees/set_fee.html', {
        'student': student, 'student_fee': student_fee, 'active_year': active_year,
    })


@admin_accounts_required
def fee_set_bulk(request):
    active_year = AcademicYear.objects.filter(is_active=True).first()
    if not active_year:
        messages.error(request, "No active academic year found.")
        return redirect('fee_list')

    from accounts.models import Section
    sections = Section.objects.select_related('group').all().order_by('group__name', 'year', 'name')

    if request.method == 'POST':
        section_ids = request.POST.getlist('sections')
        amount_str = request.POST.get('amount', '0').strip()
        try:
            amount = Decimal(amount_str)
        except (InvalidOperation, TypeError, ValueError):
            messages.error(request, 'Please enter a valid numeric fee amount.')
            return redirect('fee_set_bulk')

        if amount < 0:
            messages.error(request, 'Fee amount cannot be negative.')
            return redirect('fee_set_bulk')

        if not section_ids:
            messages.error(request, 'Please select at least one section.')
            return redirect('fee_set_bulk')

        students = Student.objects.filter(is_active=True, section_id__in=section_ids)
        updated_count = 0
        from django.db import transaction
        with transaction.atomic():
            for student in students:
                student_ay = student.academic_year or active_year
                student_fee = StudentFee.objects.filter(student=student, academic_year=student_ay).first()
                if not student_fee:
                    student_fee, _ = StudentFee.objects.get_or_create(
                        student=student, 
                        academic_year=student_ay,
                        defaults={'total_fee': amount}
                    )
                student_fee.total_fee = amount
                student_fee.save()
                updated_count += 1
        
        selected_sections = Section.objects.filter(id__in=section_ids).values_list('name', flat=True)
        sections_str = ", ".join(selected_sections)
        messages.success(request, f"Tuition fee ₹{amount} set for {updated_count} students across sections: {sections_str}.")
        return redirect('fee_list')

    return render(request, 'fees/bulk_tuition.html', {
        'sections': sections,
        'active_year': active_year,
    })


@all_roles_required
def fee_detail(request, pk):
    student = _get_scoped_student(request.user, pk)
    active_year = student.academic_year or AcademicYear.objects.filter(is_active=True).first()
    student_fee = StudentFee.objects.filter(student=student, academic_year=active_year).first()
    if not student_fee:
        student_fee, _ = StudentFee.objects.get_or_create(
            student=student, academic_year=active_year, defaults={'total_fee': 0}
        )
    
    # Tuition payments
    tuition_payments = list(student_fee.payments.order_by('-payment_date', '-created_at'))
    
    # Other fee charges and payments
    other_charges = StudentFeeCharge.objects.filter(student=student).select_related('fee_type')
    other_payments = FeePayment.objects.filter(fee_charge__in=other_charges).order_by('-payment_date', '-created_at')

    all_payments = sorted(tuition_payments + list(other_payments), key=lambda p: (p.payment_date, p.created_at), reverse=True)

    return render(request, 'fees/detail.html', {
        'student': student, 'student_fee': student_fee,
        'other_charges': other_charges,
        'payments': all_payments, 'active_year': active_year,
    })


@admin_accounts_required
def fee_collect(request, pk):
    student = get_object_or_404(Student, pk=pk)
    active_year = student.academic_year or AcademicYear.objects.filter(is_active=True).first()
    student_fee = StudentFee.objects.filter(student=student, academic_year=active_year).first()
    if not student_fee:
        student_fee, _ = StudentFee.objects.get_or_create(
            student=student, academic_year=active_year, defaults={'total_fee': 0}
        )
    all_other_charges = StudentFeeCharge.objects.filter(student=student).select_related('fee_type').prefetch_related('payments')
    # Hide fully-paid charges from collect fee context
    unpaid_other_charges = [c for c in all_other_charges if c.total_pending > 0]

    today = timezone.localdate()

    if request.method == 'POST':
        fee_head_id = request.POST.get('fee_head', 'tuition')
        idempotency_key = request.POST.get('idempotency_key', '').strip() or uuid.uuid4().hex
        payment_mode = request.POST.get('payment_mode', 'cash')
        online_reference = request.POST.get('online_reference', '').strip()
        remarks = request.POST.get('remarks', '')
        payment_date_str = request.POST.get('payment_date', str(today))
        custom_receipt = request.POST.get('receipt_number', '').strip()

        raw_online = request.POST.get('online_amount', '').strip()
        raw_offline = request.POST.get('offline_amount', '').strip()
        has_split_inputs = ('online_amount' in request.POST) or ('offline_amount' in request.POST)

        if has_split_inputs:
            try:
                online_amount = Decimal(raw_online) if raw_online else Decimal('0.00')
            except (InvalidOperation, TypeError, ValueError):
                messages.error(request, 'Invalid online amount.')
                return redirect('fee_collect', pk=pk)
            try:
                offline_amount = Decimal(raw_offline) if raw_offline else Decimal('0.00')
            except (InvalidOperation, TypeError, ValueError):
                messages.error(request, 'Invalid offline amount.')
                return redirect('fee_collect', pk=pk)

            if online_amount < Decimal('0') or offline_amount < Decimal('0'):
                messages.error(request, 'Amounts cannot be negative.')
                return redirect('fee_collect', pk=pk)

            amount = online_amount + offline_amount
        else:
            raw_amount = request.POST.get('amount', '0').strip()
            try:
                amount = Decimal(raw_amount) if raw_amount else Decimal('0')
            except (InvalidOperation, TypeError, ValueError):
                amount = Decimal('0')
            if payment_mode in ('upi', 'neft'):
                online_amount = amount if amount > 0 else Decimal('0.00')
                offline_amount = Decimal('0.00')
            else:
                online_amount = Decimal('0.00')
                offline_amount = amount if amount > 0 else Decimal('0.00')

        if amount <= 0:
            messages.error(request, 'Amount must be greater than 0.')
            return redirect('fee_collect', pk=pk)

        if online_amount > 0 and payment_mode not in ('upi', 'neft'):
            messages.error(request, 'Please select an online payment mode (UPI or NEFT/RTGS) for online amount.')
            return redirect('fee_collect', pk=pk)

        payment_date = parse_flexible_date(payment_date_str, fallback=today)

        if custom_receipt:
            if FeePayment.objects.filter(receipt_number=custom_receipt).exists():
                messages.error(request, f'Receipt number {custom_receipt} already exists.')
                return redirect('fee_collect', pk=pk)
            receipt_number = custom_receipt
        else:
            receipt_number = 'RCP' + str(uuid.uuid4())[:8].upper()

        target_student_fee = None
        target_fee_charge = None

        if fee_head_id == 'tuition':
            if student_fee.total_fee == 0:
                messages.warning(request, f'Please set total tuition fee for {student.name} first.')
                return redirect('fee_set', pk=pk)
            target_student_fee = student_fee
        else:
            target_fee_charge = get_object_or_404(StudentFeeCharge, pk=fee_head_id, student=student)

        target_pending = Decimal('0')
        if target_student_fee:
            target_pending = target_student_fee.total_pending
        elif target_fee_charge:
            target_pending = target_fee_charge.total_pending

        confirm_overpay = request.POST.get('confirm_overpay', '').strip()
        if amount > target_pending and confirm_overpay != '1':
            messages.warning(request, f'This payment of ₹{amount} exceeds the pending balance of ₹{target_pending}. Please confirm to proceed as an advance payment.')
            return render(request, 'fees/collect.html', {
                'student': student, 'student_fee': student_fee,
                'other_charges': unpaid_other_charges,
                'active_year': active_year, 'payment_modes': FeePayment.PAYMENT_MODES,
                'today': today, 'idempotency_key': idempotency_key,
                'overpay_warning': True,
                'preset_amount': amount,
                'preset_online_amount': online_amount,
                'preset_offline_amount': offline_amount,
                'preset_online_reference': online_reference,
                'preset_payment_mode': payment_mode,
                'preset_fee_head': fee_head_id,
            })

        from django.db import transaction, IntegrityError

        try:
            with transaction.atomic():
                # Lock target StudentFee or StudentFeeCharge row first before duplicate check
                if target_student_fee:
                    target_student_fee = StudentFee.objects.select_for_update().get(pk=target_student_fee.pk)
                elif target_fee_charge:
                    target_fee_charge = StudentFeeCharge.objects.select_for_update().get(pk=target_fee_charge.pk)

                # Double-submit protection: reject identical submission within 5 seconds + idempotency check
                recent_window = timezone.now() - timezone.timedelta(seconds=5)
                recent_duplicate = FeePayment.objects.filter(
                    amount=amount,
                    online_amount=online_amount,
                    created_at__gte=recent_window,
                )
                if target_student_fee:
                    recent_duplicate = recent_duplicate.filter(student_fee=target_student_fee)
                elif target_fee_charge:
                    recent_duplicate = recent_duplicate.filter(fee_charge=target_fee_charge)

                if (idempotency_key and FeePayment.objects.filter(idempotency_key=idempotency_key).exists()) or recent_duplicate.exists():
                    messages.warning(request, 'A payment with identical amount and fee head was just processed. Duplicate submission prevented.')
                    return redirect('fee_detail', pk=pk)

                FeePayment.objects.create(
                    student_fee=target_student_fee,
                    fee_charge=target_fee_charge,
                    amount=amount,
                    online_amount=online_amount,
                    online_reference=online_reference if online_amount > 0 else '',
                    payment_date=payment_date,
                    payment_mode=payment_mode,
                    receipt_number=receipt_number,
                    collected_by=request.user.get_full_name() or request.user.username,
                    remarks=remarks,
                    idempotency_key=idempotency_key,
                )
        except IntegrityError:
            messages.warning(request, 'A payment with identical amount and fee head was just processed. Duplicate submission prevented.')
            return redirect('fee_detail', pk=pk)

        messages.success(request, f'₹{amount} collected! Receipt: {receipt_number}')

        from django.utils.http import url_has_allowed_host_and_scheme
        next_url = request.POST.get('next', '').strip()
        if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
            return redirect(next_url)
        return redirect('fee_detail', pk=pk)


    idempotency_key = uuid.uuid4().hex
    return render(request, 'fees/collect.html', {
        'student': student, 'student_fee': student_fee,
        'other_charges': unpaid_other_charges,
        'active_year': active_year, 'payment_modes': FeePayment.PAYMENT_MODES,
        'today': today, 'idempotency_key': idempotency_key,
    })


@admin_accounts_required
def payment_edit(request, pk, payment_id):
    student = _get_scoped_student(request.user, pk)
    payment = get_object_or_404(FeePayment, pk=payment_id)

    if not (payment.student_fee and payment.student_fee.student == student) and not (payment.fee_charge and payment.fee_charge.student == student):
        messages.error(request, 'Payment record does not belong to this student.')
        return redirect('fee_detail', pk=pk)

    if request.method == 'POST':
        payment_mode = request.POST.get('payment_mode', payment.payment_mode)
        online_reference = request.POST.get('online_reference', '').strip()
        payment_date_str = request.POST.get('payment_date', '')
        remarks = request.POST.get('remarks', '')

        new_receipt_number = request.POST.get('receipt_number', '').strip()
        if new_receipt_number and new_receipt_number != payment.receipt_number:
            if FeePayment.objects.filter(receipt_number=new_receipt_number).exclude(pk=payment.pk).exists():
                messages.error(request, f'Receipt number "{new_receipt_number}" is already used by another payment.')
                return redirect('payment_edit', pk=pk, payment_id=payment_id)
            payment.receipt_number = new_receipt_number

        raw_online = request.POST.get('online_amount', '').strip()
        raw_offline = request.POST.get('offline_amount', '').strip()
        has_split_inputs = ('online_amount' in request.POST) or ('offline_amount' in request.POST)

        if has_split_inputs:
            try:
                online_amount = Decimal(raw_online) if raw_online else Decimal('0.00')
            except (InvalidOperation, TypeError, ValueError):
                messages.error(request, 'Invalid online amount.')
                return redirect('payment_edit', pk=pk, payment_id=payment_id)
            try:
                offline_amount = Decimal(raw_offline) if raw_offline else Decimal('0.00')
            except (InvalidOperation, TypeError, ValueError):
                messages.error(request, 'Invalid offline amount.')
                return redirect('payment_edit', pk=pk, payment_id=payment_id)

            if online_amount < Decimal('0') or offline_amount < Decimal('0'):
                messages.error(request, 'Amounts cannot be negative.')
                return redirect('payment_edit', pk=pk, payment_id=payment_id)

            amount = online_amount + offline_amount
        else:
            raw_amount = request.POST.get('amount', '').strip()
            try:
                amount = Decimal(raw_amount)
            except (InvalidOperation, TypeError, ValueError):
                messages.error(request, 'Invalid amount value.')
                return redirect('payment_edit', pk=pk, payment_id=payment_id)
            if payment_mode in ('upi', 'neft'):
                online_amount = amount if amount > 0 else Decimal('0.00')
                offline_amount = Decimal('0.00')
            else:
                online_amount = Decimal('0.00')
                offline_amount = amount if amount > 0 else Decimal('0.00')

        if amount <= 0:
            messages.error(request, 'Payment amount must be greater than zero.')
            return redirect('payment_edit', pk=pk, payment_id=payment_id)

        if online_amount > 0 and payment_mode not in ('upi', 'neft'):
            messages.error(request, 'Please select an online payment mode (UPI or NEFT/RTGS) for online amount.')
            return redirect('payment_edit', pk=pk, payment_id=payment_id)

        target_pending = Decimal('0')
        if payment.student_fee:
            target_pending = payment.student_fee.total_pending + payment.amount
        elif payment.fee_charge:
            target_pending = payment.fee_charge.total_pending + payment.amount

        confirm_overpay = request.POST.get('confirm_overpay', '').strip()
        if amount > target_pending and confirm_overpay != '1':
            messages.warning(request, f'This payment amount ₹{amount} exceeds the pending balance of ₹{target_pending}. Please confirm to proceed as an advance payment.')
            return render(request, 'fees/payment_edit.html', {
                'student': student, 'payment': payment,
                'payment_modes': FeePayment.PAYMENT_MODES,
                'overpay_warning': True,
                'preset_amount': amount,
                'preset_online_amount': online_amount,
                'preset_offline_amount': offline_amount,
                'preset_online_reference': online_reference,
                'preset_payment_mode': payment_mode,
            })

        payment.amount = amount
        payment.online_amount = online_amount
        payment.online_reference = online_reference if online_amount > 0 else ''

        if payment_date_str:
            payment.payment_date = parse_flexible_date(payment_date_str, fallback=payment.payment_date)

        payment.payment_mode = payment_mode
        payment.remarks = remarks
        payment.save()

        messages.success(request, f'Payment receipt #{payment.receipt_number} updated successfully.')
        return redirect('fee_detail', pk=pk)

    return render(request, 'fees/payment_edit.html', {
        'student': student,
        'payment': payment,
        'payment_modes': FeePayment.PAYMENT_MODES,
    })


@admin_accounts_required
def payment_delete(request, pk, payment_id):
    student = _get_scoped_student(request.user, pk)
    payment = get_object_or_404(FeePayment, pk=payment_id)

    if not (payment.student_fee and payment.student_fee.student == student) and not (payment.fee_charge and payment.fee_charge.student == student):
        messages.error(request, 'Payment record does not belong to this student.')
        return redirect('fee_detail', pk=pk)

    if request.method == 'POST':
        receipt_no = payment.receipt_number
        amount = payment.amount
        payment.delete()
        messages.success(request, f'Payment receipt #{receipt_no} (₹{amount}) deleted successfully.')
        return redirect('fee_detail', pk=pk)

    return render(request, 'fees/payment_delete_confirm.html', {
        'student': student,
        'payment': payment,
    })


@admin_accounts_required
def fee_charge_set(request, pk, charge_id):
    student = get_object_or_404(Student, pk=pk)
    charge = get_object_or_404(StudentFeeCharge, pk=charge_id, student=student)

    if request.method == 'POST':
        raw_amount = request.POST.get('amount_assigned', '0').strip()
        try:
            val = Decimal(raw_amount)
            if val < Decimal('0'):
                messages.error(request, "Fee amount cannot be negative.")
                return render(request, 'fees/set_charge.html', {
                    'student': student, 'charge': charge,
                })
            charge.amount_assigned = val
        except (InvalidOperation, TypeError, ValueError):
            messages.error(request, "Invalid fee amount format.")
            return render(request, 'fees/set_charge.html', {
                'student': student, 'charge': charge,
            })
        charge.save()
        messages.success(request, f"Assigned fee for {charge.fee_type.name} set to ₹{charge.amount_assigned} for {student.name}.")
        return redirect('fee_detail', pk=pk)

    return render(request, 'fees/set_charge.html', {
        'student': student,
        'charge': charge,
    })


@admin_accounts_required
def payment_adjust(request, pk):
    student = get_object_or_404(Student, pk=pk)
    active_year = student.academic_year or AcademicYear.objects.filter(is_active=True).first()
    student_fee = StudentFee.objects.filter(student=student, academic_year=active_year).first()
    if not student_fee:
        student_fee, _ = StudentFee.objects.get_or_create(
            student=student, academic_year=active_year, defaults={'total_fee': 0}
        )
    other_charges = StudentFeeCharge.objects.filter(student=student).select_related('fee_type')

    if request.method == 'POST':
        fee_head_id = request.POST.get('fee_head', 'tuition')
        raw_amount = request.POST.get('amount', '0').strip()
        try:
            amount = Decimal(raw_amount)
            if amount <= Decimal('0'):
                messages.error(request, "Payment adjustment amount must be greater than zero.")
                return render(request, 'fees/payment_adjust.html', {
                    'student': student, 'student_fee': student_fee, 'other_charges': other_charges,
                    'active_year': active_year, 'today': timezone.localdate(),
                })
        except (InvalidOperation, TypeError, ValueError):
            messages.error(request, "Invalid payment adjustment amount.")
            return render(request, 'fees/payment_adjust.html', {
                'student': student, 'student_fee': student_fee, 'other_charges': other_charges,
                'active_year': active_year, 'today': timezone.localdate(),
            })

        remarks = request.POST.get('remarks', 'Manual correction by admin').strip()
        if not remarks:
            remarks = 'Manual correction by admin'

        payment_date_str = request.POST.get('payment_date', str(timezone.localdate()))
        payment_date = parse_flexible_date(payment_date_str, fallback=timezone.localdate())

        receipt_number = 'ADJ' + str(uuid.uuid4())[:8].upper()

        target_student_fee = None
        target_fee_charge = None
        if fee_head_id == 'tuition':
            target_student_fee = student_fee
        else:
            target_fee_charge = get_object_or_404(StudentFeeCharge, pk=fee_head_id, student=student)

        idempotency_key = request.POST.get('idempotency_key', '').strip() or uuid.uuid4().hex

        from django.db import transaction, IntegrityError
        try:
            with transaction.atomic():
                # Lock target fee or charge row
                if target_student_fee:
                    target_student_fee = StudentFee.objects.select_for_update().get(pk=target_student_fee.pk)
                elif target_fee_charge:
                    target_fee_charge = StudentFeeCharge.objects.select_for_update().get(pk=target_fee_charge.pk)

                # Double-submit protection: reject identical submission within 5 seconds + idempotency check
                recent_window = timezone.now() - timezone.timedelta(seconds=5)
                recent_duplicate = FeePayment.objects.filter(
                    amount=amount,
                    created_at__gte=recent_window,
                )
                if target_student_fee:
                    recent_duplicate = recent_duplicate.filter(student_fee=target_student_fee)
                elif target_fee_charge:
                    recent_duplicate = recent_duplicate.filter(fee_charge=target_fee_charge)

                if (idempotency_key and FeePayment.objects.filter(idempotency_key=idempotency_key).exists()) or recent_duplicate.exists():
                    messages.warning(request, 'A payment adjustment with identical amount and fee head was just processed. Duplicate submission prevented.')
                    return redirect('fee_detail', pk=pk)

                FeePayment.objects.create(
                    student_fee=target_student_fee,
                    fee_charge=target_fee_charge,
                    amount=amount,
                    online_amount=Decimal('0.00'),
                    online_reference='',
                    payment_date=payment_date,
                    payment_mode='cash',
                    receipt_number=receipt_number,
                    collected_by=request.user.get_full_name() or request.user.username,
                    remarks=remarks,
                    idempotency_key=idempotency_key,
                )
        except IntegrityError:
            messages.warning(request, 'A payment adjustment with identical amount and fee head was just processed. Duplicate submission prevented.')
            return redirect('fee_detail', pk=pk)

        messages.success(request, f'Fee adjustment of ₹{amount} saved! Receipt: {receipt_number}')
        return redirect('fee_detail', pk=pk)

    idempotency_key = uuid.uuid4().hex
    return render(request, 'fees/payment_adjust.html', {
        'student': student,
        'student_fee': student_fee,
        'other_charges': other_charges,
        'active_year': active_year,
        'today': timezone.localdate(),
        'idempotency_key': idempotency_key,
    })


@all_roles_required
def receipt_download(request, pk, payment_id):
    """Generate and download/view the fee receipt PDF for a payment."""
    student = _get_scoped_student(request.user, pk)
    payment = get_object_or_404(FeePayment, pk=payment_id)
    if not (payment.student_fee and payment.student_fee.student == student) and not (payment.fee_charge and payment.fee_charge.student == student):
        return HttpResponse("Unauthorized", status=401)

    from django.utils.text import get_valid_filename
    safe_receipt = get_valid_filename(payment.receipt_number or str(payment.id))
    pdf_bytes = generate_receipt_pdf(payment)
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="receipt_{safe_receipt}.pdf"'
    return response


@require_POST
@admin_accounts_required
def receipt_send_whatsapp(request, pk, payment_id):
    """Generate the fee receipt PDF, upload it, and send it to the student's
    registered mobile number via WhatsApp."""
    student = _get_scoped_student(request.user, pk)
    payment = get_object_or_404(FeePayment, pk=payment_id)
    if not (payment.student_fee and payment.student_fee.student == student) and not (payment.fee_charge and payment.fee_charge.student == student):
        return HttpResponse("Unauthorized", status=401)

    if not student.mobile:
        messages.error(request, f'{student.name} has no mobile number on file.')
        return redirect('fee_detail', pk=pk)

    try:
        relative_path, _ = save_receipt_pdf(payment)
    except Exception as e:
        messages.error(request, f'Could not generate/save receipt: {e}')
        return redirect('fee_detail', pk=pk)

    from django.core.files.storage import default_storage
    media_url = default_storage.url(relative_path)
    if not media_url.startswith(('http://', 'https://')):
        media_url = f"{settings.SITE_BASE_URL.rstrip('/')}{media_url}"

    parent_name = (student.father_name or student.mother_name or 'Parent').strip() or 'Parent'
    caption = (
        f"Hi {parent_name}, this is the fee receipt for {student.name} "
        f"(Receipt No: {payment.receipt_number}, Amount: Rs. {payment.amount}) "
        f"(Online ₹{payment.online_amount:,.0f}, Offline ₹{payment.offline_amount:,.0f}). "
        f"- Sri NRI Junior College"
    )

    result = send_whatsapp_media(
        to_number=student.mobile,
        media_url=media_url,
        caption=caption,
    )

    if result.get('success'):
        messages.success(request, f'Receipt sent to {student.name} ({student.mobile}) via WhatsApp.')
    else:
        messages.error(request, f'Failed to send WhatsApp message: {result.get("error")}')

    return redirect('fee_detail', pk=pk)


@all_roles_required
def fee_export(request):
    """Export fees filtered by section and year to PDF or Excel.
    Columns: Name, Section, Year, Total, Paid, Pending, Parent Phone
    """
    from accounts.models import Section
    section_id = request.GET.get('section', '')
    year_filter = request.GET.get('year', '')
    fmt = request.GET.get('fmt', 'excel')
    active_year = AcademicYear.objects.filter(is_active=True).first()

    allowed_sections = _get_faculty_sections(request.user)
    students = Student.objects.filter(is_active=True, section__in=allowed_sections).select_related('section__group')
    if section_id:
        students = students.filter(section_id=section_id)
    if year_filter:
        students = students.filter(section__year=year_filter)

    student_list = list(students)
    student_ids = [s.pk for s in student_list]
    student_year_map = {s.pk: (s.academic_year_id or (active_year.pk if active_year else None)) for s in student_list}

    fees_by_student = {}
    for sf in StudentFee.objects.filter(
        student_id__in=student_ids
    ).prefetch_related('payments'):
        target_ay_id = student_year_map.get(sf.student_id)
        if target_ay_id and sf.academic_year_id == target_ay_id:
            fees_by_student[sf.student_id] = sf

    charges_by_student = {}
    for c in StudentFeeCharge.objects.filter(
        student_id__in=student_ids
    ).select_related('fee_type').prefetch_related('payments'):
        charges_by_student.setdefault(c.student_id, []).append(c)

    fee_rows = []
    for student in student_list:
        sf = fees_by_student.get(student.pk)
        tuition_total = sf.total_fee if sf else Decimal('0.00')
        tuition_paid = Decimal(str(sf.total_paid)) if sf else Decimal('0.00')
        tuition_pending = sf.total_pending if sf else Decimal('0.00')

        charges = charges_by_student.get(student.pk, [])
        charges_total = sum((c.amount_assigned for c in charges), Decimal('0.00'))
        charges_paid = sum((Decimal(str(c.total_paid)) for c in charges), Decimal('0.00'))
        charges_pending = sum((c.total_pending for c in charges), Decimal('0.00'))

        combined_total = float(tuition_total + charges_total)
        combined_paid = float(tuition_paid + charges_paid)
        combined_pending = float(tuition_pending + charges_pending)

        fee_rows.append({
            'name':    student.name,
            'section': str(student.section) if student.section else '—',
            'year':    student.section.get_year_display() if student.section else '—',
            'total':   combined_total,
            'paid':    combined_paid,
            'pending': combined_pending,
            'phone':   student.mobile or '—',
        })

    section_name = 'All Sections'
    if section_id:
        sec_obj = Section.objects.filter(pk=section_id).select_related('group').first()
        if sec_obj:
            section_name = str(sec_obj)

    year_label = 'All Years'
    if year_filter == '1':
        year_label = '1st Year'
    elif year_filter == '2':
        year_label = '2nd Year'

    if fmt == 'pdf':
        return _fee_export_pdf(fee_rows, active_year, section_name=section_name, year_label=year_label)
    return _fee_export_excel(fee_rows, active_year, section_name=section_name, year_label=year_label)


def _fee_export_excel(fee_rows, active_year, section_name='All Sections', year_label='All Years'):
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Fee Report"

    BLUE   = PatternFill("solid", fgColor="1A47A8")
    GREEN  = PatternFill("solid", fgColor="DCFCE7")
    RED    = PatternFill("solid", fgColor="FEE2E2")
    LGREY  = PatternFill("solid", fgColor="EAF1FB")
    YELLOW = PatternFill("solid", fgColor="FEF08A")
    thin   = Border(left=Side(style='thin'), right=Side(style='thin'),
                    top=Side(style='thin'), bottom=Side(style='thin'))

    # Title
    ws.merge_cells('A1:H1')
    ws['A1'] = f"Sri NRI Junior College — Fee Report ({active_year})"
    ws['A1'].font = Font(bold=True, size=13, color="1A47A8")
    ws['A1'].alignment = Alignment(horizontal='center')

    # Applied Filter Scope
    ws.merge_cells('A2:H2')
    ws['A2'] = f"Section: {section_name} | Year: {year_label}"
    ws['A2'].font = Font(italic=True, size=10, color="555555")
    ws['A2'].alignment = Alignment(horizontal='center')

    # TOTAL Row directly under title/scope (Row 3)
    tot_assigned = sum(x['total'] for x in fee_rows)
    tot_paid     = sum(x['paid'] for x in fee_rows)
    tot_pending  = sum(x['pending'] for x in fee_rows)

    ws.cell(3, 1, 'TOTAL').alignment = Alignment(horizontal='center')
    ws.cell(3, 2, f"{len(fee_rows)} Students").alignment = Alignment(horizontal='left')
    ws.cell(3, 5, tot_assigned).alignment = Alignment(horizontal='center')
    ws.cell(3, 6, tot_paid).alignment = Alignment(horizontal='center')
    ws.cell(3, 7, tot_pending).alignment = Alignment(horizontal='center')

    for col in range(1, 9):
        c = ws.cell(3, col)
        c.fill = YELLOW
        c.font = Font(bold=True)
        c.border = thin

    # Column Headers (Row 4)
    headers = ['S.No', 'Student Name', 'Section', 'Year', 'Total Fee', 'Paid', 'Pending', 'Parent Phone']
    col_widths = [6, 30, 20, 10, 14, 14, 14, 18]
    for i, (h, w) in enumerate(zip(headers, col_widths), 1):
        c = ws.cell(4, i, h)
        c.fill = BLUE
        c.font = Font(bold=True, color="FFFFFF")
        c.alignment = Alignment(horizontal='center')
        c.border = thin
        ws.column_dimensions[c.column_letter].width = w

    # Data Rows (Row 5 onwards)
    for idx, row in enumerate(fee_rows, 1):
        r = idx + 4
        bg = LGREY if idx % 2 == 0 else PatternFill("solid", fgColor="FFFFFF")
        vals = [idx, row['name'], row['section'], row['year'],
                row['total'], row['paid'], row['pending'], row['phone']]
        for col, val in enumerate(vals, 1):
            c = ws.cell(r, col, val)
            c.border = thin
            c.alignment = Alignment(horizontal='center' if col != 2 else 'left')
            if col == 6:   c.fill = GREEN
            elif col == 7: c.fill = RED
            else:          c.fill = bg

    from django.http import HttpResponse
    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = 'attachment; filename=fee_report.xlsx'
    wb.save(response)
    return response


def _fee_export_pdf(fee_rows, active_year, section_name='All Sections', year_label='All Years'):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import ParagraphStyle
    from django.http import HttpResponse
    import io

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4,
                            leftMargin=12*mm, rightMargin=12*mm,
                            topMargin=12*mm, bottomMargin=12*mm)
    DARK_BLUE = colors.HexColor("#1A47A8")
    GREEN     = colors.HexColor("#DCFCE7")
    RED       = colors.HexColor("#FEE2E2")
    LGREY     = colors.HexColor("#EAF1FB")
    YELLOW    = colors.HexColor("#FEF08A")

    story = []
    story.append(Paragraph(
        f"Sri NRI Junior College — Fee Report ({active_year})",
        ParagraphStyle('t', fontSize=13, fontName='Helvetica-Bold',
                       textColor=DARK_BLUE, alignment=1, spaceAfter=2)
    ))
    story.append(Paragraph(
        f"Section: {section_name} | Year: {year_label}",
        ParagraphStyle('sub', fontSize=9, fontName='Helvetica-Oblique',
                       textColor=colors.HexColor("#4B5563"), alignment=1, spaceAfter=8)
    ))

    tot_assigned = sum(x['total'] for x in fee_rows)
    tot_paid     = sum(x['paid'] for x in fee_rows)
    tot_pending  = sum(x['pending'] for x in fee_rows)

    headers = ['#', 'Name', 'Section', 'Yr', 'Total', 'Paid', 'Pending', 'Phone']
    totals_row = ['TOTAL', f"{len(fee_rows)} Students", '', '',
                  f"₹{tot_assigned:,.0f}", f"₹{tot_paid:,.0f}",
                  f"₹{tot_pending:,.0f}", '']

    data = [headers, totals_row]
    for i, row in enumerate(fee_rows, 1):
        data.append([
            str(i), row['name'], row['section'], row['year'],
            f"₹{row['total']:,.0f}", f"₹{row['paid']:,.0f}",
            f"₹{row['pending']:,.0f}", row['phone'],
        ])

    col_w = [8*mm, 45*mm, 28*mm, 12*mm, 22*mm, 22*mm, 22*mm, 28*mm]
    t = Table(data, colWidths=col_w, repeatRows=1)
    n = len(fee_rows)
    style = [
        ('BACKGROUND', (0,0), (-1,0), DARK_BLUE),
        ('TEXTCOLOR',  (0,0), (-1,0), colors.white),
        ('FONTNAME',   (0,0), (-1,0), 'Helvetica-Bold'),
        ('FONTSIZE',   (0,0), (-1,-1), 7.5),
        ('BACKGROUND', (0,1), (-1,1), YELLOW),
        ('FONTNAME',   (0,1), (-1,1), 'Helvetica-Bold'),
        ('ROWBACKGROUNDS', (0,2), (-1,n+1), [colors.white, LGREY]),
        ('BACKGROUND', (5,2), (5,n+1), GREEN),
        ('BACKGROUND', (6,2), (6,n+1), RED),
        ('ALIGN',      (0,0), (-1,-1), 'CENTER'),
        ('ALIGN',      (1,0), (1,-1), 'LEFT'),
        ('GRID',       (0,0), (-1,-1), 0.3, colors.HexColor("#D1D5DB")),
        ('TOPPADDING', (0,0), (-1,-1), 4),
        ('BOTTOMPADDING', (0,0), (-1,-1), 4),
    ]
    t.setStyle(TableStyle(style))
    story.append(t)
    doc.build(story)
    buf.seek(0)
    response = HttpResponse(buf, content_type='application/pdf')
    response['Content-Disposition'] = 'attachment; filename=fee_report.pdf'
    return response


@all_roles_required
def fee_classifier(request):
    """
    Dedicated Fee Classifier View:
    Filter students by Academic Year, Year/Course, Group, Section,
    and find students whose fee paid percentage is STRICTLY LESS THAN (<) a specified threshold.
    """
    from accounts.models import Group, Section
    academic_years = AcademicYear.objects.all().order_by('-start_date')
    active_year = AcademicYear.objects.filter(is_active=True).first()

    groups = Group.objects.all().order_by('name')
    allowed_sections = _get_faculty_sections(request.user)
    sections = allowed_sections.select_related('group', 'academic_year')

    ay_id = request.GET.get('academic_year', '')
    year_val = request.GET.get('year', '')
    group_id = request.GET.get('group', '')
    section_id = request.GET.get('section', '')
    threshold_raw = request.GET.get('threshold', '70').strip()

    submitted = request.GET.get('search') == '1'
    error_msg = None
    threshold = None

    if submitted:
        try:
            threshold = float(threshold_raw)
            if threshold < 0 or threshold > 100:
                error_msg = 'Threshold percentage must be a number between 0 and 100.'
        except ValueError:
            error_msg = 'Please enter a valid numeric threshold percentage.'

    results = []
    criteria_summary = None

    if submitted and not error_msg:
        students = Student.objects.filter(is_active=True, section__in=allowed_sections).select_related('section__group', 'academic_year')


        if ay_id and ay_id.isdigit():
            students = students.filter(academic_year_id=int(ay_id))
        if year_val in ['1', '2']:
            students = students.filter(section__year=year_val)
        if group_id and group_id.isdigit():
            students = students.filter(section__group_id=int(group_id))
        if section_id and section_id.isdigit():
            students = students.filter(section_id=int(section_id))

        student_list = list(students)
        student_ids = [s.pk for s in student_list]

        if student_ids:
            student_year_map = {s.pk: (s.academic_year_id or (active_year.pk if active_year else None)) for s in student_list}
            existing_fees = {}
            for sf in StudentFee.objects.filter(student_id__in=student_ids).prefetch_related('payments'):
                target_ay_id = student_year_map.get(sf.student_id)
                if target_ay_id and sf.academic_year_id == target_ay_id:
                    existing_fees[sf.student_id] = sf
            charges_by_student = {}
            for c in StudentFeeCharge.objects.filter(student_id__in=student_ids).prefetch_related('payments'):
                charges_by_student.setdefault(c.student_id, []).append(c)

            for s in student_list:
                sf = existing_fees.get(s.pk)
                tuition_fee = sf.total_fee if sf else 0
                tuition_paid = sf.total_paid if sf else 0

                charges = charges_by_student.get(s.pk, [])
                charges_fee = sum(c.amount_assigned for c in charges)
                charges_paid = sum(c.total_paid for c in charges)

                total_fee = float(tuition_fee + charges_fee)
                total_paid = float(tuition_paid + charges_paid)
                total_due = total_fee - total_paid

                if total_fee > 0:
                    paid_pct = round((total_paid / total_fee) * 100, 2)
                else:
                    paid_pct = 0.0

                # STRICTLY LESS THAN THRESHOLD (<)
                if total_fee > 0 and paid_pct < threshold:
                    results.append({
                        'student': s,
                        'total_fee': total_fee,
                        'total_paid': total_paid,
                        'total_due': total_due,
                        'paid_pct': paid_pct,
                    })

        # Criteria summary
        selected_ay = AcademicYear.objects.filter(pk=ay_id).first() if ay_id.isdigit() else None
        selected_grp = Group.objects.filter(pk=group_id).first() if group_id.isdigit() else None
        selected_sec = Section.objects.filter(pk=section_id).first() if section_id.isdigit() else None

        criteria_summary = {
            'academic_year': selected_ay.name if selected_ay else 'All Academic Years',
            'year': f'{year_val}st/nd Year' if year_val else 'All Years',
            'group': selected_grp.name if selected_grp else 'All Groups',
            'section': str(selected_sec) if selected_sec else 'All Sections',
            'threshold': threshold,
        }

    return render(request, 'fees/classifier.html', {
        'academic_years': academic_years,
        'active_year': active_year,
        'groups': groups,
        'sections': sections,
        'ay_id': ay_id,
        'year_val': year_val,
        'group_id': group_id,
        'section_id': section_id,
        'threshold_raw': threshold_raw,
        'submitted': submitted,
        'error_msg': error_msg,
        'results': results,
        'criteria_summary': criteria_summary,
    })


@all_roles_required
def receipt_search(request):
    """
    Search fee receipts by receipt number.
    Supports live AJAX lookup and full-page results.
    Faculty can only search receipts for students in their assigned sections.
    """
    q = request.GET.get('q', '').strip()
    results = []

    if q:
        user = request.user
        if user.is_superuser or getattr(user, 'role', None) in ['admin', 'accounts']:
            payments_qs = FeePayment.objects.all()
        else:
            allowed_sections = _get_faculty_sections(user)
            payments_qs = FeePayment.objects.filter(
                Q(student_fee__student__section__in=allowed_sections) |
                Q(fee_charge__student__section__in=allowed_sections)
            )

        qs = payments_qs.select_related(
            'student_fee__student__section__group',
            'fee_charge__student__section__group',
            'fee_charge__fee_type',
        ).filter(receipt_number__icontains=q).order_by('-payment_date', '-id')[:25]

        for p in qs:
            student = None
            fee_head = "Tuition"
            if p.student_fee_id and p.student_fee:
                student = p.student_fee.student
                fee_head = "Tuition"
            elif p.fee_charge_id and p.fee_charge:
                student = p.fee_charge.student
                fee_head = p.fee_charge.fee_type.name if p.fee_charge.fee_type else "Fee"

            if not student:
                continue

            results.append({
                'payment': p,
                'receipt_number': p.receipt_number,
                'payment_date': p.payment_date,
                'amount': p.amount,
                'online_amount': p.online_amount,
                'offline_amount': p.offline_amount,
                'online_reference': p.online_reference,
                'split_display': p.split_display,
                'payment_mode': p.payment_mode,
                'collected_by': p.collected_by,
                'fee_head': fee_head,
                'student': student,
                'student_pk': student.pk,
                'student_name': student.name,
                'admission_number': student.admission_number,
                'section': student.section,
            })

    context = {
        'q': q,
        'results': results,
    }

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return render(request, 'fees/_receipt_results.html', context)
    return render(request, 'fees/receipt_search.html', context)

