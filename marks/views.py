from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.http import HttpResponse
from django.conf import settings
from django.db import models, transaction
from .models import Exam, Mark, ExamSubjectMaxMark, ExamCategory, ExamType, GroupCategoryConfig, Subject, MarksEntryLock, MarksWhatsAppSendLog
from students.models import Student
from accounts.models import Section, AcademicYear, Group
from accounts.decorators import all_roles_required, admin_faculty_required, admin_required
from accounts.utils import _get_faculty_sections, _section_allowed
import re

def is_subject_allowed_for_group(subject_name, group_code):
    """
    Returns True if subject_name belongs to group_code (MPC, BIPC, CEC, MEC).
    Languages (English, Sanskrit, Telugu, Hindi, etc.) are always allowed.
    """
    if not group_code:
        return True
    code = str(group_code).upper().strip()
    name = str(subject_name).lower().strip()

    incompatible = {
        'MPC': ['botan', 'boton', 'zool', 'biolog', 'civic', 'econom', 'commerc', 'account'],
        'BIPC': ['math', 'civic', 'econom', 'commerc', 'account'],
        'CEC': ['math', 'physic', 'chemist', 'botan', 'boton', 'zool', 'biolog'],
        'MEC': ['physic', 'chemist', 'botan', 'boton', 'zool', 'biolog', 'civic'],
    }

    banned_keywords = incompatible.get(code, [])
    for kw in banned_keywords:
        if kw in name:
            return False
    return True

def get_exam_year(exam):
    """
    Returns 1 for 1st Year, 2 for 2nd Year, None for Both / Not specified.
    """
    if not exam:
        return None
    if hasattr(exam, 'target_year') and exam.target_year is not None:
        return exam.target_year
    name = (getattr(exam, 'custom_name', '') or '').lower()
    if '[1st year]' in name or '1st year' in name or '[year 1]' in name or '1st yr' in name or 'junior' in name or 'inter 1' in name:
        return 1
    if '[2nd year]' in name or '2nd year' in name or '[year 2]' in name or '2nd yr' in name or 'senior' in name or 'inter 2' in name:
        return 2
    return None

def format_exam_custom_name(raw_name, target_year):
    """
    Apply or strip the [1st Year] / [2nd Year] tag cleanly on custom_name.
    """
    cleaned = re.sub(r'\[(1st|2nd)\s+Year\]\s*', '', raw_name or '', flags=re.IGNORECASE).strip()
    if str(target_year) == '1':
        return f"[1st Year] {cleaned}" if cleaned else "[1st Year]"
    elif str(target_year) == '2':
        return f"[2nd Year] {cleaned}" if cleaned else "[2nd Year]"
    return cleaned

def get_subjects_for_exam(exam):
    """Return the subject list to use for marks entry/report for this exam."""
    if exam and exam.category_id:
        all_subs = list(exam.category.subjects.all())
        if hasattr(exam, 'excluded_subjects'):
            excluded_ids = set(exam.excluded_subjects.values_list('id', flat=True))
            if excluded_ids:
                all_subs = [s for s in all_subs if s.id not in excluded_ids]

        # Group-based safety filter: keep valid subjects or any subject with marks already recorded
        marked_sub_ids = set(Mark.objects.filter(exam=exam).values_list('subject_id', flat=True))
        group_code = getattr(exam.group, 'code', '')

        filtered = []
        for s in all_subs:
            if s.id in marked_sub_ids or is_subject_allowed_for_group(s.name, group_code):
                filtered.append(s)
        return filtered
    return []

def filter_subjects_for_user(request, subjects):
    """Filter subject list based on faculty assigned_subjects if user is faculty."""
    if getattr(request.user, 'role', None) == 'faculty' and not request.user.is_superuser:
        faculty_profile = getattr(request.user, 'faculty_profile', None)
        if faculty_profile:
            assigned_subs = set(faculty_profile.assigned_subjects.all())
            return [s for s in subjects if s in assigned_subs]
        return []
    return subjects

def get_subject_max_marks(exam, subjects):
    """Return {subject: max_marks} for the given exam."""
    saved = {m.subject: m.max_marks for m in exam.subject_max_marks.select_related('subject')}
    return {sub: saved.get(sub, exam.max_marks) for sub in subjects}

def get_section_completion_status(exam, user=None):
    """Return section completion status list for every Section allowed for user under exam.group."""
    subjects = get_subjects_for_exam(exam)
    total_subjects_count = len(subjects)
    exam_year = get_exam_year(exam)
    if user:
        sections_qs = _get_faculty_sections(user)
        if exam.group_id:
            sections_qs = sections_qs.filter(group=exam.group)
        if exam_year:
            sections_qs = sections_qs.filter(year=exam_year)
        sections = list(sections_qs.select_related('group'))
    elif exam.group_id:
        sections_qs = Section.objects.filter(group=exam.group)
        if exam_year:
            sections_qs = sections_qs.filter(year=exam_year)
        sections = list(sections_qs.select_related('group'))
    else:
        sections_qs = Section.objects.all()
        if exam_year:
            sections_qs = sections_qs.filter(year=exam_year)
        sections = list(sections_qs.select_related('group'))

    locks = MarksEntryLock.objects.filter(exam=exam, subject__in=subjects, is_locked=True)
    section_locks_map = {}
    for l in locks:
        section_locks_map.setdefault(l.section_id, set()).add(l.subject_id)

    sent_logs = {log.section_id: log for log in MarksWhatsAppSendLog.objects.filter(exam=exam)}

    result = []
    for sec in sections:
        locked_subs = section_locks_map.get(sec.id, set())
        completed_count = len(locked_subs)
        is_complete = (total_subjects_count > 0 and completed_count == total_subjects_count)
        send_log = sent_logs.get(sec.id)
        is_sent = bool(send_log)

        result.append({
            'section': sec,
            'is_complete': is_complete,
            'completed_subject_count': completed_count,
            'total_subject_count': total_subjects_count,
            'is_sent': is_sent,
            'send_log': send_log,
        })
    return result


