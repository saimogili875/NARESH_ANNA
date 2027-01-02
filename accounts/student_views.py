import logging
import secrets
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.sessions.models import Session
from django.http import HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from students.models import Student
from .models import LoginLog, LoginSession, User, get_client_ip, parse_user_agent
from .views import get_cooloff_message

logger = logging.getLogger(__name__)


def complete_student_login(request, user):
    """Log in a student user and enforce a single active session."""
    old_session_key = user.active_session_key
    if old_session_key:
        Session.objects.filter(session_key=old_session_key).delete()
    LoginSession.objects.filter(user=user, is_active=True).update(
        is_active=False,
        logout_time=timezone.now(),
    )

    login(request, user)
    if not request.session.session_key:
        request.session.save()

    user.active_session_key = request.session.session_key or ''
    user.save(update_fields=['active_session_key'])

    ip_addr = get_client_ip(request)
    ua_raw = request.META.get('HTTP_USER_AGENT', '')
    device_str = parse_user_agent(ua_raw)

    session_obj = LoginSession.objects.create(
        user=user,
        ip_address=ip_addr,
        device_info=device_str,
        user_agent_raw=ua_raw,
        login_role=user.role,
    )
    LoginLog.objects.create(
        username=user.username,
        user=user,
        status=LoginLog.STATUS_SUCCESS,
        failure_reason='',
        ip_address=ip_addr,
        device_info=device_str,
        user_agent_raw=ua_raw,
    )
    request.session['login_session_id'] = session_obj.pk


def _post_login_redirect(request, user, next_url=''):
    if user.must_change_password:
        return redirect('exam_change_password')
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(next_url)
    return redirect('exam_home')


def student_login_view(request):
    if request.user.is_authenticated:
        if getattr(request.user, 'role', '') == User.ROLE_STUDENT:
            return _post_login_redirect(request, request.user)
        if getattr(request.user, 'role', '') == User.ROLE_FACULTY:
            return redirect('/attendance/')
        return redirect('dashboard')

    next_url = request.POST.get('next') or request.GET.get('next', '')
    admission_number = ''
    google_enabled = bool(getattr(settings, 'GOOGLE_OAUTH_CLIENT_ID', ''))

    if request.method == 'POST':
        admission_number = request.POST.get('admission_number', '').strip()
        password = request.POST.get('password', '')
        ip_addr = get_client_ip(request)
        ua_raw = request.META.get('HTTP_USER_AGENT', '')
        device_str = parse_user_agent(ua_raw)

        if not admission_number or not password:
            messages.warning(request, 'Please enter both admission number and password.')
            return render(request, 'exams/login.html', {
                'admission_number': admission_number,
                'next': next_url,
                'google_enabled': google_enabled,
            })

        student = (
            Student.objects.select_related('user')
            .filter(admission_number__iexact=admission_number, is_active=True)
            .first()
        )
        linked_user = student.user if student else None
        auth_username = linked_user.username if linked_user else admission_number

        if linked_user and linked_user.is_blocked_by_admin:
            msg = 'Your account has been blocked by admin. Contact admin for more details.'
            if linked_user.blocked_reason:
                msg += f' Reason: {linked_user.blocked_reason}'
            LoginLog.objects.create(
                username=auth_username,
                user=linked_user,
                status=LoginLog.STATUS_BLOCKED,
                failure_reason=f'Account blocked by admin ({linked_user.blocked_reason or "No reason specified"})',
                ip_address=ip_addr,
                device_info=device_str,
                user_agent_raw=ua_raw,
            )
            messages.error(request, msg)
            return render(request, 'exams/login.html', {
                'admission_number': admission_number,
                'next': next_url,
                'google_enabled': google_enabled,
            })

        from axes.handlers.proxy import AxesProxyHandler
        if AxesProxyHandler.is_locked(request, credentials={'username': auth_username}):
            messages.error(request, get_cooloff_message(request, auth_username))
            return render(request, 'exams/login.html', {
                'admission_number': admission_number,
                'next': next_url,
                'google_enabled': google_enabled,
            }, status=429)

        user = None
        if linked_user and linked_user.role == User.ROLE_STUDENT:
            user = authenticate(request, username=linked_user.username, password=password)

        if user:
            complete_student_login(request, user)
            return _post_login_redirect(request, user, next_url=next_url)

        LoginLog.objects.create(
            username=auth_username,
            user=linked_user,
            status=LoginLog.STATUS_FAILED,
            failure_reason='Invalid admission number or password',
            ip_address=ip_addr,
            device_info=device_str,
            user_agent_raw=ua_raw,
        )
        if AxesProxyHandler.is_locked(request, credentials={'username': auth_username}):
            messages.error(request, get_cooloff_message(request, auth_username))
            return render(request, 'exams/login.html', {
                'admission_number': admission_number,
                'next': next_url,
                'google_enabled': google_enabled,
            }, status=429)

        messages.error(request, 'Invalid admission number or password.')

    return render(request, 'exams/login.html', {
        'admission_number': admission_number,
        'next': next_url,
        'google_enabled': google_enabled,
    })


