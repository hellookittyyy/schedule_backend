from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    GroupViewSet, StreamViewSet, SubjectViewSet, TeacherViewSet, 
    RoomViewSet, RoomTypeViewSet, SemesterViewSet, TimeSlotViewSet, 
    ClassTypeViewSet, StudyPlanViewSet, SemesterConstraintViewSet, LessonViewSet
)
from api.views.generation import GenerateScheduleView, GenerationRunViewSet
from api.views.dashboard import DashboardStatsView
from api.views.auth import LoginView, LogoutView, MeView
from api.views.versions import ScheduleVersionViewSet
from api.views.ical import ical_group, ical_teacher

router = DefaultRouter()
router.register(r'groups', GroupViewSet, basename='group')
router.register(r'streams', StreamViewSet, basename='stream')
router.register(r'subjects', SubjectViewSet, basename='subject')
router.register(r'teachers', TeacherViewSet, basename='teacher')
router.register(r'rooms', RoomViewSet, basename='room')
router.register(r'room_types', RoomTypeViewSet, basename='room_type')
router.register(r'semesters', SemesterViewSet, basename='semester')
router.register(r'timeslots', TimeSlotViewSet, basename='timeslot')
router.register(r'class_types', ClassTypeViewSet, basename='class_type')
# Alias kept for existing clients; separate basename keeps reverse() unambiguous.
router.register(r'class-types', ClassTypeViewSet, basename='classtype')
router.register(r'study_plans', StudyPlanViewSet, basename='studyplan')
router.register(r'semester_constraints', SemesterConstraintViewSet, basename='semesterconstraint')
router.register(r'lessons', LessonViewSet, basename='lesson')
router.register(r'generation_runs', GenerationRunViewSet, basename='generation_run')
router.register(r'schedule_versions', ScheduleVersionViewSet, basename='schedule_version')


urlpatterns = [
    path('', include(router.urls)),
    path('generate-schedule/', GenerateScheduleView.as_view(), name='generate-schedule'),
    path('stats/', DashboardStatsView.as_view(), name='dashboard-stats'),
    path('auth/login/', LoginView.as_view(), name='auth-login'),
    path('auth/logout/', LogoutView.as_view(), name='auth-logout'),
    path('auth/me/', MeView.as_view(), name='auth-me'),
    path('ical/group/<int:pk>.ics', ical_group, name='ical-group'),
    path('ical/teacher/<int:pk>.ics', ical_teacher, name='ical-teacher'),
]