@all_roles_required
def exam_list(request):
    section_id = request.GET.get('section', '')
    group_id = request.GET.get('group', '')
    year_val = request.GET.get('year', '')

    all_allowed_sections = _get_faculty_sections(request.user)
    sections = all_allowed_sections
    groups = Group.objects.all().order_by('name')

    selected_section = None
    if section_id and str(section_id).isdigit():
        if not _section_allowed(request.user, section_id):
            messages.error(request, 'You do not have access to that section.')
            return redirect('exam_list')
        selected_section = get_object_or_404(Section, pk=section_id)
        if not group_id and selected_section.group_id:
            group_id = str(selected_section.group_id)
        if not year_val and selected_section.year:
            year_val = str(selected_section.year)

    active_year = AcademicYear.objects.filter(is_active=True).first()
    all_exams = (
        Exam.objects.filter(academic_year=active_year).select_related('group', 'category', 'exam_type').order_by('-date')
        if active_year else []
    )

    if selected_section:
        sec_year = selected_section.year
        section_marked_exam_ids = set(
            Mark.objects.filter(exam__in=all_exams, student__section=selected_section).values_list('exam_id', flat=True)
        )
        all_exams = [
            e for e in all_exams
            if (not e.group_id or e.group_id == selected_section.group_id)
            and (get_exam_year(e) is None or get_exam_year(e) == sec_year or e.id in section_marked_exam_ids)
        ]
    else:
        if group_id and group_id != 'all':
            all_exams = [e for e in all_exams if not e.group_id or str(e.group_id) == str(group_id)]
        if year_val and str(year_val).isdigit():
            y_int = int(year_val)
            year_marked_exam_ids = set(
                Mark.objects.filter(exam__in=all_exams, student__section__year=y_int).values_list('exam_id', flat=True)
            )
            all_exams = [
                e for e in all_exams
                if get_exam_year(e) is None or get_exam_year(e) == y_int or e.id in year_marked_exam_ids
            ]

    categories_qs = ExamCategory.objects.all()
    exam_boxes = []
    for cat in categories_qs:
        cat_exams = [e for e in all_exams if e.category_id == cat.id]
        exam_boxes.append({
            'key': str(cat.id), 'label': cat.name,
            'bg': cat.bg_color, 'color': cat.text_color, 'icon': cat.icon,
            'exams': cat_exams,
        })
    return render(request, 'marks/exam_list.html', {
        'exams': all_exams,
        'exam_boxes': exam_boxes,
        'active_year': active_year,
        'groups': groups,
        'sections': sections,
        'selected_section': selected_section,
        'section_id': str(section_id),
        'selected_group_id': str(group_id),
        'selected_year': str(year_val),
    })

@all_roles_required
def exam_add(request):
    active_year = AcademicYear.objects.filter(is_active=True).first()
    groups = Group.objects.all().order_by('name')
    exam_types = ExamType.objects.all()
    categories_qs = ExamCategory.objects.all()
    
    cl_data = {str(c.id): c.name for c in categories_qs}
    fc_data = [str(c.id) for c in categories_qs if c.is_fixed_marks]
    
    gco_data = {}
    ss_data = {}
    for config in GroupCategoryConfig.objects.select_related('group', 'category'):
        g_pk = str(config.group.pk)
        c_pk = str(config.category.pk)
        gco_data.setdefault(g_pk, []).append(c_pk)

    for cat in categories_qs.prefetch_related('subjects'):
        all_cat_subs = list(cat.subjects.all())
        for g in groups:
            filtered = [s for s in all_cat_subs if is_subject_allowed_for_group(s.name, g.code)]
            ss_data[f"{cat.id}_{g.pk}"] = [{'id': sub.id, 'name': sub.name} for sub in filtered]
        ss_data[str(cat.id)] = [{'id': sub.id, 'name': sub.name} for sub in all_cat_subs]
        
    exam_types_js = [[str(et.id), et.name] for et in exam_types]

    if request.method == 'POST':
        exam_type_id = request.POST.get('exam_type')
        raw_custom_name = request.POST.get('custom_name', '').strip()
        target_year = request.POST.get('target_year', 'both')
        custom_name = format_exam_custom_name(raw_custom_name, target_year)
        group_id = request.POST.get('group_id')
        category_id = request.POST.get('category')

        if not group_id:
            messages.error(request, 'Please select a Student Group.')
        elif not category_id:
            messages.error(request, 'Please select an Exam Category.')
        else:
            group = get_object_or_404(Group, pk=group_id)
            category = get_object_or_404(ExamCategory, pk=category_id)
            exam_type = get_object_or_404(ExamType, pk=exam_type_id)

            if not GroupCategoryConfig.objects.filter(group=group, category=category).exists():
                messages.error(request, f'Category "{category.name}" is not configured for group "{group.name}".')
            else:
                from datetime import date as Date
                raw_date = request.POST.get('date', '').strip()
                try:
                    exam_date = Date.fromisoformat(raw_date)
                except (ValueError, TypeError):
                    messages.error(request, 'Invalid or missing exam date.')
                    return render(request, 'marks/exam_form.html', {
                        'active_year': active_year, 'exam_types': exam_types,
                        'groups': groups, 'group_category_options': gco_data,
                        'category_labels': cl_data, 'subject_sets': ss_data,
                        'fixed_categories': fc_data, 'exam_types_js': exam_types_js,
                        'default_max_marks': {str(c.id): 100 for c in categories_qs},
                        'fixed_subject_max_marks': {str(c.id): {} for c in categories_qs if c.is_fixed_marks},
                    })

                if Exam.objects.filter(
                    exam_type=exam_type, academic_year=active_year, group=group, category=category, date=exam_date, custom_name=custom_name
                ).exists():
                    messages.error(request, 'An exam with these details already exists.')
                    return render(request, 'marks/exam_form.html', {
                        'active_year': active_year, 'exam_types': exam_types,
                        'groups': groups, 'group_category_options': gco_data,
                        'category_labels': cl_data, 'subject_sets': ss_data,
                        'fixed_categories': fc_data, 'exam_types_js': exam_types_js,
                        'default_max_marks': {str(c.id): 100 for c in categories_qs},
                        'fixed_subject_max_marks': {str(c.id): {} for c in categories_qs if c.is_fixed_marks},
                    })

                all_cat_subs = list(category.subjects.all())
                valid_subs = [s for s in all_cat_subs if is_subject_allowed_for_group(s.name, group.code)]
                other_stream_sub_ids = [str(s.id) for s in all_cat_subs if s not in valid_subs]

                user_excluded_ids = request.POST.getlist('excluded_subjects')
                all_excluded_sub_ids = set(user_excluded_ids + other_stream_sub_ids)

                active_subs = [s for s in valid_subs if str(s.id) not in set(user_excluded_ids)]
                if not active_subs:
                    messages.error(request, f'Category "{category.name}" has no active subjects for group "{group.name}".')
                else:
                    subject_max_inputs = {}
                    if category.is_fixed_marks:
                        overall_max = 100 * len(active_subs)
                    else:
                        for subject in active_subs:
                            val = request.POST.get(f'subject_max_{subject.name}', '').strip()
                            try:
                                subject_max_inputs[subject] = int(val) if val else 100
                            except (TypeError, ValueError):
                                subject_max_inputs[subject] = 100
                        overall_max = sum(subject_max_inputs.values()) or 100

                    exam = Exam.objects.create(
                        exam_type=exam_type,
                        custom_name=custom_name,
                        academic_year=active_year,
                        group=group,
                        category=category,
                        date=exam_date,
                        max_marks=overall_max,
                    )

                    if all_excluded_sub_ids:
                        exam.excluded_subjects.set(all_excluded_sub_ids)

                    if not category.is_fixed_marks:
                        for subject, sub_max in subject_max_inputs.items():
                            ExamSubjectMaxMark.objects.update_or_create(
                                exam=exam, subject=subject, defaults={'max_marks': sub_max}
                            )

                    messages.success(request, 'Exam created successfully.')
                    return redirect('exam_list')

    return render(request, 'marks/exam_form.html', {
        'active_year': active_year, 'exam_types': exam_types,
        'groups': groups,
        'group_category_options': gco_data,
        'category_labels': cl_data,
        'subject_sets': ss_data,
        'fixed_categories': fc_data,
        'exam_types_js': exam_types_js,
        'default_max_marks': {str(c.id): 100 for c in categories_qs},
        'fixed_subject_max_marks': {str(c.id): {} for c in categories_qs if c.is_fixed_marks},
    })


