from decimal import Decimal
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.views.decorators.http import require_POST
from accounts.decorators import admin_required, all_roles_required, superuser_required
from django.utils import timezone
from django.db.models import Sum, Count, Q
from django.core.cache import cache
from .models import User, Group, Section, AcademicYear, LoginSession, LoginLog, Enquiry, parse_user_agent, get_client_ip
from .forms import LoginForm, UserForm, GroupForm, SectionForm, AcademicYearForm
from students.models import Student
from fees.models import FeePayment, StudentFee
from attendance.models import Attendance
from datetime import date as Date
import logging

logger = logging.getLogger(__name__)


def get_axes_cooloff_time(request=None, credentials=None):
    """
    Callable for AXES_COOLOFF_TIME.
    Escalating cooloff time based on failure count:
    - 3 failures: 10 minutes
    - 4 failures: 30 minutes
    - 5 failures: 2 hours
    - 6 failures: 6 hours
    - 7+ failures: 24 hours
    """
    from datetime import timedelta
    from axes.models import AccessAttempt

    username = None
    if credentials and 'username' in credentials:
        username = credentials['username']
    elif request and hasattr(request, 'POST'):
        username = request.POST.get('username')

    ip_address = None
    if request and hasattr(request, 'META'):
        try:
            from axes.helpers import get_client_ip_address
            ip_address = get_client_ip_address(request)
        except Exception:
            pass

    failures = 3
    attempt = None
    if username and ip_address:
        attempt = AccessAttempt.objects.filter(username=username, ip_address=ip_address).first()
    elif username:
        attempt = AccessAttempt.objects.filter(username=username).first()
    elif ip_address:
        attempt = AccessAttempt.objects.filter(ip_address=ip_address).first()

    if attempt and attempt.failures_since_start:
        failures = attempt.failures_since_start

    if failures <= 3:
        return timedelta(minutes=10)
    elif failures == 4:
        return timedelta(minutes=30)
    elif failures == 5:
        return timedelta(hours=2)
    elif failures == 6:
        return timedelta(hours=6)
    else:
        return timedelta(hours=24)


def get_cooloff_message(request, username=None):
    """Generate dynamic lockout message based on cooloff duration."""
    from axes.helpers import get_cool_off
    cooloff = get_cool_off(request)
    if not cooloff:
        return "Too many failed attempts. Your access is locked."
    total_seconds = int(cooloff.total_seconds())
    if total_seconds >= 3600:
        hours = total_seconds // 3600
        duration_str = f"{hours} hour" if hours == 1 else f"{hours} hours"
    elif total_seconds >= 60:
        minutes = total_seconds // 60
        duration_str = f"{minutes} minute" if minutes == 1 else f"{minutes} minutes"
    else:
        duration_str = f"{total_seconds} seconds"
    return f"Too many failed attempts. Your access is locked for {duration_str}."


def axes_admin_whitelist(request, credentials=None):
    """Admin accounts follow standard axes lockout rules."""
    return False


def axes_lockout_response(request, credentials=None, *args, **kwargs):
    """Render the login page with cooloff message and HTTP 429 when locked out by axes."""
    username = ''
    if credentials and 'username' in credentials:
        username = credentials['username']
    elif request and hasattr(request, 'POST'):
        username = request.POST.get('username', '').strip()

    next_url = ''
    if request:
        next_url = request.POST.get('next') or request.GET.get('next', '')

    messages.error(request, get_cooloff_message(request, username))
    return render(
        request,
        'accounts/login.html',
        {'form': LoginForm(initial={'username': username}), 'next': next_url},
        status=429,
    )


