import io
from datetime import datetime
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import openpyxl
from django.db.models import Q
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from accounts.decorators import admin_faculty_required
from accounts.utils import _get_faculty_sections
from marks.models import ExamCategory

from .analytics import (
    compute_batch_report,
    compute_paper_tests_for_students,
    compute_student_report_in_batch,
)
from .models import Batch, OnlineExam

IST = ZoneInfo('Asia/Kolkata')


def _parse_date(val):
    if not val:
        return None
    try:
        return datetime.strptime(val.strip(), '%Y-%m-%d').date()
    except ValueError:
        return None


def _get_scoped_batch_students(user, batch):
    qs = batch.students.select_related('section__group').order_by('admission_number')
    if user.is_faculty():
        allowed_sections = _get_faculty_sections(user)
        qs = qs.filter(section__in=allowed_sections)
    return qs


def _filter_exams_for_batch(batch, view_mode, selected_date, date_from, date_to, category_id):
    exams_qs = (
        OnlineExam.objects.filter(
            Q(batches=batch) | Q(students__exam_batches=batch)
        )
        .select_related('template', 'category')
        .distinct()
        .order_by('window_start', 'pk')
    )
    if category_id and category_id.isdigit():
        exams_qs = exams_qs.filter(category_id=int(category_id))

    exams_list = list(exams_qs)
    if view_mode == 'daily':
        exams_list = [
            ex for ex in exams_list
            if timezone.localtime(ex.window_start, IST).date() == selected_date
        ]
    else:
        if date_from:
            exams_list = [
                ex for ex in exams_list
                if timezone.localtime(ex.window_start, IST).date() >= date_from
            ]
        if date_to:
            exams_list = [
                ex for ex in exams_list
                if timezone.localtime(ex.window_start, IST).date() <= date_to
            ]
    return exams_list


def _sort_student_rows(rows, sort_key, sort_dir):
    reverse = sort_dir == 'desc'
    if sort_key == 'name':
        return sorted(rows, key=lambda r: r['name'].lower(), reverse=reverse)
    if sort_key == 'admission_number':
        return sorted(rows, key=lambda r: r['admission_number'], reverse=reverse)
    if sort_key == 'score_pct':
        return sorted(rows, key=lambda r: (r['score_pct'], r['tests_taken']), reverse=reverse)
    if sort_key == 'accuracy':
        return sorted(rows, key=lambda r: (r['accuracy'], r['tests_taken']), reverse=reverse)
    if sort_key == 'tests_taken':
        return sorted(rows, key=lambda r: r['tests_taken'], reverse=reverse)
    if sort_key == 'tests_missed':
        return sorted(rows, key=lambda r: r['tests_missed'], reverse=reverse)
    # Default: rank (unranked at bottom)
    if reverse:
        return sorted(rows, key=lambda r: (r['rank'] is not None, r['rank'] or 0), reverse=True)
    return sorted(rows, key=lambda r: (r['rank'] is None, r['rank'] or 999999, r['admission_number']))