@admin_required
def exam_edit(request, exam_id):
    active_year = AcademicYear.objects.filter(is_active=True).first()
    exam = get_object_or_404(Exam, pk=exam_id)
    all_category_subjects = list(exam.category.subjects.all())
    group_code = getattr(exam.group, 'code', '')

    marked_sub_ids = set(Mark.objects.filter(exam=exam).values_list('subject_id', flat=True))

    # Subjects allowed for this group OR that already have marks recorded in past data
    valid_subjects = [
        s for s in all_category_subjects
        if s.id in marked_sub_ids or is_subject_allowed_for_group(s.name, group_code)
    ]
    other_stream_sub_ids = [s.id for s in all_category_subjects if s not in valid_subjects]

    current_year = get_exam_year(exam)
    cleaned_custom_name = re.sub(r'\[(1st|2nd)\s+Year\]\s*', '', exam.custom_name or '', flags=re.IGNORECASE).strip()

    if request.method == 'POST':
        raw_custom_name = request.POST.get('custom_name', '').strip()
        target_year = request.POST.get('target_year', 'both')
        exam_date = request.POST.get('date')

        if not raw_custom_name and target_year != 'both':
            et_name = exam.exam_type.name if exam.exam_type else 'Exam'
            exam.custom_name = format_exam_custom_name(et_name, target_year)
        else:
            exam.custom_name = format_exam_custom_name(raw_custom_name, target_year)
        if exam_date:
            exam.date = exam_date

        user_excluded_ids = [int(i) for i in request.POST.getlist('excluded_subjects') if str(i).isdigit()]
        final_excluded_ids = set(user_excluded_ids + other_stream_sub_ids)
        exam.excluded_subjects.set(final_excluded_ids)
        exam.save()

        # Update max marks for included subjects
        active_subjects = [s for s in valid_subjects if s.id not in set(user_excluded_ids)]
        if not exam.category.is_fixed_marks and active_subjects:
            subject_max_inputs = {}
            for subject in active_subjects:
                val = request.POST.get(f'subject_max_{subject.name}', '').strip()
                try:
                    subject_max_inputs[subject] = int(val) if val else 100
                except (TypeError, ValueError):
                    subject_max_inputs[subject] = 100

                ExamSubjectMaxMark.objects.update_or_create(
                    exam=exam, subject=subject, defaults={'max_marks': subject_max_inputs[subject]}
                )
            exam.max_marks = sum(subject_max_inputs.values()) or 100
            exam.save()

        messages.success(request, f"Exam '{exam.display_name()}' updated successfully.")
        return redirect('exam_list')

    existing_max_marks = {
        m.subject_id: m.max_marks
        for m in ExamSubjectMaxMark.objects.filter(exam=exam)
    }
    excluded_subject_ids = set(exam.excluded_subjects.values_list('id', flat=True))

    return render(request, 'marks/exam_edit.html', {
        'exam': exam,
        'active_year': active_year,
        'subjects': valid_subjects,
        'excluded_subject_ids': excluded_subject_ids,
        'existing_max_marks': existing_max_marks,
        'current_year': str(current_year) if current_year else 'both',
        'cleaned_custom_name': cleaned_custom_name,
    })


@admin_required
def exam_delete(request, exam_id):
    exam = get_object_or_404(Exam, pk=exam_id)
    if request.method == 'POST':
        name = exam.display_name()
        exam.delete()
        messages.success(request, f"Exam '{name}' and all associated marks have been deleted.")
        return redirect('exam_list')
    mark_count = Mark.objects.filter(exam=exam).count()
    return render(request, 'marks/exam_confirm_delete.html', {
        'exam': exam,
        'mark_count': mark_count,
    })