def landing_view(request):
    """Public Entrance / Landing Page for Sri NRI Junior College."""
    import re
    from django.core.validators import validate_email
    from django.core.exceptions import ValidationError
    from django.urls import reverse

    founding_year = 2010
    current_year = timezone.now().year
    years_since_founding = current_year - founding_year

    context = {
        'founding_year': founding_year,
        'current_year': current_year,
        'years_since_founding': years_since_founding,
    }

    if request.GET.get('enquiry') == 'sent':
        context['enquiry_success'] = 'Thank you! Your enquiry has been received. Our admissions team will reach out shortly.'

    if request.method == 'POST':
        # Honeypot spam check
        if request.POST.get('website', '').strip():
            return redirect(f"{reverse('landing')}?enquiry=sent#contact")

        ip_addr = get_client_ip(request)
        rl_key = f'enquiry_rl_{ip_addr}'
        rl_count = cache.get(rl_key, 0)
        if rl_count >= 5:
            context['enquiry_error'] = 'Too many enquiries submitted. Please try again later or call us directly.'
            context['enquiry_data'] = request.POST
            return render(request, 'landing.html', context, status=429)

        name = request.POST.get('name', '').strip()
        phone = request.POST.get('phone', '').strip()
        email = request.POST.get('email', '').strip()
        stream = request.POST.get('stream', '').strip()
        message_text = request.POST.get('message', '').strip()

        errors = []
        if not name:
            errors.append('Please enter your full name.')
        elif len(name) > 120:
            errors.append('Name must be 120 characters or fewer.')

        digits = re.sub(r'\D', '', phone)
        if not phone:
            errors.append('Please enter your phone number.')
        elif len(digits) < 10 or len(digits) > 15:
            errors.append('Please enter a valid 10-digit phone number.')

        if email:
            try:
                validate_email(email)
            except ValidationError:
                errors.append('Please enter a valid email address.')

        if len(stream) > 50:
            stream = stream[:50]

        if len(message_text) > 2000:
            errors.append('Message must be 2000 characters or fewer.')

        if errors:
            context['enquiry_error'] = ' '.join(errors)
            context['enquiry_data'] = request.POST
            return render(request, 'landing.html', context, status=400)

        Enquiry.objects.create(
            name=name,
            phone=phone,
            email=email,
            stream=stream,
            message=message_text,
        )
        cache.set(rl_key, rl_count + 1, 600)
        return redirect(f"{reverse('landing')}?enquiry=sent#contact")

    return render(request, 'landing.html', context)


