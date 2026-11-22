from django.urls import path
from . import views

urlpatterns = [
    path('', views.landing_view, name='landing'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('dashboard/recent-admissions/', views.dashboard_recent_admissions, name='dashboard_recent_admissions'),
    path('dashboard/transactions/', views.dashboard_transactions, name='dashboard_transactions'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),

    # Academic structure
    path('groups/', views.group_list, name='group_list'),
    path('groups/add/', views.group_add, name='group_add'),
    path('groups/<int:pk>/edit/', views.group_edit, name='group_edit'),
    path('groups/<int:pk>/delete/', views.group_delete, name='group_delete'),
    path('sections/add/', views.section_add, name='section_add'),
    path('sections/<int:pk>/', views.section_detail, name='section_detail'),
    path('classes/<int:pk>/', views.section_detail, name='class_detail'),
    path('sections/<int:pk>/edit/', views.section_edit, name='section_edit'),
    path('sections/<int:pk>/delete/', views.section_delete, name='section_delete'),

    # Users & Logs
    path('users/', views.user_list, name='user_list'),
    path('users/add/', views.user_add, name='user_add'),
    path('users/<int:pk>/edit/', views.user_edit, name='user_edit'),
    path('users/<int:pk>/toggle/', views.user_toggle, name='user_toggle'),
    path('users/<int:pk>/reset-password/', views.user_reset_password, name='user_reset_password'),
    path('login-logs/', views.login_logs_view, name='login_logs'),
]