@admin_required
def marks_entry_unlock(request, exam_id, section_id, subject_id):
    exam = get_object_or_404(Exam, pk=exam_id)
    section = get_object_or_404(Section, pk=section_id)
    subject = get_object_or_404(Subject, pk=subject_id)
    MarksEntryLock.objects.update_or_create(
        exam=exam, section=section, subject=subject,
        defaults={'is_locked': False, 'locked_by': request.user}
    )
    messages.success(request, f'Unlocked {subject.name} for editing.')
    return redirect(f'/marks/exam/{exam_id}/entry/?section={section_id}')

@admin_faculty_required
def marks_entry(request, exam_id):
    exam = get_object_or_404(Exam, pk=exam_id)
    section_id = request.GET.get('section', '')
    group_id = request.GET.get('group', '')
    year_val = request.GET.get('year', '')

    all_allowed_sections = _get_faculty_sections(request.user)
    if exam.group_id:
        sections = all_allowed_sections.filter(group=exam.group)
    else:
        sections = all_allowed_sections

    exam_year = get_exam_year(exam)
    if exam_year:
        marked_section_ids = set(Mark.objects.filter(exam=exam).values_list('student__section_id', flat=True))
        sections = sections.filter(models.Q(year=exam_year) | models.Q(id__in=marked_section_ids))

    groups = Group.objects.all().order_by('name')

    subjects = get_subjects_for_exam(exam)
    subjects = filter_subjects_for_user(request, subjects)

    if not subjects:
        if getattr(request.user, 'role', None) == 'faculty':
            messages.warning(request, 'You are not assigned to enter marks for any subject in this exam.')
        else:
            messages.warning(request, f'No subjects are attached to exam category "{exam.category.name}". Please attach subjects in Django Admin.')

    subject_max_marks = get_subject_max_marks(exam, subjects)
    rows = []
    selected_section = None
    locked_map = {}

    if section_id and str(section_id).isdigit():
        sec_candidate = get_object_or_404(Section, pk=section_id)
        has_existing_marks = Mark.objects.filter(exam=exam, student__section=sec_candidate).exists()
        if exam_year and sec_candidate.year != exam_year and not has_existing_marks:
            messages.warning(
                request,
                f"This exam is set for Year {exam_year} only. Section '{sec_candidate.name}' is Year {sec_candidate.year}."
            )
            selected_section = None
            section_id = ''
        else:
            selected_section = sec_candidate
            if getattr(request.user, 'role', None) == 'faculty' and not request.user.is_superuser:
                if not _section_allowed(request.user, selected_section.pk):
                    messages.error(request, 'Access denied: You are not assigned to this section.')
                    return redirect('exam_list')
            if not group_id and selected_section.group_id:
                group_id = str(selected_section.group_id)
            if not year_val and selected_section.year:
                year_val = str(selected_section.year)

            locks = MarksEntryLock.objects.filter(exam=exam, section=selected_section, subject__in=subjects)
            locked_subject_ids = set(locks.filter(is_locked=True).values_list('subject_id', flat=True))
            locked_map = {sub.id: (sub.id in locked_subject_ids) for sub in subjects}

    if request.method == 'POST':
        sid = request.POST.get('section_id')
        sec = get_object_or_404(Section, pk=sid)
        has_existing_marks = Mark.objects.filter(exam=exam, student__section=sec).exists()
        if exam_year and sec.year != exam_year and not has_existing_marks:
            messages.error(request, f"Cannot save marks: This exam is only for Year {exam_year}.")
            return redirect(f'/marks/exam/{exam_id}/entry/')
        if not _section_allowed(request.user, sid):
            messages.error(request, 'Access denied: You are not assigned to this section.')
            return redirect(f'/marks/exam/{exam_id}/entry/')

        with transaction.atomic():
            # Server-side lock check
            locks = MarksEntryLock.objects.select_for_update().filter(exam=exam, section=sec, subject__in=subjects)
            locked_subject_ids = set(locks.filter(is_locked=True).values_list('subject_id', flat=True))
            is_faculty = (getattr(request.user, 'role', None) == 'faculty' and not request.user.is_superuser)
            saved_subjects_set = set()

            existing_marks = {
                (m.student_id, m.subject_id): m
                for m in Mark.objects.select_for_update().filter(exam=exam, student__section=sec)
            }

            to_create = []
            to_update = []

            for student in Student.objects.filter(section=sec, is_active=True):
                for subject in subjects:
                    if is_faculty and subject.id in locked_subject_ids:
                        continue

                    val = request.POST.get(f'mark_{student.pk}_{subject.name}', '').strip()
                    if val:
                        try:
                            num_val = float(val)
                            is_absent_val = (num_val == 0)
                        except (ValueError, TypeError):
                            is_absent_val = False

                        existing_mark = existing_marks.get((student.pk, subject.id))
                        if existing_mark:
                            existing_mark.marks_obtained = val
                            existing_mark.is_absent = is_absent_val
                            to_update.append(existing_mark)
                        else:
                            to_create.append(Mark(
                                student=student, exam=exam, subject=subject,
                                marks_obtained=val, is_absent=is_absent_val
                            ))
                        saved_subjects_set.add(subject)

            if to_create:
                Mark.objects.bulk_create(to_create, batch_size=200)
            if to_update:
                Mark.objects.bulk_update(to_update, ['marks_obtained', 'is_absent'], batch_size=200)

            # Lock saved subjects for both Admin and Faculty
            for subject in saved_subjects_set:
                MarksEntryLock.objects.update_or_create(
                    exam=exam, section=sec, subject=subject,
                    defaults={'is_locked': True, 'locked_by': request.user}
                )

        messages.success(request, 'Marks saved successfully.')
        return redirect(f'/marks/exam/{exam_id}/entry/?section={sid}&group={group_id}&year={year_val}')

    if selected_section:
        students = list(Student.objects.filter(section=selected_section, is_active=True))
        existing = Mark.objects.filter(exam=exam, student__in=students)
        marks_map = {}
        for m in existing:
            marks_map.setdefault(m.student_id, {})[m.subject_id] = m.marks_obtained or ''
        for student in students:
            s_marks = [(sub, marks_map.get(student.pk, {}).get(sub.id, '')) for sub in subjects]
            rows.append({'student': student, 'marks': s_marks})

    subjects_with_info = [
        (sub, subject_max_marks.get(sub, exam.max_marks), locked_map.get(sub.id, False))
        for sub in subjects
    ]

    return render(request, 'marks/entry.html', {
        'exam': exam,
        'sections': sections,
        'groups': groups,
        'selected_group_id': str(group_id),
        'selected_year': str(year_val),
        'rows': rows,
        'selected_section': selected_section,
        'section_id': str(section_id),
        'subjects': subjects,
        'subject_max_marks': subject_max_marks,
        'subjects_with_info': subjects_with_info,
        'locked_map': locked_map,
    })