def login_view(request):
    from django.utils.http import url_has_allowed_host_and_scheme

    if request.user.is_authenticated:
        if getattr(request.user, 'role', '') == 'faculty':
            return redirect('/attendance/')
        if getattr(request.user, 'role', '') == User.ROLE_STUDENT:
            if request.user.must_change_password:
                return redirect('exam_change_password')
            return redirect('exam_home')
        return redirect('dashboard')

    next_url = request.POST.get('next') or request.GET.get('next', '')
    form = LoginForm(request.POST or None)

    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        ip_addr = get_client_ip(request)
        ua_raw = request.META.get('HTTP_USER_AGENT', '')
        device_str = parse_user_agent(ua_raw)

        # Validate username & password presence
        if not username or not request.POST.get('password'):
            messages.warning(request, 'Please enter both username and password.')
            return render(request, 'accounts/login.html', {
                'form': LoginForm(initial={'username': username}),
                'next': next_url,
            })

        # Resolve exact case-insensitive username if present
        db_user = User.objects.filter(username__iexact=username).first()
        auth_username = db_user.username if db_user else username

        # --- Admin manual block check (independent of axes) ---
        if db_user and db_user.is_blocked_by_admin:
            msg = 'Your account has been blocked by admin. Contact admin for more details.'
            if db_user.blocked_reason:
                msg += f' Reason: {db_user.blocked_reason}'
            LoginLog.objects.create(
                username=auth_username, user=db_user, status='BLOCKED',
                failure_reason=f'Account blocked by admin ({db_user.blocked_reason or "No reason specified"})',
                ip_address=ip_addr, device_info=device_str, user_agent_raw=ua_raw
            )
            messages.error(request, msg)
            return render(request, 'accounts/login.html', {
                'form': LoginForm(initial={'username': username}),
                'next': next_url,
            })

        # Check if already locked out by axes
        from axes.handlers.proxy import AxesProxyHandler
        if AxesProxyHandler.is_locked(request, credentials={'username': auth_username}):
            LoginLog.objects.create(
                username=auth_username, status='FAILED', failure_reason='Locked out due to repeated failed attempts',
                ip_address=ip_addr, device_info=device_str, user_agent_raw=ua_raw
            )
            messages.error(request, get_cooloff_message(request, auth_username))
            return render(request, 'accounts/login.html', {
                'form': LoginForm(initial={'username': username}),
                'next': next_url,
            }, status=429)

        if not form.is_valid():
            if 'captcha' in form.errors:
                logger.error(f"reCAPTCHA validation failed for username '{auth_username}'")
                for error in form.errors.as_data().get('captcha', []):
                    logger.error(f"reCAPTCHA Error - Code: {error.code}, Message: {error.message}, Params: {error.params}")

            # Do not count captcha or form validation errors toward axes lockout
            LoginLog.objects.create(
                username=auth_username, status='FAILED', failure_reason='reCAPTCHA or form validation failed',
                ip_address=ip_addr, device_info=device_str, user_agent_raw=ua_raw
            )
        else:
            user = authenticate(request,
                                username=auth_username,
                                password=form.cleaned_data['password'])
            if user:
                if user.role == User.ROLE_STUDENT:
                    from .student_views import complete_student_login
                    complete_student_login(request, user)
                    if user.must_change_password:
                        return redirect('exam_change_password')
                    if next_url and url_has_allowed_host_and_scheme(
                        next_url,
                        allowed_hosts={request.get_host()},
                        require_https=request.is_secure(),
                    ):
                        return redirect(next_url)
                    return redirect('exam_home')

                login(request, user)
                # --- Create LoginSession & LoginLog ---
                session_obj = LoginSession.objects.create(
                    user=user,
                    ip_address=ip_addr,
                    device_info=device_str,
                    user_agent_raw=ua_raw,
                    login_role=user.role,
                )
                LoginLog.objects.create(
                    username=user.username, user=user, status='SUCCESS', failure_reason='',
                    ip_address=ip_addr, device_info=device_str, user_agent_raw=ua_raw
                )
                request.session['login_session_id'] = session_obj.pk
                if next_url and url_has_allowed_host_and_scheme(
                    next_url,
                    allowed_hosts={request.get_host()},
                    require_https=request.is_secure(),
                ):
                    return redirect(next_url)
                if user.role == 'faculty':
                    return redirect('/attendance/')
                return redirect('dashboard')
            else:
                target_user = db_user or User.objects.filter(username=form.cleaned_data['username']).first()
                reason = 'Invalid password' if target_user else 'Username does not exist'
                LoginLog.objects.create(
                    username=form.cleaned_data['username'], user=target_user, status='FAILED', failure_reason=reason,
                    ip_address=ip_addr, device_info=device_str, user_agent_raw=ua_raw
                )
                if AxesProxyHandler.is_locked(request, credentials={'username': form.cleaned_data['username']}):
                    messages.error(request, get_cooloff_message(request, form.cleaned_data['username']))
                    return render(request, 'accounts/login.html', {
                        'form': LoginForm(initial={'username': username}),
                        'next': next_url,
                    }, status=429)

                messages.error(request, 'Invalid username or password.')
    return render(request, 'accounts/login.html', {'form': form, 'next': next_url})


@admin_required
def login_logs_view(request):
    """View to monitor successful and failed login attempts with search and filter."""
    from axes.models import AccessAttempt

    status_filter = request.GET.get('status', '').upper().strip()
    q = request.GET.get('q', '').strip()

    if request.method == 'POST' and 'reset_axes' in request.POST:
        attempt_id = request.POST.get('attempt_id')
        if attempt_id:
            AccessAttempt.objects.filter(pk=attempt_id).delete()
            messages.success(request, 'Lockout attempt cleared successfully.')
            return redirect('login_logs')

    logs = LoginLog.objects.select_related('user').all()
    if status_filter:
        logs = logs.filter(status=status_filter)
    if q:
        logs = logs.filter(
            Q(username__icontains=q) | Q(ip_address__icontains=q) | Q(device_info__icontains=q)
        )

    locked_attempts = AccessAttempt.objects.all().order_by('-attempt_time')

    return render(request, 'accounts/login_logs.html', {
        'logs': logs[:200],
        'status_filter': status_filter,
        'q': q,
        'locked_attempts': locked_attempts,
    })


