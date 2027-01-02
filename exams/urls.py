from django.urls import path
from . import batch_analysis_views, views

urlpatterns = [
    path('batches/', views.batch_list, name='exams_admin_batches'),
    path('batches/create/', views.batch_builder, name='exams_admin_batch_create'),
    path('batches/<int:pk>/edit/', views.batch_builder, name='exams_admin_batch_edit'),
    path('batches/<int:pk>/analysis/', batch_analysis_views.batch_analysis, name='exams_admin_batch_analysis'),
    path('batches/<int:pk>/create-accounts/', views.batch_create_accounts_excel, name='exams_admin_batch_create_accounts'),
    path('api/sections/', views.api_sections_for_group, name='exams_admin_api_sections'),
    path('api/students/', views.api_students_for_section, name='exams_admin_api_students'),
    path('api/subjects/add/', views.api_subject_create, name='exams_admin_api_subject_add'),

    path('chapters/', views.chapter_list_create, name='exams_admin_chapters'),
    path('questions/', views.question_list, name='exams_admin_questions'),
    path('questions/add/', views.question_create, name='exams_admin_question_add'),
    path('questions/<int:pk>/edit/', views.question_edit, name='exams_admin_question_edit'),
    path('questions/upload/', views.question_upload_preview, name='exams_admin_question_upload'),
    path('questions/upload/template/', views.question_upload_template, name='exams_admin_question_template'),

    path('dpps/', views.dpp_list, name='exams_admin_dpps'),
    path('dpps/add/', views.dpp_create_edit, name='exams_admin_dpp_add'),
    path('dpps/<int:pk>/edit/', views.dpp_create_edit, name='exams_admin_dpp_edit'),
    path('dpps/<int:pk>/quick-add/', views.dpp_quick_add_question, name='exams_admin_dpp_quick_add'),
    path('dpps/bulk-action/', views.dpp_bulk_action, name='exams_admin_dpp_bulk_action'),

    path('templates/', views.template_list, name='exams_admin_templates'),
    path('templates/seed-jee-main/', views.template_seed_jee_main, name='exams_admin_template_seed_jee'),
    path('templates/add/', views.template_create_edit, name='exams_admin_template_add'),
    path('templates/<int:pk>/edit/', views.template_create_edit, name='exams_admin_template_edit'),

    path('online-exams/', views.online_exam_list, name='exams_admin_online_exams'),
    path('online-exams/add/', views.online_exam_create_edit, name='exams_admin_online_exam_add'),
    path('online-exams/<int:pk>/edit/', views.online_exam_create_edit, name='exams_admin_online_exam_edit'),
    path('online-exams/<int:pk>/questions/', views.online_exam_questions, name='exams_admin_online_exam_questions'),
    path('online-exams/<int:pk>/questions/quick-add/', views.online_exam_quick_add_question, name='exams_admin_online_exam_quick_add'),
    path('online-exams/<int:pk>/questions/upload/', views.online_exam_upload_questions, name='exams_admin_online_exam_upload'),
    path('online-exams/<int:pk>/questions/import-dpp/', views.online_exam_import_dpp, name='exams_admin_online_exam_import_dpp'),
    path('online-exams/<int:pk>/publish/', views.online_exam_publish, name='exams_admin_online_exam_publish'),
    path('online-exams/<int:pk>/preview/', views.online_exam_preview, name='exams_admin_online_exam_preview'),
    path('online-exams/<int:pk>/results/', views.online_exam_results, name='exams_admin_online_exam_results'),
]