def student_google_login(request):
    client_id = getattr(settings, 'GOOGLE_OAUTH_CLIENT_ID', '')
    client_secret = getattr(settings, 'GOOGLE_OAUTH_CLIENT_SECRET', '')
    if not client_id or not client_secret:
        messages.error(request, 'Google Sign-In is not configured. Please use your admission number and password.')
        return redirect('exam_login')

    state = secrets.token_urlsafe(24)
    request.session['google_oauth_state'] = state
    redirect_uri = request.build_absolute_uri(reverse('exam_google_callback'))
    params = urlencode({
        'client_id': client_id,
        'redirect_uri': redirect_uri,
        'response_type': 'code',
        'scope': 'openid email profile',
        'state': state,
        'prompt': 'select_account',
    })
    return redirect(f'https://accounts.google.com/o/oauth2/v2/auth?{params}')


def student_google_callback(request):
    client_id = getattr(settings, 'GOOGLE_OAUTH_CLIENT_ID', '')
    client_secret = getattr(settings, 'GOOGLE_OAUTH_CLIENT_SECRET', '')
    if not client_id or not client_secret:
        messages.error(request, 'Google Sign-In is not configured.')
        return redirect('exam_login')

    expected_state = request.session.pop('google_oauth_state', None)
    returned_state = request.GET.get('state', '')
    code = request.GET.get('code', '')

    if not expected_state or not returned_state or not secrets.compare_digest(expected_state, returned_state):
        messages.error(request, 'Invalid Google Sign-In state. Please try again.')
        return redirect('exam_login')

    if not code:
        messages.error(request, 'Google Sign-In was cancelled or failed.')
        return redirect('exam_login')

    redirect_uri = request.build_absolute_uri(reverse('exam_google_callback'))
    try:
        token_resp = requests.post(
            'https://oauth2.googleapis.com/token',
            data={
                'code': code,
                'client_id': client_id,
                'client_secret': client_secret,
                'redirect_uri': redirect_uri,
                'grant_type': 'authorization_code',
            },
            timeout=10,
        )
        token_resp.raise_for_status()
        access_token = token_resp.json().get('access_token', '')
        if not access_token:
            raise ValueError('Missing access_token')

        userinfo_resp = requests.get(
            'https://openidconnect.googleapis.com/v1/userinfo',
            headers={'Authorization': f'Bearer {access_token}'},
            timeout=10,
        )
        userinfo_resp.raise_for_status()
        userinfo = userinfo_resp.json()
    except Exception as exc:
        logger.warning('Google OAuth token/userinfo exchange failed: %s', exc)
        messages.error(request, 'Could not verify your Google account. Please try again.')
        return redirect('exam_login')

    email = (userinfo.get('email') or '').strip().lower()
    email_verified = bool(userinfo.get('email_verified'))
    if not email or not email_verified:
        messages.error(request, 'Your Google email must be verified to sign in.')
        return redirect('exam_login')

    # Strictly match an existing active student with this saved email — no self sign-up
    matches = list(
        Student.objects.select_related('user')
        .filter(email__iexact=email, is_active=True)[:2]
    )
    if len(matches) != 1:
        messages.error(request, 'No active student account is linked to this Google email. Self sign-up is disabled.')
        return redirect('exam_login')

    student = matches[0]
    user = student.user
    if not user or not user.is_active or user.role != User.ROLE_STUDENT:
        messages.error(request, 'No active student account is linked to this Google email.')
        return redirect('exam_login')

    if user.is_blocked_by_admin:
        messages.error(request, 'Your account has been blocked by admin. Contact admin for more details.')
        return redirect('exam_login')

    complete_student_login(request, user)
    return _post_login_redirect(request, user)


