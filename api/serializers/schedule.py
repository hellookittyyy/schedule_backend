from django.db import transaction
from rest_framework import serializers
from api.exceptions import (
    ScheduleExists,
    LessonConflict,
    ConstraintViolation,
    InvalidCalendar,
)
from api.models import Semester, TimeSlot, SemesterConstraint, Lesson, StudyPlan, Room, PublishedLesson
from api.services.calendar import slot_inputs, validate_config
from api.services.scheduling.django_adapter import parse_constraint
from api.services.scheduling.ledger import CONFLICT, CONSTRAINT, Violation
from api.services.scheduling.lesson_rules import check_move

class TimeSlotSerializer(serializers.ModelSerializer):
    class Meta:
        model = TimeSlot
        fields = [
            'id', 'semester', 'date', 'start_time', 'end_time', 
            'period_number', 'week_type', 'day_of_week', 'day_name', 'is_available'
        ]

class RoomSerializer(serializers.ModelSerializer):
    class Meta:
        model = Room
        fields = ['id', 'title', 'building', 'capacity']

class StudyPlanDepthSerializer(serializers.ModelSerializer):
    """Серіалізатор для детального відображення даних навчального плану"""
    subject = serializers.CharField(source='subject.name')
    teacher = serializers.CharField(source='teacher.name')
    group = serializers.CharField(source='group.name', allow_null=True)
    stream = serializers.CharField(source='stream.name', allow_null=True)
    class_type = serializers.CharField(source='class_type.name')
    is_exam = serializers.BooleanField(source='class_type.is_exam', read_only=True)
    
    class Meta:
        model = StudyPlan
        fields = [
            'id', 'subject', 'teacher', 'group', 'stream', 'class_type', 'is_exam', 'duration',
            'group_id', 'stream_id', 'teacher_id', 'subject_id', 'class_type_id',
        ]


class SemesterSerializer(serializers.ModelSerializer):
    generation_config = serializers.JSONField(write_only=True, required=False)
    confirm_schedule_deletion = serializers.BooleanField(write_only=True, required=False, default=False)

    class Meta:
        model = Semester
        fields = [
            'id', 'name', 'start_date', 'end_date', 'configuration',
            'generation_config', 'confirm_schedule_deletion', 'is_current',
        ]
        read_only_fields = ['configuration']

    def validate(self, attrs):
        instance = self.instance
        changed_keys = {'generation_config', 'start_date', 'end_date'} & attrs.keys()
        if instance is not None and not changed_keys:
            return attrs

        if 'generation_config' in attrs:
            config = attrs['generation_config']
        elif instance is not None:
            config = instance.configuration
        else:
            config = {}
        start_date = attrs.get('start_date', instance.start_date if instance else None)
        end_date = attrs.get('end_date', instance.end_date if instance else None)

        errors = validate_config(config, start_date, end_date)
        if errors:
            raise InvalidCalendar(errors)
        return attrs

    def create(self, validated_data):
        validated_data.pop('confirm_schedule_deletion', False)
        config = validated_data.pop('generation_config', {})
        validated_data['configuration'] = config

        semester = super().create(validated_data)

        if config:
            semester.synchronize_slots()

        return semester

    def _slot_inputs(self, instance, validated_data, config, has_config):
        """Slot-affecting inputs: dates plus the normalised calendar keys."""
        if has_config:
            new_config = config
        else:
            new_config = instance.configuration

        return (
            validated_data.get('start_date', instance.start_date),
            validated_data.get('end_date', instance.end_date),
            slot_inputs(new_config),
        )

    def update(self, instance, validated_data):
        confirm = validated_data.pop('confirm_schedule_deletion', False)
        has_config = 'generation_config' in validated_data
        config = validated_data.pop('generation_config', None)

        old_inputs = (
            instance.start_date,
            instance.end_date,
            slot_inputs(instance.configuration),
        )
        new_inputs = self._slot_inputs(instance, validated_data, config, has_config)
        resync = old_inputs != new_inputs

        if has_config:
            validated_data['configuration'] = config or {}

        if not resync:
            return super().update(instance, validated_data)

        lessons = Lesson.objects.filter(study_plan__semester=instance)
        if lessons.exists():
            if not confirm:
                # Нічого не зберігаємо: дати, слоти й заняття лишаються як були.
                raise ScheduleExists()

            with transaction.atomic():
                deleted_count = lessons.delete()[0]
                instance = super().update(instance, validated_data)
                instance.synchronize_slots(force_delete=True)
                instance.deleted_lessons = deleted_count
            return instance

        instance = super().update(instance, validated_data)
        instance.synchronize_slots()
        return instance

    def to_representation(self, instance):
        data = super().to_representation(instance)
        deleted_lessons = getattr(instance, 'deleted_lessons', None)
        if deleted_lessons is not None:
            data['deleted_lessons'] = deleted_lessons
        return data