def _export_student_table_excel(batch, student_rows, view_mode, is_faculty):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Batch Analysis'
    scope_note = ' (Your assigned sections only)' if is_faculty else ''
    ws.append([f'Batch Analysis: {batch.name} [{view_mode.title()}]{scope_note}'])
    ws.append(['Admission No', 'Name', 'Section', 'Tests Taken', 'Tests Missed', 'Score %', 'Accuracy %', 'Rank'])
    for r in student_rows:
        ws.append([
            r['admission_number'],
            r['name'],
            r['section'],
            r['tests_taken'],
            r['tests_missed'],
            r['score_pct'],
            r['accuracy'],
            r['rank'] if r['rank'] is not None else '-',
        ])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    resp = HttpResponse(
        buf.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    resp['Content-Disposition'] = f'attachment; filename="batch_{batch.pk}_analysis.xlsx"'
    return resp


def _export_student_report_pdf(batch, student, report, view_mode, is_faculty):
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, title=f'{student.name} - Batch Analysis')
    styles = getSampleStyleSheet()
    elements = [
        Paragraph(f'<b>Student Analysis Report: {student.name} ({student.admission_number})</b>', styles['Title']),
        Paragraph(
            f'Batch: {batch.name} | View: {view_mode.title()}'
            + (' | Scope: Faculty assigned sections only' if is_faculty else ''),
            styles['Normal'],
        ),
        Spacer(1, 12),
    ]
    if not report.get('has_data'):
        elements.append(Paragraph('No submitted online exam attempts in this filter window.', styles['Normal']))
    else:
        summary_data = [
            ['Metric', 'Value', 'Metric', 'Value'],
            ['Tests Taken', str(report['tests_taken']), 'Tests Missed', str(report['missed_count'])],
            ['Score', f"{report['total_score']} / {report['max_score']} ({report['score_pct']}%)",
             'Avg Rank', str(report['avg_rank'] if report['avg_rank'] is not None else '-')],
            ['Accuracy', f"{report['accuracy']}%", 'Attempted', f"{report['attempted']} / {report['total_questions']}"],
            ['Positive Marks', str(report['positive_marks']), 'Marks Lost', str(report['marks_lost'])],
            ['Total Time', f"{report['total_time_mins']} min", 'Potential Score', f"{report['potential_score']} ({report['potential_pct']}%)"],
            ['Perfect / Wasted', f"{report['perfect_count']} / {report['wasted_count']}",
             'Overtime / Confused', f"{report['overtime_count']} / {report['confused_count']}"],
        ]
        t = Table(summary_data, colWidths=[110, 150, 110, 150])
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#3B0E17')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
        ]))
        elements.append(t)
        elements.append(Spacer(1, 12))

        if report.get('subjects_list'):
            elements.append(Paragraph('<b>Subject Performance</b>', styles['Heading3']))
            subj_rows = [['Subject', 'Correct', 'Wrong', 'Unattempted', 'Accuracy %', 'Score', 'Time (m)']]
            for s in report['subjects_list']:
                subj_rows.append([
                    s['name'], str(s['correct']), str(s['wrong']),
                    str(s['not_attempted']), f"{s['accuracy']}%",
                    f"{s['score']}/{s['max_score']}", str(s['time_mins']),
                ])
            st_tbl = Table(subj_rows, colWidths=[100, 55, 55, 70, 70, 85, 65])
            st_tbl.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#D9A441')),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
                ('FONTSIZE', (0, 0), (-1, -1), 8),
            ]))
            elements.append(st_tbl)
            elements.append(Spacer(1, 12))

        comp = report.get('comparative')
        if comp:
            elements.append(Paragraph('<b>Comparative (Same Exams)</b>', styles['Heading3']))
            comp_rows = [
                ['Group', 'Score %', 'Accuracy %', 'Time (m)'],
                ['Student', f"{comp['you']['pct']}%", f"{comp['you']['accuracy']}%", str(comp['you']['time_mins'])],
                [f"Top 10% (n={comp['top10']['count']})", f"{comp['top10']['pct']}%", f"{comp['top10']['accuracy']}%", str(comp['top10']['time_mins'])],
                [f"Top 25% (n={comp['top25']['count']})", f"{comp['top25']['pct']}%", f"{comp['top25']['accuracy']}%", str(comp['top25']['time_mins'])],
            ]
            ct_tbl = Table(comp_rows, colWidths=[150, 110, 110, 110])
            ct_tbl.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#3B0E17')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
                ('FONTSIZE', (0, 0), (-1, -1), 8),
            ]))
            elements.append(ct_tbl)

    doc.build(elements)
    buf.seek(0)
    resp = HttpResponse(buf.getvalue(), content_type='application/pdf')
    resp['Content-Disposition'] = f'attachment; filename="student_{student.admission_number}_analysis.pdf"'
    return resp