def logout_view(request):
    # --- Close LoginSession ---
    is_student = request.user.is_authenticated and getattr(request.user, 'role', '') == User.ROLE_STUDENT
    if is_student:
        current_key = request.session.session_key or ''
        if current_key and request.user.active_session_key == current_key:
            request.user.active_session_key = ''
            request.user.save(update_fields=['active_session_key'])
    session_id = request.session.get('login_session_id')
    if session_id:
        try:
            login_session = LoginSession.objects.get(pk=session_id, is_active=True)
            login_session.close()
        except LoginSession.DoesNotExist:
            pass
    logout(request)
    if is_student:
        return redirect('exam_login')
    return redirect('login')


@login_required
def dashboard(request):
    today = timezone.localdate()

    active_year = cache.get('dashboard_active_year')
    if active_year is None:
        active_year = AcademicYear.objects.filter(is_active=True).first()
        cache.set('dashboard_active_year', active_year, 300)

    # Date filter for transactions
    date_str = request.GET.get('txn_date', str(today))
    try:
        selected_txn_date = Date.fromisoformat(date_str)
    except Exception:
        selected_txn_date = today

    # Combined Count & Q aggregation for student stats
    students_qs = Student.objects.filter(is_active=True)
    student_stats = students_qs.aggregate(
        total=Count('id'),
        year1=Count('id', filter=Q(section__year='1')),
        year2=Count('id', filter=Q(section__year='2'))
    )
    total_students = student_stats['total'] or 0
    year1_students = student_stats['year1'] or 0
    year2_students = student_stats['year2'] or 0

    # Combined Count & Q aggregation for today's attendance stats
    today_att = Attendance.objects.filter(date=today)
    att_stats = today_att.aggregate(
        present=Count('id', filter=Q(status='P')),
        absent=Count('id', filter=Q(status='A'))
    )
    today_present = att_stats['present'] or 0
    today_absent = att_stats['absent'] or 0

    today_payments = FeePayment.objects.filter(payment_date=today)
    today_agg = today_payments.aggregate(
        total=Sum('amount'),
        online=Sum('online_amount'),
    )
    today_fee_collection = today_agg['total'] or Decimal('0.00')
    today_fee_online = today_agg['online'] or Decimal('0.00')
    today_fee_offline = today_fee_collection - today_fee_online

    # Transactions for selected date
    selected_day_payments = FeePayment.objects.filter(
        payment_date=selected_txn_date
    ).select_related('student_fee__student', 'fee_charge__student').order_by('-created_at')
    selected_day_agg = selected_day_payments.aggregate(
        total=Sum('amount'),
        online=Sum('online_amount'),
    )
    selected_day_total = selected_day_agg['total'] or Decimal('0.00')
    selected_day_online = selected_day_agg['online'] or Decimal('0.00')
    selected_day_offline = selected_day_total - selected_day_online

    # Cache fee totals
    fee_totals = cache.get('dashboard_fee_totals_v2')
    if fee_totals is None:
        from fees.models import StudentFeeCharge
        t_tuition = StudentFee.objects.aggregate(t=Sum('total_fee'))['t'] or Decimal('0.00')
        t_other = StudentFeeCharge.objects.aggregate(t=Sum('amount_assigned'))['t'] or Decimal('0.00')
        t_fees = t_tuition + t_other
        t_paid_agg = FeePayment.objects.aggregate(
            t=Sum('amount'),
            o=Sum('online_amount'),
        )
        t_paid = t_paid_agg['t'] or Decimal('0.00')
        t_paid_online = t_paid_agg['o'] or Decimal('0.00')
        t_paid_offline = t_paid - t_paid_online
        fee_totals = {
            'total_fees': t_fees,
            'total_paid': t_paid,
            'total_paid_online': t_paid_online,
            'total_paid_offline': t_paid_offline,
            'pending_fees': max(Decimal('0.00'), t_fees - t_paid),
        }
        cache.set('dashboard_fee_totals_v2', fee_totals, 300)

    total_paid = fee_totals['total_paid']
    total_paid_online = fee_totals.get('total_paid_online', Decimal('0.00'))
    total_paid_offline = fee_totals.get('total_paid_offline', Decimal('0.00'))
    pending_fees = fee_totals['pending_fees']

    # Optimised recent_students query with select_related('section__group')
    recent_students = Student.objects.select_related('section__group').order_by('-date_of_admission')[:10]

    return render(request, 'accounts/dashboard.html', {
        'total_students': total_students,
        'year1_students': year1_students,
        'year2_students': year2_students,
        'today_present': today_present,
        'today_absent': today_absent,
        'today_fee_collection': today_fee_collection,
        'today_fee_online': today_fee_online,
        'today_fee_offline': today_fee_offline,
        'total_paid': total_paid,
        'total_paid_online': total_paid_online,
        'total_paid_offline': total_paid_offline,
        'pending_fees': pending_fees,
        'selected_day_payments': selected_day_payments,
        'selected_day_total': selected_day_total,
        'selected_day_online': selected_day_online,
        'selected_day_offline': selected_day_offline,
        'selected_txn_date': selected_txn_date,
        'recent_students': recent_students,
        'active_year': active_year,
        'today': today,
    })


