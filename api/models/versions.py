from django.conf import settings
from django.db import models


class ScheduleVersion(models.Model):
    semester = models.ForeignKey("Semester", on_delete=models.CASCADE, related_name="versions")
    number = models.PositiveIntegerField()
    source = models.CharField(max_length=12)  # "initial" | "generation" | "manual"
    run = models.ForeignKey(
        "GenerationRun", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    mode = models.CharField(max_length=10, blank=True)  # "greedy" | "optimise" | ""
    seed = models.IntegerField(null=True, blank=True)
    metrics = models.JSONField(default=dict, blank=True)
    # [[plan_id, slot_id|None, room_id|None, is_locked], ...]
    lessons = models.JSONField(default=list)
    comment = models.CharField(max_length=200, blank=True)
    is_published = models.BooleanField(default=False)
    published_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["semester_id", "-number"]
        constraints = [
            models.UniqueConstraint(
                fields=["semester", "number"], name="version_number_per_semester"
            ),
            models.UniqueConstraint(
                fields=["semester"],
                condition=models.Q(is_published=True),
                name="one_published_version_per_semester",
            ),
        ]


class PublishedLesson(models.Model):
    version = models.ForeignKey(
        ScheduleVersion, on_delete=models.CASCADE, related_name="published_lessons"
    )
    semester = models.ForeignKey("Semester", on_delete=models.CASCADE, related_name="+")
    study_plan = models.ForeignKey("StudyPlan", on_delete=models.CASCADE, related_name="+")
    time_slot = models.ForeignKey(
        "TimeSlot", null=True, on_delete=models.CASCADE, related_name="+"
    )
    room = models.ForeignKey(
        "Room", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    is_locked = models.BooleanField(default=False)

    class Meta:
        indexes = [models.Index(fields=["time_slot", "room"]), models.Index(fields=["study_plan"])]
