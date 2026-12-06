"""Entry point for schedule generation: validate, place, persist."""

import logging

from django.db import transaction
from rest_framework.exceptions import APIException

from api.models import Semester
from api.services.scheduling.django_adapter import (
    build_snapshot,
    feasibility_issues,
    write_result,
)
from api.services.scheduling.errors import (
    GenerationFailed,
    SemesterNotFound,
    SemesterRequired,
)
from api.services.scheduling.placement import plan_semester

logger = logging.getLogger("schedule_generator")
logger.setLevel(logging.INFO)


class ScheduleGenerator:
    def __init__(self, semester_id):
        self.semester_id = semester_id

    def _get_semester(self):
        semester_id = self.semester_id
        if isinstance(semester_id, bool):
            raise SemesterRequired()
        if isinstance(semester_id, str):
            if not semester_id.isdigit():
                raise SemesterRequired()
            semester_id = int(semester_id)
        elif not isinstance(semester_id, int):
            raise SemesterRequired()

        semester = Semester.objects.filter(pk=semester_id).first()
        if semester is None:
            raise SemesterNotFound()
        return semester

    def generate(self):
        semester = self._get_semester()
        try:
            with transaction.atomic():
                snapshot = build_snapshot(semester)
                result = plan_semester(snapshot)
                write_result(semester, result)
        except APIException:
            raise
        except Exception:
            logger.exception(
                "Schedule generation failed for semester %s", semester.pk
            )
            raise GenerationFailed()

        issues = feasibility_issues(semester, snapshot)

        logs = [*snapshot.warnings, *result.logs]
        for message in logs:
            logger.info(message)

        unassigned = len(result.unassigned)
        message = (
            "completed successfully"
            if not unassigned
            else f"completed with {unassigned} unassigned lessons"
        )
        return {
            "success": True,
            "created": len(result.placed),
            "unassigned": unassigned,
            "logs": logs,
            "message": message,
            "issues": issues,
        }