@login_required
def dashboard_recent_admissions(request):
    recent_students = Student.objects.select_related('section__group').order_by('-date_of_admission')[:10]
    return render(request, 'accounts/_recent_admissions.html', {'recent_students': recent_students})


@login_required
def dashboard_transactions(request):
    today = timezone.localdate()
    date_str = request.GET.get('txn_date', str(today))
    try:
        selected_txn_date = Date.fromisoformat(date_str)
    except Exception:
        selected_txn_date = today

    selected_day_payments = FeePayment.objects.filter(
        payment_date=selected_txn_date
    ).select_related('student_fee__student', 'fee_charge__student').order_by('-created_at')
    selected_day_agg = selected_day_payments.aggregate(
        total=Sum('amount'),
        online=Sum('online_amount'),
    )
    selected_day_total = selected_day_agg['total'] or Decimal('0.00')
    selected_day_online = selected_day_agg['online'] or Decimal('0.00')
    selected_day_offline = selected_day_total - selected_day_online

    return render(request, 'accounts/_transactions.html', {
        'selected_day_payments': selected_day_payments,
        'selected_day_total': selected_day_total,
        'selected_day_online': selected_day_online,
        'selected_day_offline': selected_day_offline,
        'selected_txn_date': selected_txn_date,
        'today': today,
    })