@admin_faculty_required
def batch_analysis(request, pk):
    batch = get_object_or_404(Batch.objects.select_related('academic_year'), pk=pk)
    is_faculty = request.user.is_faculty()

    scoped_students_qs = _get_scoped_batch_students(request.user, batch)
    scoped_students = list(scoped_students_qs)
    scoped_by_id = {st.pk: st for st in scoped_students}

    view_mode = request.GET.get('view', 'cumulative')
    if view_mode not in ('daily', 'cumulative'):
        view_mode = 'cumulative'

    today_ist = timezone.localtime(timezone.now(), IST).date()
    selected_date = _parse_date(request.GET.get('date')) or today_ist
    date_from = _parse_date(request.GET.get('date_from'))
    date_to = _parse_date(request.GET.get('date_to'))
    category_id = request.GET.get('category', '').strip()
    tab = request.GET.get('tab', 'online')
    if tab not in ('online', 'paper'):
        tab = 'online'

    search_q = request.GET.get('q', '').strip()
    sort_key = request.GET.get('sort', 'rank')
    sort_dir = request.GET.get('dir', 'asc')
    if sort_dir not in ('asc', 'desc'):
        sort_dir = 'asc'

    compare_batch_id = request.GET.get('compare_batch_id', '').strip()
    other_batch = None
    other_students = None
    other_exams = None
    if compare_batch_id.isdigit() and int(compare_batch_id) != batch.pk:
        other_batch = Batch.objects.filter(pk=int(compare_batch_id)).first()
        if other_batch:
            other_students = list(_get_scoped_batch_students(request.user, other_batch))
            other_exams = _filter_exams_for_batch(
                other_batch, view_mode, selected_date, date_from, date_to, category_id
            )

    exams_list = _filter_exams_for_batch(
        batch, view_mode, selected_date, date_from, date_to, category_id
    )

    # Validate student_id and compare_ids against faculty-scoped batch students
    student_id_param = request.GET.get('student_id', '').strip()
    selected_student = None
    if student_id_param:
        if not student_id_param.isdigit() or int(student_id_param) not in scoped_by_id:
            return HttpResponseForbidden('You do not have access to this student.')
        selected_student = scoped_by_id[int(student_id_param)]

    raw_compare_ids = request.GET.getlist('compare_ids')
    if len(raw_compare_ids) == 1 and ',' in raw_compare_ids[0]:
        raw_compare_ids = [x.strip() for x in raw_compare_ids[0].split(',') if x.strip()]
    compare_students = []
    seen_cids = set()
    for cid in raw_compare_ids:
        if not cid.isdigit() or int(cid) not in scoped_by_id:
            return HttpResponseForbidden('You do not have access to one or more selected students.')
        cid_int = int(cid)
        if cid_int not in seen_cids:
            seen_cids.add(cid_int)
            compare_students.append(scoped_by_id[cid_int])
    if len(compare_students) > 5:
        compare_students = compare_students[:5]

    batch_data = compute_batch_report(
        scoped_students,
        exams_list,
        other_students=other_students,
        other_exams=other_exams,
    )

    student_rows = batch_data['student_rows']
    if search_q:
        ql = search_q.lower()
        student_rows = [
            r for r in student_rows
            if ql in r['admission_number'].lower() or ql in r['name'].lower()
        ]
    student_rows = _sort_student_rows(student_rows, sort_key, sort_dir)

    export_type = request.GET.get('export', '').strip()
    if export_type == 'excel':
        return _export_student_table_excel(batch, student_rows, view_mode, is_faculty)

    student_report = None
    prev_student = None
    next_student = None
    if selected_student:
        student_report = compute_student_report_in_batch(selected_student, exams_list, batch_data)
        if export_type == 'pdf':
            return _export_student_report_pdf(batch, selected_student, student_report, view_mode, is_faculty)
        ordered_ids = [r['student'].pk for r in student_rows]
        if selected_student.pk in ordered_ids:
            idx = ordered_ids.index(selected_student.pk)
            if idx > 0:
                prev_student = scoped_by_id[ordered_ids[idx - 1]]
            if idx + 1 < len(ordered_ids):
                next_student = scoped_by_id[ordered_ids[idx + 1]]

    comparison_reports = []
    if len(compare_students) >= 2:
        for st in compare_students:
            comparison_reports.append({
                'student': st,
                'report': compute_student_report_in_batch(st, exams_list, batch_data),
            })

    paper_category = None
    if category_id.isdigit():
        paper_category = ExamCategory.objects.filter(pk=int(category_id)).first()
    paper_df = selected_date if view_mode == 'daily' else date_from
    paper_dt = selected_date if view_mode == 'daily' else date_to
    paper_data = compute_paper_tests_for_students(
        scoped_students, date_from=paper_df, date_to=paper_dt, category=paper_category
    )

    base_params = {
        'view': view_mode,
        'tab': tab,
    }
    if view_mode == 'daily':
        base_params['date'] = selected_date.isoformat()
    else:
        if date_from:
            base_params['date_from'] = date_from.isoformat()
        if date_to:
            base_params['date_to'] = date_to.isoformat()
    if category_id:
        base_params['category'] = category_id
    if search_q:
        base_params['q'] = search_q
    if sort_key:
        base_params['sort'] = sort_key
        base_params['dir'] = sort_dir
    if compare_batch_id:
        base_params['compare_batch_id'] = compare_batch_id

    return render(request, 'exams/admin/batch_analysis.html', {
        'batch': batch,
        'is_faculty': is_faculty,
        'view_mode': view_mode,
        'selected_date': selected_date.isoformat(),
        'date_from': date_from.isoformat() if date_from else '',
        'date_to': date_to.isoformat() if date_to else '',
        'category_id': category_id,
        'categories': ExamCategory.objects.all().order_by('name'),
        'other_batches': Batch.objects.exclude(pk=batch.pk).order_by('name'),
        'other_batch': other_batch,
        'compare_batch_id': compare_batch_id,
        'tab': tab,
        'search_q': search_q,
        'sort_key': sort_key,
        'sort_dir': sort_dir,
        'exams_list': exams_list,
        'student_rows': student_rows,
        'batch_report': batch_data['batch_report'],
        'batch_comparison': batch_data['batch_comparison'],
        'selected_student': selected_student,
        'student_report': student_report,
        'prev_student': prev_student,
        'next_student': next_student,
        'compare_students': compare_students,
        'compare_ids_set': {st.pk for st in compare_students},
        'comparison_reports': comparison_reports,
        'paper_data': paper_data,
        'base_query': urlencode(base_params),
    })
