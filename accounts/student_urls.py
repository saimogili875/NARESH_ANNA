from django.urls import path
from exams import student_views as exam_student_views
from . import student_views

urlpatterns = [
    path('', student_views.student_exam_home, name='exam_home'),
    path('login/', student_views.student_login_view, name='exam_login'),
    path('logout/', student_views.student_logout_view, name='exam_logout'),
    path('change-password/', student_views.student_change_password_view, name='exam_change_password'),
    path('google-login/', student_views.student_google_login, name='exam_google_login'),
    path('google-callback/', student_views.student_google_callback, name='exam_google_callback'),
    path('dpps/', exam_student_views.student_dpp_list, name='exam_dpp_list'),
    path('dpps/<int:pk>/', exam_student_views.student_dpp_detail, name='exam_dpp_detail'),
    path('my-photo/', exam_student_views.student_my_photo, name='exam_my_photo'),
    path('question-image/<int:pk>/', exam_student_views.student_question_image, name='exam_question_image'),
    path('<int:pk>/instructions/', exam_student_views.student_exam_instructions, name='exam_instructions'),
    path('<int:pk>/waiting-room/', exam_student_views.student_exam_waiting_room, name='exam_waiting_room'),
    path('<int:pk>/waiting-room/status/', exam_student_views.student_exam_waiting_status, name='exam_waiting_status'),
    path('take/<int:pk>/', exam_student_views.student_exam_take, name='exam_take'),
    path('take/<int:pk>/autosave/', exam_student_views.student_exam_autosave, name='exam_autosave'),
    path('take/<int:pk>/tab-switch/', exam_student_views.student_exam_tab_switch, name='exam_tab_switch'),
    path('take/<int:pk>/submit/', exam_student_views.student_exam_submit, name='exam_submit'),
    path('results/<int:pk>/', exam_student_views.student_exam_result, name='exam_result'),
    path('results/<int:pk>/analytics/', exam_student_views.student_exam_analytics, name='exam_result_analytics'),
    path('analysis/', exam_student_views.student_overall_analysis, name='exam_overall_analysis'),
]