@admin_required
def marks_whatsapp_send(request, exam_id):
    from whatsapp.models import PendingMessage
    exam = get_object_or_404(Exam, pk=exam_id)
    statuses = get_section_completion_status(exam, user=request.user)

    section_id = request.GET.get('section', '')
    group_id = request.GET.get('group', '')
    year_val = request.GET.get('year', '')

    all_allowed_sections = _get_faculty_sections(request.user)
    if exam.group_id:
        sections = all_allowed_sections.filter(group=exam.group)
    else:
        sections = all_allowed_sections

    exam_year = get_exam_year(exam)
    if exam_year:
        sections = sections.filter(year=exam_year)
    groups = Group.objects.all().order_by('name')

    filtered_statuses = statuses
    if section_id and str(section_id).isdigit():
        filtered_statuses = [s for s in statuses if str(s['section'].id) == str(section_id)]
    elif group_id and str(group_id).isdigit():
        filtered_statuses = [s for s in statuses if str(s['section'].group_id) == str(group_id)]

    if year_val:
        filtered_statuses = [s for s in filtered_statuses if str(s['section'].year) == str(year_val)]

    total_sections = len(filtered_statuses)
    sent_sections_count = sum(1 for s in filtered_statuses if s['is_sent'])
    ready_sections_count = sum(1 for s in filtered_statuses if s['is_complete'])
    pending_marks_count = sum(1 for s in filtered_statuses if not s['is_complete'])

    if request.method == 'POST':
        selected_section_ids = request.POST.getlist('selected_sections')
        target_lang = (request.POST.get('language') or 'en').lower().strip()
        if not selected_section_ids:
            messages.warning(request, 'No section selected to send.')
            return redirect(f'/marks/exam/{exam_id}/whatsapp/send/')

        confirm_resend = (request.POST.get('confirm_resend') == '1')
        sec_map = {str(s['section'].id): s for s in statuses}
        target_statuses = []
        skipped_already_sent = []

        for sid in selected_section_ids:
            status = sec_map.get(str(sid))
            if status and status['is_complete']:
                if status['is_sent'] and not confirm_resend:
                    skipped_already_sent.append(str(status['section']))
                else:
                    target_statuses.append(status)

        if skipped_already_sent:
            sec_names = ", ".join(skipped_already_sent)
            messages.warning(
                request,
                f"Skipped section(s) already sent: {sec_names}. Check 'Allow re-sending' if you wish to re-send to them."
            )

        if not target_statuses:
            if not skipped_already_sent:
                messages.warning(request, 'Selected section(s) are incomplete. Please complete marks entry first.')
            return redirect(f'/marks/exam/{exam_id}/whatsapp/send/')

        subjects = get_subjects_for_exam(exam)
        subject_max_marks = get_subject_max_marks(exam, subjects)

        total_queued_messages = 0
        sent_section_names = []
        template_name = getattr(settings, 'META_TEMPLATE_EXAM_MARKS', 'exam_marks')

        for st in target_statuses:
            sec = st['section']
            students = Student.objects.filter(section=sec, is_active=True)
            if not students.exists():
                MarksWhatsAppSendLog.objects.create(
                    exam=exam, section=sec, sent_by=request.user, student_count=0
                )
                sent_section_names.append(str(sec))
                continue

            marks_qs = Mark.objects.filter(exam=exam, student__in=students).select_related('subject')
            student_marks_map = {}
            for m in marks_qs:
                student_marks_map.setdefault(m.student_id, {})[m.subject_id] = m

            sec_message_count = 0
            for student in students:
                phone = (student.mobile or getattr(student, 'second_mobile', '') or '').strip()
                if not phone:
                    continue

                s_marks = student_marks_map.get(student.id, {})
                mark_lines = []
                total_obtained = 0.0
                total_max = 0
                has_absent = False

                for sub in subjects:
                    m = s_marks.get(sub.id)
                    s_max = subject_max_marks.get(sub, exam.max_marks)
                    total_max += s_max
                    if m:
                        is_abs = m.is_absent or (m.marks_obtained is not None and float(m.marks_obtained) == 0)
                        if is_abs:
                            has_absent = True
                            mark_lines.append(f"• {sub.name}: AB / {s_max}")
                        elif m.marks_obtained is not None:
                            val = float(m.marks_obtained)
                            total_obtained += val
                            mark_lines.append(f"• {sub.name}: {val:g} / {s_max}")
                        else:
                            mark_lines.append(f"• {sub.name}: - / {s_max}")
                    else:
                        has_absent = True
                        mark_lines.append(f"• {sub.name}: AB / {s_max}")

                pct = round(total_obtained / total_max * 100, 1) if total_max else 0

                if has_absent:
                    obtained_str = "ABSENT"
                    exam_status_str = f"{exam.display_name()} (ABSENT)"
                    total_obtained_msg = f"Total Obtained: ABSENT / {total_max}"
                else:
                    obtained_str = f"{total_obtained:g}"
                    exam_status_str = f"{exam.display_name()} ({pct}%)"
                    total_obtained_msg = f"Total Obtained: {total_obtained:g} / {total_max} ({pct}%)"

                msg_text = (
                    f"Sri NRI Junior College — Marks Report\n"
                    f"Student: {student.name} ({student.admission_number})\n"
                    f"Exam: {exam.display_name()} ({exam.category.name})\n"
                    f"Date: {exam.date.strftime('%d-%m-%Y')}\n\n"
                    f"Subject-wise Marks:\n" + "\n".join(mark_lines) + "\n\n"
                    f"{total_obtained_msg}"
                )

                subject_summary = "\n".join(mark_lines)

                template_params = [
                    student.name,
                    obtained_str,
                    str(total_max),
                    exam_status_str,
                    exam.date.strftime('%d-%m-%Y'),
                ]
                if getattr(settings, 'MARKS_TEMPLATE_HAS_SUBJECTS', False):
                    template_params.append(subject_summary)

                PendingMessage.objects.create(
                    student=student,
                    phone=phone,
                    message_type=PendingMessage.TYPE_TEMPLATE,
                    template_name=template_name,
                    template_params=template_params,
                    language=target_lang,
                    message=msg_text,
                    status=PendingMessage.STATUS_PENDING,
                    category=PendingMessage.CATEGORY_MARKS,
                    group_id=sec.group_id,
                    section=sec,
                )
                sec_message_count += 1
                total_queued_messages += 1

            MarksWhatsAppSendLog.objects.update_or_create(
                exam=exam,
                section=sec,
                defaults={
                    'sent_by': request.user,
                    'student_count': sec_message_count,
                }
            )
            sent_section_names.append(str(sec))

        if total_queued_messages > 0:
            from whatsapp.services import dispatch_pending_messages_async
            dispatch_pending_messages_async()

        messages.success(
            request,
            f"Successfully queued {total_queued_messages} WhatsApp message(s) for section(s): {', '.join(sent_section_names)}."
        )
        return redirect(f'/marks/exam/{exam_id}/whatsapp/send/')

    return render(request, 'marks/whatsapp_send.html', {
        'exam': exam,
        'statuses': statuses,
        'total_sections': total_sections,
        'sent_sections_count': sent_sections_count,
        'ready_sections_count': ready_sections_count,
        'pending_marks_count': pending_marks_count,
    })