@all_roles_required
def group_list(request):
    from faculty.models import Faculty
    from attendance.models import Attendance

    today = timezone.localdate()
    q = request.GET.get('q', '').strip()
    date_str = request.GET.get('date', '')
    try:
        selected_date = Date.fromisoformat(date_str) if date_str else today
    except ValueError:
        selected_date = today

    active_year = AcademicYear.objects.filter(is_active=True).first()

    # Ensure all 4 core academic streams exist in the database
    DEFAULT_GROUPS = [
        {'name': 'MPC', 'code': 'MPC', 'subjects_text': 'Maths, Physics, Chemistry'},
        {'name': 'BiPC', 'code': 'BIPC', 'subjects_text': 'Biology, Physics, Chemistry'},
        {'name': 'CEC', 'code': 'CEC', 'subjects_text': 'Civics, Economics, Commerce'},
        {'name': 'MEC', 'code': 'MEC', 'subjects_text': 'Maths, Economics, Commerce'},
    ]

    for dg in DEFAULT_GROUPS:
        grp, grp_created = Group.objects.get_or_create(
            code=dg['code'],
            defaults={
                'name': dg['name'],
                'subjects_text': dg['subjects_text'],
            }
        )
        if grp_created:
            Section.objects.get_or_create(group=grp, year='1', name='A', defaults={'academic_year': active_year})
            Section.objects.get_or_create(group=grp, year='2', name='A', defaults={'academic_year': active_year})

    groups_qs = Group.objects.prefetch_related('sections').all()
    if q:
        groups_qs = groups_qs.filter(
            Q(name__icontains=q) |
            Q(code__icontains=q) |
            Q(sections__name__icontains=q) |
            Q(sections__year__icontains=q)
        ).distinct()
    groups = groups_qs.order_by('id')
    total_faculty = Faculty.objects.filter(is_active=True).count()
    total_sections = Section.objects.count()
    total_students = Student.objects.filter(is_active=True).count()

    STREAM_THEMES = {
        'MPC': {
            'color': '#1d4ed8', 'bg': '#eff6ff', 'border': '#3b82f6',
            'gradient': 'linear-gradient(135deg, #1e40af, #3b82f6)',
            'image': 'images/stream_mpc.jpg', 'icon': 'bi-calculator-fill'
        },
        'BIPC': {
            'color': '#047857', 'bg': '#ecfdf5', 'border': '#10b981',
            'gradient': 'linear-gradient(135deg, #065f46, #10b981)',
            'image': 'images/stream_bipc.jpg', 'icon': 'bi-heart-pulse-fill'
        },
        'CEC': {
            'color': '#7e22ce', 'bg': '#faf5ff', 'border': '#a855f7',
            'gradient': 'linear-gradient(135deg, #6b21a8, #a855f7)',
            'image': 'images/stream_cec.jpg', 'icon': 'bi-briefcase-fill'
        },
        'MEC': {
            'color': '#c2410c', 'bg': '#fff7ed', 'border': '#f97316',
            'gradient': 'linear-gradient(135deg, #9a3412, #f97316)',
            'image': 'images/stream_mec.jpg', 'icon': 'bi-graph-up-arrow'
        },
    }

    # --- High-Performance Aggregation Algorithm (0 N+1 Queries) ---
    student_counts_by_section = {
        r['section_id']: r['cnt']
        for r in Student.objects.filter(is_active=True).values('section_id').annotate(cnt=Count('id'))
    }

    att_counts_by_section = {}
    for r in Attendance.objects.filter(date=selected_date).values('section_id', 'status').annotate(cnt=Count('id')):
        att_counts_by_section.setdefault(r['section_id'], {})[r['status']] = r['cnt']

    sample_photos_by_section = {}
    sample_qs = (
        Student.objects.filter(is_active=True)
        .exclude(photo='')
        .exclude(photo=None)
        .only('id', 'name', 'photo', 'section_id')
    )
    for st in sample_qs:
        sec_id = st.section_id
        if sec_id and len(sample_photos_by_section.setdefault(sec_id, [])) < 4:
            sample_photos_by_section[sec_id].append(st)

    group_data = []
    from .utils import get_group_delete_impact
    for group in groups:
        code_upper = (group.code or '').upper().strip()
        theme = STREAM_THEMES.get(code_upper, {
            'color': group.color if group.color and group.color != '#374151' else '#1d4ed8',
            'bg': group.bg_color if group.bg_color and group.bg_color != '#f3f4f6' else '#eff6ff',
            'border': group.border_color if group.border_color and group.border_color != '#9ca3af' else '#3b82f6',
            'gradient': 'linear-gradient(135deg, #1d4ed8, #3b82f6)',
            'image': 'images/stream_mpc.jpg',
            'icon': group.icon or 'bi-grid-fill'
        })
        style = {
            'color': theme['color'],
            'bg': theme['bg'],
            'border': theme['border'],
            'gradient': theme['gradient'],
            'image': theme['image'],
            'icon': theme['icon'],
            'subjects': group.subjects_text or 'Maths, Physics, Chemistry'
        }
        sections = list(group.sections.all())
        section_count = len(sections)
        impact = get_group_delete_impact(group)

        # In-memory aggregation per group
        student_count = sum(student_counts_by_section.get(sec.pk, 0) for sec in sections)
        present_att = sum(att_counts_by_section.get(sec.pk, {}).get('P', 0) for sec in sections)
        absent_att = sum(att_counts_by_section.get(sec.pk, {}).get('A', 0) for sec in sections)
        total_att = present_att + absent_att
        att_pct = round(present_att / total_att * 100) if total_att else 0

        # Sample student photos across sections
        sample = []
        for sec in sections:
            sample.extend(sample_photos_by_section.get(sec.pk, []))
            if len(sample) >= 4:
                break
        sample = sample[:4]
        extra = max(0, student_count - len(sample))

        group_data.append({
            'group': group,
            'style': style,
            'sections': sections,
            'section_count': section_count,
            'student_count': student_count,
            'impact': impact,
            'att_pct': att_pct,
            'present_att': present_att,
            'absent_att': absent_att,
            'total_att': total_att,
            'sample_students': sample,
            'extra_students': extra,
        })

    return render(request, 'accounts/groups.html', {
        'group_data': group_data,
        'total_groups': groups.count(),
        'total_sections': total_sections,
        'total_students': total_students,
        'total_faculty': total_faculty,
        'selected_date': selected_date,
        'today': today,
        'q': q,
    })

