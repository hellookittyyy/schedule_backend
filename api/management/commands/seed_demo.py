import math
import random
import time
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from api.management.demo_curriculum import (
    CLASS_TYPE,
    LESSONS_PER_SUBJECT,
    PREFIX,
    ROOM_TYPE,
    SIZE_GROUPS,
    SUBJECT_NAMES,
    SUBJECTS_PER_STREAM,
)
from api.models import (
    ClassType,
    Group,
    Room,
    RoomType,
    Semester,
    SemesterConstraint,
    Stream,
    StudyPlan,
    Subject,
    Teacher,
)
from api.services.generator import ScheduleGenerator
from api.services.scheduling.django_adapter import feasibility_issues

SEMESTER_CONFIG = {
    "time_schedule": [
        ["08:30", "09:50"],
        ["10:10", "11:30"],
        ["11:50", "13:10"],
        ["13:30", "14:50"],
        ["15:10", "16:30"],
        ["16:40", "18:00"],
    ],
    "weekends": ["Sunday"],
    "dates_excluded": ["2027-03-08", "2027-05-01"],
    "dates_included": ["2027-05-09"],
    "day_time_excluded": {"Wednesday": [6]},
    "date_time_excluded": {},
}


class Command(BaseCommand):
    help = "Створює відтворювані демонстраційні дані (семестр, групи, плани)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--size",
            choices=["small", "medium", "large"],
            default="small",
            help="Кількість груп: small 6, medium 15, large 30.",
        )
        parser.add_argument("--seed", type=int, default=1, help="Зерно генератора.")
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Видалити раніше створені демо-дані перед наповненням.",
        )
        parser.add_argument(
            "--generate",
            action="store_true",
            help="Одразу згенерувати розклад для демо-семестру.",
        )

    def handle(self, *args, **options):
        if (
            Semester.objects.filter(name__startswith=PREFIX).exists()
            and not options["reset"]
        ):
            raise CommandError("Демо-дані вже є. Додайте --reset.")

        if options["reset"]:
            self._reset()

        with transaction.atomic():
            semester = self._seed(options["size"], options["seed"])

        if options["generate"]:
            self._generate(semester)

    def _reset(self):
        semester_ids = list(
            Semester.objects.filter(name__startswith=PREFIX).values_list("id", flat=True)
        )
        counts = {}

        with transaction.atomic():
            for label, queryset in [
                (
                    "constraints",
                    SemesterConstraint.objects.filter(semester_id__in=semester_ids),
                ),
                ("plans", StudyPlan.objects.filter(semester_id__in=semester_ids)),
                ("semesters", Semester.objects.filter(id__in=semester_ids)),
                ("streams", Stream.objects.filter(name__startswith=PREFIX)),
                ("groups", Group.objects.filter(name__startswith=PREFIX)),
                ("teachers", Teacher.objects.filter(name__startswith=PREFIX)),
                ("subjects", Subject.objects.filter(name__startswith=PREFIX)),
                ("rooms", Room.objects.filter(title__startswith=PREFIX)),
                ("room_types", RoomType.objects.filter(name__startswith=PREFIX)),
                ("class_types", ClassType.objects.filter(name__startswith=PREFIX)),
            ]:
                counts[label] = queryset.count()
                queryset.delete()

        self.stdout.write(
            "Видалено демо-дані: обмежень {constraints}, планів {plans}, "
            "семестрів {semesters}, потоків {streams}, груп {groups}, "
            "викладачів {teachers}, предметів {subjects}, аудиторій {rooms}, "
            "типів аудиторій {room_types}, типів занять {class_types}".format(**counts)
        )

    def _seed(self, size, seed):
        rng = random.Random(seed)

        semester = Semester.objects.create(
            name=f"{PREFIX} семестр 2027",
            start_date=date(2027, 2, 1),
            end_date=date(2027, 5, 23),
            is_current=False,
            configuration=SEMESTER_CONFIG,
        )
        semester.synchronize_slots()
        available = semester.timeslots.filter(is_available=True).count()
        teacher_cap = int(0.7 * available)

        room_types = {
            key: RoomType.objects.create(name=name) for key, name in ROOM_TYPE.items()
        }
        class_types = {
            key: ClassType.objects.create(name=name)
            for key, name in CLASS_TYPE.items()
        }

        group_count = SIZE_GROUPS[size]
        groups = [
            Group.objects.create(
                name=f"{PREFIX}-{11 + index}",
                amount=rng.randint(18, 30),
                start_year=2026,
            )
            for index in range(group_count)
        ]

        streams = []
        stream_groups = []
        for start in range(0, group_count, 3):
            chunk = groups[start : start + 3]
            stream = Stream.objects.create(name=f"{PREFIX} потік {len(streams) + 1:02d}")
            stream.groups.set(chunk)
            streams.append(stream)
            stream_groups.append(chunk)

        subjects_by_stream = []
        for index in range(len(streams)):
            start = index * SUBJECTS_PER_STREAM
            names = SUBJECT_NAMES[start : start + SUBJECTS_PER_STREAM]
            subjects_by_stream.append(
                [Subject.objects.create(name=f"{PREFIX} {name}") for name in names]
            )

        teachers = []
        loads = {}

        def create_teacher(subject):
            teacher = Teacher.objects.create(
                name=f"{PREFIX} Викладач {len(teachers) + 1:02d}"
            )
            teacher.subjects.add(subject)
            teachers.append(teacher)
            loads[teacher.id] = 0
            return teacher

        def assign_teacher(subject, amount):
            candidates = [
                teacher
                for teacher in teachers
                if loads[teacher.id] + amount <= teacher_cap
            ]
            if candidates:
                teacher = min(candidates, key=lambda item: loads[item.id])
            else:
                teacher = create_teacher(subject)
            teacher.subjects.add(subject)
            loads[teacher.id] += amount
            return teacher

        plans = []
        for stream, subjects, chunk in zip(streams, subjects_by_stream, stream_groups):
            for subject in subjects:
                lecture_teacher = create_teacher(subject)
                plans.append(
                    StudyPlan.objects.create(
                        semester=semester,
                        stream=stream,
                        subject=subject,
                        teacher=lecture_teacher,
                        class_type=class_types["lecture"],
                        required_room_type=room_types["lecture"],
                        duration=1,
                        amount=LESSONS_PER_SUBJECT["lecture"],
                    )
                )
                loads[lecture_teacher.id] += LESSONS_PER_SUBJECT["lecture"]

                for group in chunk:
                    for key in ("practice", "lab"):
                        amount = LESSONS_PER_SUBJECT[key]
                        plans.append(
                            StudyPlan.objects.create(
                                semester=semester,
                                group=group,
                                subject=subject,
                                teacher=assign_teacher(subject, amount),
                                class_type=class_types[key],
                                required_room_type=room_types[key],
                                duration=1,
                                amount=amount,
                            )
                        )

        room_count = 0
        for key in ("lecture", "practice", "lab"):
            type_plans = [plan for plan in plans if plan.class_type_id == class_types[key].id]
            largest = max(plan.target_audience_size for plan in type_plans)
            capacity = max(10, math.ceil(largest / 10) * 10)
            total_lessons = sum(plan.amount for plan in type_plans)
            count = max(1, math.ceil(total_lessons / (0.8 * available)))
            for number in range(1, count + 1):
                Room.objects.create(
                    title=f"{PREFIX} ауд. {ROOM_TYPE[key].removeprefix(PREFIX + ' ')} {number}",
                    building=f"{PREFIX} корпус",
                    capacity=capacity,
                    room_type=room_types[key],
                )
            room_count += count

        issues = feasibility_issues(semester)
        blocks = [issue for issue in issues if issue["severity"] == "block"]
        if blocks:
            lines = [
                f"{issue['code']}: {issue['entity']['type']} "
                f"№{issue['entity']['id']} {issue['entity']['name']} — {issue['detail']}"
                for issue in blocks
            ]
            raise CommandError("Демо-дані недопустимі:\n" + "\n".join(lines))

        total_lessons = sum(plan.amount for plan in plans)
        self.stdout.write(
            f"Демо-дані створено: груп {group_count}, потоків {len(streams)}, "
            f"викладачів {len(teachers)}, аудиторій {room_count}, планів {len(plans)}, "
            f"занять {total_lessons}, доступних слотів {available}"
        )
        return semester

    def _generate(self, semester):
        started = time.perf_counter()
        result = ScheduleGenerator(semester.id).generate()
        elapsed = time.perf_counter() - started
        self.stdout.write(
            f"Генерація: розміщено {result['created']}, "
            f"не розміщено {result['unassigned']}, {elapsed:.2f} с"
        )