@all_roles_required
def marks_report(request):
    import json
    group_id   = request.GET.get('group', '')
    category   = request.GET.get('category', '')
    year_val   = request.GET.get('year', '')
    section_id = request.GET.get('section', '')
    exam_id    = request.GET.get('exam', '')
    sort_order = request.GET.get('sort', 'asc')

    groups   = Group.objects.all().order_by('name')
    if getattr(request.user, 'role', None) == 'faculty' and not request.user.is_superuser:
        sections = _get_faculty_sections(request.user)
    else:
        sections = Section.objects.select_related('group').all()
    active_year = AcademicYear.objects.filter(is_active=True).first()
    exams = Exam.objects.filter(academic_year=active_year).select_related('group', 'category', 'exam_type').order_by('-date') if active_year else []
    categories_qs = ExamCategory.objects.all()

    group_category_map = {}
    for config in GroupCategoryConfig.objects.select_related('group', 'category').all():
        group_category_map.setdefault(str(config.group_id), []).append(str(config.category_id))
    group_category_map_json = group_category_map

    report_data = []
    selected_section = None
    selected_exam = None
    section_label = ''
    subjects = []
    subject_max_marks = {}
    total_max = 0
    is_all_exams = False
    all_exams_list = []

    eff_group    = None if (not group_id    or group_id    == 'all') else group_id
    eff_category = None if (not category    or category    == 'all') else category
    eff_section  = None if (not section_id  or section_id  == 'all') else section_id

    def _resolve_students():
        nonlocal selected_section, section_label
        if eff_section:
            selected_section = get_object_or_404(Section, pk=eff_section)
            if getattr(request.user, 'role', None) == 'faculty' and not request.user.is_superuser:
                if not _section_allowed(request.user, selected_section.pk):
                    messages.error(request, 'Access denied: You are not assigned to this section.')
                    return Student.objects.none()
            section_label = str(selected_section)
            return Student.objects.filter(section=selected_section, is_active=True)
        qs = Student.objects.select_related('section').filter(is_active=True)
        if eff_group:
            qs = qs.filter(section__group_id=eff_group)
        if year_val:
            qs = qs.filter(section__year=year_val)
        section_label = 'All Sections'
        return qs

    if section_id and exam_id:
        if exam_id == 'all':
            is_all_exams = True
            students = _resolve_students()

            exam_qs = Exam.objects.filter(academic_year=active_year).select_related('group').order_by('date')
            if eff_group:
                exam_qs = exam_qs.filter(group_id=eff_group)
            if eff_category:
                exam_qs = exam_qs.filter(category_id=eff_category)
            all_exams_list = list(exam_qs)
            if selected_section and selected_section.year:
                all_exams_list = [
                    e for e in all_exams_list
                    if get_exam_year(e) is None or get_exam_year(e) == selected_section.year
                ]
            elif year_val and str(year_val).isdigit():
                y_target = int(year_val)
                all_exams_list = [
                    e for e in all_exams_list
                    if get_exam_year(e) is None or get_exam_year(e) == y_target
                ]

            all_marks = Mark.objects.filter(exam__in=all_exams_list, student__in=students)
            exam_total_map = {}
            for m in all_marks:
                is_abs = m.is_absent or (m.marks_obtained is not None and float(m.marks_obtained) == 0)
                if m.marks_obtained and not is_abs:
                    exam_total_map.setdefault(m.student_id, {})
                    exam_total_map[m.student_id][m.exam_id] = (
                        exam_total_map[m.student_id].get(m.exam_id, 0) + float(m.marks_obtained)
                    )
            for student in students:
                s_totals = exam_total_map.get(student.pk, {})
                per_exam = [round(s_totals.get(e.pk, 0), 1) for e in all_exams_list]
                overall = round(sum(per_exam), 1)
                report_data.append({'student': student, 'per_exam': per_exam, 'total': overall})

            reverse = (sort_order == 'desc')
            report_data.sort(key=lambda r: r['total'], reverse=reverse)

        else:
            selected_exam = get_object_or_404(Exam, pk=exam_id)
            students = _resolve_students()

            marks = Mark.objects.filter(exam=selected_exam, student__in=students).select_related('subject')
            subjects = get_subjects_for_exam(selected_exam)
            subjects = filter_subjects_for_user(request, subjects)
            subject_max_marks = get_subject_max_marks(selected_exam, subjects)
            total_max = sum(subject_max_marks.get(sub, 0) for sub in subjects)
            marks_map = {}
            for m in marks:
                marks_map.setdefault(m.student_id, {})[m.subject_id] = m
            for student in students:
                s_marks = marks_map.get(student.pk, {})
                mark_list = [s_marks.get(sub.id) for sub in subjects]
                total = sum(float(m.marks_obtained) for m in s_marks.values()
                           if m.marks_obtained and not m.is_absent and float(m.marks_obtained) != 0)
                pct = round(total / total_max * 100, 1) if total_max else 0
                report_data.append({'student': student, 'mark_list': mark_list, 'total': total, 'pct': pct})

            reverse = (sort_order == 'desc')
            report_data.sort(key=lambda r: r['total'], reverse=reverse)

    subjects_with_max = [(sub, subject_max_marks.get(sub, 0)) for sub in subjects]

    return render(request, 'marks/report.html', {
        'groups': groups,
        'category_choices': [(c.id, c.name) for c in categories_qs],
        'group_category_map_json': group_category_map_json,
        'sections': sections, 'exams': exams, 'report_data': report_data,
        'selected_section': selected_section, 'selected_exam': selected_exam,
        'section_label': section_label,
        'is_all_exams': is_all_exams, 'all_exams_list': all_exams_list,
        'group_id': str(group_id), 'category': category,
        'selected_group_id': str(group_id), 'selected_year': str(year_val), 'year_val': str(year_val),
        'section_id': str(section_id), 'exam_id': str(exam_id), 'subjects': subjects,
        'subject_max_marks': subject_max_marks, 'total_max': total_max,
        'sort_order': sort_order, 'subjects_with_max': subjects_with_max,
    })

