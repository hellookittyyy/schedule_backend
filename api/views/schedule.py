from django.db import transaction
from rest_framework import status, viewsets, filters
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from django_filters.rest_framework import DjangoFilterBackend
from api.exceptions import InvalidCalendar
from api.models import Semester, TimeSlot, SemesterConstraint, Lesson, PublishedLesson
from api.serializers import SemesterSerializer, TimeSlotSerializer, SemesterConstraintSerializer, LessonSerializer
from api.serializers.schedule import PublishedLessonSerializer
from api.filters import LessonFilter, PublishedLessonFilter
from api.permissions import ConstraintAccess
from api.services.calendar import validate_config
from api.services.scheduling.django_adapter import feasibility_issues
from api.services.scheduling.lesson_rules import slot_report

class SemesterViewSet(viewsets.ModelViewSet):
    queryset = Semester.objects.all()
    serializer_class = SemesterSerializer

    @action(detail=True, methods=['get'])
    def slots(self, request, pk=None):
        semester = self.get_object()
        slots = semester.timeslots.all()
        serializer = TimeSlotSerializer(slots, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['get'])
    def feasibility(self, request, pk=None):
        semester = self.get_object()
        return Response(
            {'semester': semester.id, 'issues': feasibility_issues(semester)}
        )

    @action(detail=True, methods=['post'])
    def set_current(self, request, pk=None):
        semester = self.get_object()
        semester.is_current = True
        semester.save()
        return Response({'status': 'semester set as current', 'is_current': True})
    
    @action(detail=False, methods=['get'])
    def current(self, request):
        semester = Semester.objects.filter(is_current=True).first()
        if not semester:
            semester = Semester.objects.order_by('-start_date').first()
        
        if semester:
            serializer = self.get_serializer(semester)
            return Response(serializer.data)
        return Response({'detail': 'No semesters found'}, status=status.HTTP_404_NOT_FOUND)
        
    @action(detail=True, methods=['post'])
    def sync_slots(self, request, pk=None):
        semester = self.get_object()
        force = bool(request.data.get('force_delete', False))

        errors = validate_config(
            semester.configuration, semester.start_date, semester.end_date
        )
        if errors:
            raise InvalidCalendar(errors)

        # Перевірка на наявність розкладу, щоб не видалити випадково
        if not force and Lesson.objects.filter(study_plan__semester=semester).exists():
            return Response(
                {
                    "detail": "Розклад вже існує. Підтвердіть видалення розкладу.",
                    "code": "schedule_exists",
                },
                status=status.HTTP_409_CONFLICT,
            )

        try:
            semester.synchronize_slots(force_delete=force)
        except ValueError as e:
            return Response(
                {"detail": str(e), "code": "schedule_exists"},
                status=status.HTTP_409_CONFLICT,
            )

        return Response({'status': 'success', 'created': semester.timeslots.count()})

class TimeSlotViewSet(viewsets.ModelViewSet):
    queryset = TimeSlot.objects.all()
    serializer_class = TimeSlotSerializer
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['semester', 'week_type', 'day_of_week', 'period_number', 'is_available']
    ordering_fields = ['date', 'start_time', 'period_number']

class SemesterConstraintViewSet(viewsets.ModelViewSet):
    queryset = SemesterConstraint.objects.all()
    serializer_class = SemesterConstraintSerializer
    permission_classes = [ConstraintAccess]
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ['semester', 'teacher', 'group', 'stream', 'room', 'is_active']

class LessonViewSet(viewsets.ModelViewSet):
    queryset = Lesson.objects.select_related(
        'time_slot',
        'room',
        'study_plan__subject',
        'study_plan__teacher',
        'study_plan__group',
        'study_plan__stream',
        'study_plan__class_type',
    )
    serializer_class = LessonSerializer
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['study_plan', 'time_slot', 'room', 'is_locked']
    ordering_fields = ['time_slot__date', 'time_slot__start_time']
    filterset_class = LessonFilter

    def _public(self):
        user = self.request.user
        return not (user and user.is_authenticated and user.is_staff)

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if self._public():
            self.filterset_class = PublishedLessonFilter

    def get_queryset(self):
        if self._public():
            return PublishedLesson.objects.select_related(
                'time_slot',
                'room',
                'study_plan__subject',
                'study_plan__teacher',
                'study_plan__group',
                'study_plan__stream',
                'study_plan__class_type',
            )
        return super().get_queryset()

    def get_serializer_class(self):
        return PublishedLessonSerializer if self._public() else LessonSerializer

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @action(detail=True, methods=['get'])
    def slots(self, request, pk=None):
        if self._public():
            raise NotFound()
        return Response(slot_report(self.get_object()))