@login_required(login_url='/exam/login/')
def student_change_password_view(request):
    if getattr(request.user, 'role', '') != User.ROLE_STUDENT:
        return HttpResponseForbidden('Forbidden')

    form = PasswordChangeForm(request.user, request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)
        if not request.session.session_key:
            request.session.save()
        user.must_change_password = False
        user.active_session_key = request.session.session_key or ''
        user.save(update_fields=['must_change_password', 'active_session_key'])
        messages.success(request, 'Password updated successfully.')
        return redirect('exam_home')

    return render(request, 'exams/change_password.html', {
        'form': form,
        'forced': request.user.must_change_password,
    })


def student_logout_view(request):
    session_id = request.session.get('login_session_id')
    if session_id:
        LoginSession.objects.filter(pk=session_id, is_active=True).update(
            is_active=False,
            logout_time=timezone.now(),
        )
    if request.user.is_authenticated and getattr(request.user, 'role', '') == User.ROLE_STUDENT:
        current_key = request.session.session_key or ''
        if current_key and request.user.active_session_key == current_key:
            request.user.active_session_key = ''
            request.user.save(update_fields=['active_session_key'])
    logout(request)
    return redirect('exam_login')


@login_required(login_url='/exam/login/')
def student_exam_home(request):
    if getattr(request.user, 'role', '') != User.ROLE_STUDENT:
        return HttpResponseForbidden('Forbidden')

    from datetime import timedelta
    student = getattr(request.user, 'student_profile', None)
    from exams.models import ExamAttempt, OnlineExam
    from exams.student_views import _finalize_attempt_submission, get_exams_for_student, get_visible_dpps_for_student

    dpps = get_visible_dpps_for_student(student)
    exams = list(get_exams_for_student(student))
    now = timezone.now()

    attempts_map = {}
    if student:
        for att in ExamAttempt.objects.filter(student=student, online_exam__in=exams):
            if att.status == ExamAttempt.STATUS_IN_PROGRESS and now >= att.server_end_time:
                _finalize_attempt_submission(att, auto_submitted=True)
            attempts_map[att.online_exam_id] = att

    exit_exam_rows = []
    exam_rows = []
    submitted_attempt_ids = []

    for ex in exams:
        att = attempts_map.get(ex.pk)
        if att and att.status == ExamAttempt.STATUS_SUBMITTED:
            submitted_attempt_ids.append(att.pk)

        if ex.exam_type == OnlineExam.TYPE_EXIT:
            if att and att.status == ExamAttempt.STATUS_SUBMITTED:
                state = 'released' if ex.result_released else 'submitted'
            elif att and att.status == ExamAttempt.STATUS_IN_PROGRESS:
                state = 'in_progress'
            elif now < ex.window_start:
                state = 'upcoming'
            else:
                late_cutoff = min(ex.window_start + timedelta(minutes=ex.late_entry_minutes), ex.window_end)
                state = 'open' if now <= late_cutoff else 'missed'

            exit_exam_rows.append({
                'exam': ex,
                'attempt': att,
                'state': state,
                'start_iso': ex.window_start.isoformat(),
            })
        else:
            exam_rows.append({'exam': ex, 'attempt': att})

    return render(request, 'exams/home.html', {
        'student': student,
        'dpps': dpps,
        'exit_exam_rows': exit_exam_rows,
        'exam_rows': exam_rows,
        'submitted_attempt_ids': submitted_attempt_ids,
    })