@all_roles_required
def marks_report_export_excel(request):
    import openpyxl

    section_id = request.GET.get('section', '')
    exam_id = request.GET.get('exam', '')
    sort_order = request.GET.get('sort', 'asc')

    if not (section_id and exam_id):
        messages.error(request, 'Please select a section and exam before exporting.')
        return redirect('marks_report')

    selected_section = get_object_or_404(Section, pk=section_id)
    if getattr(request.user, 'role', None) == 'faculty' and not request.user.is_superuser:
        if not _section_allowed(request.user, selected_section.pk):
            messages.error(request, 'Access denied: You are not assigned to this section.')
            return redirect('marks_report')
    selected_exam = get_object_or_404(Exam, pk=exam_id)
    students = Student.objects.filter(section=selected_section, is_active=True)
    marks = Mark.objects.filter(exam=selected_exam, student__in=students).select_related('subject')
    subjects = get_subjects_for_exam(selected_exam)
    subjects = filter_subjects_for_user(request, subjects)
    subject_max_marks = get_subject_max_marks(selected_exam, subjects)

    marks_map = {}
    for m in marks:
        marks_map.setdefault(m.student_id, {})[m.subject_id] = m

    rows = []
    for student in students:
        s_marks = marks_map.get(student.pk, {})
        total = sum(float(m.marks_obtained) for m in s_marks.values()
                   if m.marks_obtained and not m.is_absent and float(m.marks_obtained) != 0)
        rows.append({'student': student, 's_marks': s_marks, 'total': total})

    reverse = (sort_order == 'desc')
    rows.sort(key=lambda r: r['total'], reverse=reverse)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Marks Report"

    headers = ['#', 'Admission No', 'Name'] + [s.name for s in subjects] + ['Total', f'Total (out of {sum(subject_max_marks.values())})']
    for i, h in enumerate(headers, 1):
        ws.cell(1, i, h)

    for idx, row in enumerate(rows, 1):
        ws.cell(idx + 1, 1, idx)
        ws.cell(idx + 1, 2, row['student'].admission_number)
        ws.cell(idx + 1, 3, row['student'].name)
        for j, sub in enumerate(subjects):
            m = row['s_marks'].get(sub.id)
            if m:
                is_abs = m.is_absent or (m.marks_obtained is not None and float(m.marks_obtained) == 0)
                ws.cell(idx + 1, 4 + j, 'AB' if is_abs else float(m.marks_obtained or 0))
            else:
                ws.cell(idx + 1, 4 + j, '-')
        col_total = 4 + len(subjects)
        ws.cell(idx + 1, col_total, row['total'])
        ws.cell(idx + 1, col_total + 1, f"{row['total']}/{sum(subject_max_marks.values())}")

    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    filename = f"marks_report_{selected_exam.display_name()}_{selected_section}.xlsx".replace(' ', '_')
    response['Content-Disposition'] = f'attachment; filename={filename}'
    wb.save(response)
    return response

@all_roles_required
def marks_report_export_pdf(request):
    from .marks_pdf import generate_marks_report_pdf

    section_id = request.GET.get('section', '')
    exam_id = request.GET.get('exam', '')
    sort_order = request.GET.get('sort', 'asc')

    if not (section_id and exam_id):
        messages.error(request, 'Please select a section and exam before exporting.')
        return redirect('marks_report')

    selected_section = get_object_or_404(Section, pk=section_id)
    if getattr(request.user, 'role', None) == 'faculty' and not request.user.is_superuser:
        if not _section_allowed(request.user, selected_section.pk):
            messages.error(request, 'Access denied: You are not assigned to this section.')
            return redirect('marks_report')
    selected_exam = get_object_or_404(Exam, pk=exam_id)
    students = Student.objects.filter(section=selected_section, is_active=True)
    marks = Mark.objects.filter(exam=selected_exam, student__in=students).select_related('subject')
    subjects = get_subjects_for_exam(selected_exam)
    subjects = filter_subjects_for_user(request, subjects)
    subject_max_marks = get_subject_max_marks(selected_exam, subjects)

    marks_map = {}
    for m in marks:
        marks_map.setdefault(m.student_id, {})[m.subject_id] = m

    rows = []
    for student in students:
        s_marks = marks_map.get(student.pk, {})
        total = sum(float(m.marks_obtained) for m in s_marks.values()
                   if m.marks_obtained and not m.is_absent)
        rows.append({'student': student, 's_marks': s_marks, 'total': total})

    reverse = (sort_order == 'desc')
    rows.sort(key=lambda r: r['total'], reverse=reverse)

    pdf_bytes = generate_marks_report_pdf(selected_exam, selected_section, subjects, subject_max_marks, rows)

    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    filename = f"marks_report_{selected_exam.display_name()}_{selected_section}.pdf".replace(' ', '_')
    response['Content-Disposition'] = f'attachment; filename={filename}'
    return response