@admin_required
def group_add(request):
    form = GroupForm(request.POST or None)
    if form.is_valid():
        form.save()
        messages.success(request, 'Group added.')
        return redirect('group_list')
    return render(request, 'accounts/group_form.html', {'form': form, 'title': 'Add Group'})

@admin_required
def group_edit(request, pk):
    obj = get_object_or_404(Group, pk=pk)
    form = GroupForm(request.POST or None, instance=obj)
    if form.is_valid():
        form.save()
        messages.success(request, 'Group updated.')
        return redirect('group_list')
    return render(request, 'accounts/group_form.html', {'form': form, 'title': 'Edit Group'})

@admin_required
@require_POST
def group_delete(request, pk):
    from django.db import transaction, IntegrityError
    from django.db.models import ProtectedError
    from accounts.utils import get_group_delete_impact
    from accounts.models import ActivityLog, LoginSession

    group = get_object_or_404(Group, pk=pk)
    impact = get_group_delete_impact(group)

    if not impact['can_delete']:
        sec_info = ", ".join(impact['sections_with_students']) if impact['sections_with_students'] else ""
        msg = (
            f'Cannot delete group "{group.name}": {impact["total_students"]} student(s) '
            f'({impact["active_students"]} active, {impact["inactive_students"]} inactive) '
            f'are assigned across sections: {sec_info}. Please reassign or remove all students first.'
        )
        messages.error(request, msg)
        return redirect('group_list')

    if impact['section_count'] > 0 and request.POST.get('confirm') != '1':
        messages.warning(
            request,
            f'Deleting group "{group.name}" requires confirmation because it has {impact["section_count"]} empty section(s).'
        )
        return redirect('group_list')

    group_name = group.name
    section_count = impact['section_count']
    try:
        with transaction.atomic():
            if section_count > 0:
                group.sections.all().delete()
            group.delete()

        try:
            session_id = request.session.get('login_session_id')
            login_session = LoginSession.objects.filter(pk=session_id).first() if session_id else None
            ActivityLog.objects.create(
                session=login_session,
                user=request.user,
                action=f'Deleted group: {group_name}' + (f' (and {section_count} section(s))' if section_count > 0 else ''),
                path=request.path,
                method=request.method,
            )
        except Exception:
            pass

        if section_count > 0:
            messages.success(request, f'Group "{group_name}" and its {section_count} empty section(s) deleted successfully.')
        else:
            messages.success(request, f'Group "{group_name}" deleted successfully.')
    except (ProtectedError, IntegrityError):
        messages.error(request, f'Could not delete group "{group_name}": Protected related objects exist.')
    except Exception:
        messages.error(request, f'Could not delete group "{group_name}": An unexpected error occurred.')

    return redirect('group_list')

@admin_required
def section_add(request):
    form = SectionForm(request.POST or None)
    if form.is_valid():
        form.save()
        messages.success(request, 'Section added.')
        return redirect('group_list')
    return render(request, 'accounts/section_form.html', {'form': form, 'title': 'Add Section'})

@admin_required
def section_edit(request, pk):
    obj = get_object_or_404(Section, pk=pk)
    form = SectionForm(request.POST or None, instance=obj)
    if form.is_valid():
        form.save()
        messages.success(request, 'Section updated.')
        return redirect('group_list')
    return render(request, 'accounts/section_form.html', {'form': form, 'title': 'Edit Section'})


