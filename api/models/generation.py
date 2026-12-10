from django.conf import settings
from django.db import models


class GenerationRun(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "У черзі"
        RUNNING = "running", "Виконується"
        DONE = "done", "Готово"
        FAILED = "failed", "Помилка"

    ACTIVE = (Status.QUEUED, Status.RUNNING)

    semester = models.ForeignKey("Semester", on_delete=models.CASCADE, related_name="generation_runs")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED)
    mode = models.CharField(max_length=10, default="greedy")
    params = models.JSONField(default=dict, blank=True)  # {"seed": int, "time_budget": float}
    progress = models.PositiveSmallIntegerField(default=0)
    stage = models.CharField(max_length=20, blank=True)
    result = models.JSONField(null=True, blank=True)  # dict from ScheduleGenerator.generate()
    error = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["semester"],
                condition=models.Q(status__in=["queued", "running"]),
                name="one_active_generation_per_semester",
            )
        ]