class SemesterConstraintSerializer(serializers.ModelSerializer):
    teacher_name = serializers.CharField(source='teacher.name', read_only=True)
    group_name = serializers.CharField(source='group.name', read_only=True)
    stream_name = serializers.CharField(source='stream.name', read_only=True)
    room_name = serializers.CharField(source='room.title', read_only=True)

    class Meta:
        model = SemesterConstraint
        fields = [
            'id', 'semester', 
            'teacher', 'teacher_name',
            'group', 'group_name',
            'stream', 'stream_name',
            'room', 'room_name',
            'configuration', 'is_active'
        ]

    def validate(self, data):
        instance = self.instance

        def effective(key):
            if key in data:
                return data[key]
            if instance is not None:
                return getattr(instance, key)
            return None

        semester = effective('semester')
        teacher = effective('teacher')
        group = effective('group')
        stream = effective('stream')
        room = effective('room')
        configuration = effective('configuration')
        if configuration is None:
            configuration = {}
        is_active = effective('is_active')

        entities = [teacher, group, stream, room]
        set_count = sum(1 for e in entities if e is not None)

        config_type = configuration.get('type') if isinstance(configuration, dict) else None

        SPECIAL_TYPES = ['sequential_lessons']

        if set_count == 0 and config_type not in SPECIAL_TYPES:
            raise serializers.ValidationError("Необхідно вказати хоча б одну сутність (викладач, група, потік або аудиторія).")

        if set_count > 1:
            raise serializers.ValidationError("Можна вказати лише одну сутність.")

        if semester is not None:
            candidate = SemesterConstraint(
                id=instance.id if instance else None,
                semester=semester,
                teacher=teacher,
                group=group,
                stream=stream,
                room=room,
                configuration=configuration,
                is_active=is_active,
            )
            plan_ids = set(
                StudyPlan.objects.filter(semester=semester).values_list('id', flat=True)
            )
            parse_constraint(candidate, plan_ids)

        return data


class LessonSerializer(serializers.ModelSerializer):
    time_slot_details = TimeSlotSerializer(source='time_slot', read_only=True)
    study_plan_details = StudyPlanDepthSerializer(source='study_plan', read_only=True)
    room_details = RoomSerializer(source='room', read_only=True)

    class Meta:
        model = Lesson
        fields = [
            'id', 
            'is_locked',
            'time_slot',       
            'study_plan',
            'room',
            'time_slot_details', 
            'study_plan_details',
            'room_details',
        ]
        validators = []

    def validate(self, attrs):
        instance = self.instance
        if instance is not None:
            if 'study_plan' in attrs and attrs['study_plan'] != instance.study_plan:
                raise serializers.ValidationError({
                    'study_plan': ['Навчальний план заняття змінювати не можна'],
                })
            moving = (
                'time_slot' in attrs and attrs['time_slot'] != instance.time_slot
            ) or ('room' in attrs and attrs['room'] != instance.room)
            if not moving:
                return attrs
            if instance.is_locked:
                raise LessonConflict([
                    Violation(
                        'lesson_locked',
                        CONFLICT,
                        'Заняття закріплене: спершу зніміть закріплення',
                    ),
                ])
            if (
                'room' in attrs
                and attrs['room'] is None
                and 'time_slot' not in attrs
            ):
                attrs['room'] = None
                return attrs
            study_plan = instance.study_plan
            slot = attrs.get('time_slot', instance.time_slot)
            current_room = instance.room
            exclude = instance.id
        else:
            study_plan = attrs['study_plan']
            slot = attrs.get('time_slot')
            current_room = None
            exclude = None

        requested_room = attrs.get('room') if 'room' in attrs else None
        if slot is None:
            attrs['room'] = None
            return attrs

        result = check_move(
            study_plan=study_plan,
            slot=slot,
            current_room=current_room,
            requested_room=requested_room,
            exclude_lesson_id=exclude,
        )
        conflicts = [v for v in result.violations if v.level == CONFLICT]
        if conflicts:
            raise LessonConflict(conflicts)
        constraints = [v for v in result.violations if v.level == CONSTRAINT]
        if constraints and self.initial_data.get('confirm_constraints') is not True:
            raise ConstraintViolation(constraints)
        attrs['room'] = result.room
        return attrs


class PublishedLessonSerializer(LessonSerializer):
    class Meta(LessonSerializer.Meta):
        model = PublishedLesson
        read_only_fields = list(LessonSerializer.Meta.fields)