@all_roles_required
def section_detail(request, pk):
    section = get_object_or_404(Section.objects.select_related('group', 'academic_year'), pk=pk)

    students = section.students.filter(is_active=True).order_by('name')
    total_students = students.count()

    faculty_list = section.faculty_members.select_related('user').all()

    # Today's attendance for this class
    from attendance.models import Attendance
    today = timezone.localdate()
    today_records = {
        att.student_id: att for att in Attendance.objects.filter(section=section, date=today)
    }
    today_pres = sum(1 for s in students if today_records.get(s.id) and today_records[s.id].status == 'P')
    today_abs = sum(1 for s in students if today_records.get(s.id) and today_records[s.id].status == 'A')
    today_unmarked = total_students - (today_pres + today_abs)
    today_attd_pct = round((today_pres / (today_pres + today_abs) * 100), 1) if (today_pres + today_abs) > 0 else 0.0

    return render(request, 'accounts/section_detail.html', {
        'section': section,
        'students': students,
        'total_students': total_students,
        'faculty_list': faculty_list,
        'today': today,
        'today_pres': today_pres,
        'today_abs': today_abs,
        'today_unmarked': today_unmarked,
        'today_attd_pct': today_attd_pct,
    })

@admin_required
@require_POST
def section_delete(request, pk):
    from django.db import transaction, IntegrityError
    from django.db.models import ProtectedError
    from accounts.models import ActivityLog, LoginSession

    sec = get_object_or_404(Section, pk=pk)
    sec_name = str(sec)
    student_qs = Student.objects.filter(section=sec)
    active_cnt = student_qs.filter(is_active=True).count()
    inactive_cnt = student_qs.filter(is_active=False).count()
    total_cnt = active_cnt + inactive_cnt

    if total_cnt > 0:
        messages.error(
            request,
            f'Cannot delete section "{sec_name}": {total_cnt} student(s) '
            f'({active_cnt} active, {inactive_cnt} inactive) '
            f'are assigned to this section. Please reassign or remove the students first.'
        )
        return redirect('group_list')

    try:
        with transaction.atomic():
            sec.delete()

        try:
            session_id = request.session.get('login_session_id')
            login_session = LoginSession.objects.filter(pk=session_id).first() if session_id else None
            ActivityLog.objects.create(
                session=login_session,
                user=request.user,
                action=f'Deleted section: {sec_name}',
                path=request.path,
                method=request.method,
            )
        except Exception:
            pass

        messages.success(request, f'Section "{sec_name}" deleted successfully.')
    except (ProtectedError, IntegrityError):
        messages.error(request, f'Could not delete section "{sec_name}": Protected related objects exist.')
    except Exception:
        messages.error(request, f'Could not delete section "{sec_name}": An unexpected error occurred.')

    return redirect('group_list')

@superuser_required
def user_list(request):
    users = User.objects.exclude(role='admin').order_by('role', 'username')
    return render(request, 'accounts/user_list.html', {'users': users})

@superuser_required
def user_add(request):
    form = UserForm(request.POST or None)
    if form.is_valid():
        form.save()
        messages.success(request, 'User created.')
        return redirect('user_list')
    return render(request, 'accounts/user_form.html', {'form': form, 'title': 'Add User'})

@superuser_required
def user_edit(request, pk):
    obj = get_object_or_404(User, pk=pk)
    form = UserForm(request.POST or None, instance=obj)
    if form.is_valid():
        form.save()
        messages.success(request, 'User updated.')
        return redirect('user_list')
    return render(request, 'accounts/user_form.html', {'form': form, 'title': 'Edit User'})

@superuser_required
@require_POST
def user_toggle(request, pk):
    obj = get_object_or_404(User, pk=pk)
    obj.is_active = not obj.is_active
    obj.save()
    messages.success(request, f"User {'enabled' if obj.is_active else 'disabled'}.")
    return redirect('user_list')

@superuser_required
def user_reset_password(request, pk):
    obj = get_object_or_404(User, pk=pk)
    if request.method == 'POST':
        new_pass = request.POST.get('password', '').strip()
        if not new_pass:
            messages.error(request, 'Password cannot be blank.')
            return render(request, 'accounts/reset_password.html', {'obj': obj})
        from django.contrib.auth.password_validation import validate_password
        from django.core.exceptions import ValidationError
        try:
            validate_password(new_pass, user=obj)
        except ValidationError as e:
            for err in e.messages:
                messages.error(request, err)
            return render(request, 'accounts/reset_password.html', {'obj': obj})

        obj.set_password(new_pass)
        obj.save()
        messages.success(request, 'Password reset successfully.')
        return redirect('user_list')
    return render(request, 'accounts/reset_password.html', {'obj': obj})