from django.views.decorators.clickjacking import xframe_options_exempt, xframe_options_sameorigin

@xframe_options_exempt
@all_roles_required
def student_marks_export_pdf(request, student_id):
    from .marks_pdf import generate_student_marks_pdf
    from attendance.models import Attendance
    from fees.models import StudentFee, FeePayment

    if request.user.is_superuser or getattr(request.user, 'role', None) in ['admin', 'accounts']:
        base_qs = Student.objects.all()
    else:
        allowed_sections = _get_faculty_sections(request.user)
        base_qs = Student.objects.filter(section__in=allowed_sections)
    student = None
    if str(student_id).isdigit():
        student = base_qs.filter(pk=int(student_id)).first()
    if not student:
        student = base_qs.filter(admission_number=str(student_id)).first()
    if not student:
        student = get_object_or_404(base_qs, pk=student_id)

    marks = Mark.objects.filter(student=student).select_related('exam', 'exam__category', 'subject').order_by('-exam__date')

    exams_map = {}
    for m in marks:
        exams_map.setdefault(m.exam_id, {'exam': m.exam, 'marks': {}})
        exams_map[m.exam_id]['marks'][m.subject_id] = m

    exam_rows = []
    for entry in exams_map.values():
        exam = entry['exam']
        subjects = get_subjects_for_exam(exam)
        subject_max_marks = get_subject_max_marks(exam, subjects)
        row_marks = []
        for sub in subjects:
            m = entry['marks'].get(sub.id)
            row_marks.append({
                'subject': sub.name,
                'mark': m,
                'max': subject_max_marks.get(sub, exam.max_marks),
            })
        exam_rows.append({'exam': exam, 'subject_marks': row_marks})

    # Query Attendance Data
    att_records = Attendance.objects.filter(student=student).order_by('date')
    total_work = att_records.count()
    total_pres = att_records.filter(status='P').count()
    total_abs = att_records.filter(status='A').count()
    attd_pct = (total_pres / total_work * 100) if total_work > 0 else 0.0

    months_map = {}
    for att in att_records:
        m_key = att.date.strftime('%b-%y')
        if m_key not in months_map:
            months_map[m_key] = {'month': m_key, 'work': 0, 'pres': 0, 'abs': 0}
        months_map[m_key]['work'] += 1
        if att.status == 'P':
            months_map[m_key]['pres'] += 1
        else:
            months_map[m_key]['abs'] += 1

    for m in months_map.values():
        m['pct'] = round((m['pres'] / m['work'] * 100), 1) if m['work'] > 0 else 0.0

    attendance_data = {
        'total_work': total_work,
        'total_pres': total_pres,
        'total_abs': total_abs,
        'attd_pct': attd_pct,
        'months': list(months_map.values())
    }

    # Query Fee Data
    fee_payments = FeePayment.objects.filter(
        models.Q(student_fee__student=student) | models.Q(fee_charge__student=student)
    ).select_related('fee_charge__fee_type').order_by('payment_date')

    active_year = student.academic_year or AcademicYear.objects.filter(is_active=True).first()
    student_fee = StudentFee.objects.filter(student=student, academic_year=active_year).first()
    if not student_fee or student_fee.total_fee == 0:
        fallback_fee = StudentFee.objects.filter(student=student, total_fee__gt=0).order_by('-academic_year__start_date', '-id').first()
        if fallback_fee:
            student_fee = fallback_fee

    from fees.models import StudentFeeCharge
    other_charges = list(StudentFeeCharge.objects.filter(student=student).select_related('fee_type').prefetch_related('payments'))

    tuition_assigned = float(student_fee.total_fee) if student_fee else 0.0
    tuition_paid = float(student_fee.total_paid) if student_fee else 0.0

    other_assigned = sum((float(c.amount_assigned) for c in other_charges), 0.0)
    other_paid = sum((float(c.total_paid) for c in other_charges), 0.0)

    tot_assigned = tuition_assigned + other_assigned
    tot_paid = tuition_paid + other_paid
    tot_pending = max(0.0, tot_assigned - tot_paid)

    fee_data = {
        'payments': list(fee_payments),
        'total_assigned': tot_assigned,
        'total_paid': tot_paid,
        'total_pending': tot_pending,
    }

    pdf_bytes = generate_student_marks_pdf(student, exam_rows, attendance_data, fee_data)

    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    filename = f"marks_{student.admission_number}_{student.name}.pdf".replace(' ', '_')
    is_inline = request.GET.get('inline') in ('1', 'true', 'yes') or request.GET.get('view') == '1'
    disposition = 'inline' if is_inline else 'attachment'
    response['Content-Disposition'] = f'{disposition}; filename="{filename}"'
    response.xframe_options_exempt = True
    response['X-Frame-Options'] = 'SAMEORIGIN'
    return response

@all_roles_required
def marks_report_export(request):
    fmt = request.GET.get('export', 'pdf')
    section_id = request.GET.get('section', '')
    exam_id    = request.GET.get('exam', '')
    if not (section_id and exam_id):
        messages.error(request, 'Please select section and exam first.')
        return redirect('marks_report')
    from django.urls import reverse
    base = reverse('marks_report_export_excel') if fmt == 'excel' else reverse('marks_report_export_pdf')
    return redirect(f"{base}?section={section_id}&exam={exam_id}")
