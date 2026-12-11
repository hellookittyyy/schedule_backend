from django.db import migrations
from django.utils import timezone


def forwards(apps, schema_editor):
    Semester = apps.get_model("api", "Semester")
    Lesson = apps.get_model("api", "Lesson")
    ScheduleVersion = apps.get_model("api", "ScheduleVersion")
    PublishedLesson = apps.get_model("api", "PublishedLesson")

    for semester in Semester.objects.order_by("id").iterator():
        lessons = list(
            Lesson.objects.filter(study_plan__semester_id=semester.pk).order_by("id")
        )
        if not lessons:
            continue

        rows = [
            [lesson.study_plan_id, lesson.time_slot_id, lesson.room_id, lesson.is_locked]
            for lesson in lessons
        ]
        version = ScheduleVersion.objects.create(
            semester_id=semester.pk,
            number=1,
            source="initial",
            lessons=rows,
            is_published=True,
            published_at=timezone.now(),
            metrics={},
        )
        PublishedLesson.objects.bulk_create(
            [
                PublishedLesson(
                    version=version,
                    semester_id=semester.pk,
                    study_plan_id=lesson.study_plan_id,
                    time_slot_id=lesson.time_slot_id,
                    room_id=lesson.room_id,
                    is_locked=lesson.is_locked,
                )
                for lesson in lessons
            ]
        )


def backwards(apps, schema_editor):
    ScheduleVersion = apps.get_model("api", "ScheduleVersion")
    ScheduleVersion.objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0025_schedule_versions"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
