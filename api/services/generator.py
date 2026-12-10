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
    InvalidGenerationOptions,
    SemesterNotFound,
    SemesterRequired,
)
from api.services.scheduling.penalty import PenaltyWeights, evaluate
from api.services.scheduling.placement import plan_semester
from api.services.scheduling.tabu import TabuSettings, optimise

logger = logging.getLogger("schedule_generator")
logger.setLevel(logging.INFO)

MODES = ("greedy", "optimise")


def parse_options(data) -> dict:
    """Validate generation options passed as a dict-like object."""
    mode = data.get("mode", "greedy")
    if mode not in MODES:
        raise InvalidGenerationOptions("Невідомий режим генерації")

    seed = data.get("seed", 1)
    if (
        isinstance(seed, bool)
        or not isinstance(seed, int)
        or not 0 <= seed <= 2**31 - 1
    ):
        raise InvalidGenerationOptions("seed має бути цілим числом ≥ 0")

    time_budget = data.get("time_budget", 10.0)
    if (
        isinstance(time_budget, bool)
        or not isinstance(time_budget, (int, float))
        or not 0 < time_budget <= 60
    ):
        raise InvalidGenerationOptions(
            "time_budget має бути числом від 0 до 60 секунд"
        )

    return {
        "mode": mode,
        "seed": seed,
        "time_budget": float(time_budget),
    }


class ScheduleGenerator:
    def __init__(self, semester_id):
        self.semester_id = semester_id

    def get_semester(self):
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

    def generate(self, mode="greedy", seed=1, time_budget=10.0):
        return self.run(mode, seed, time_budget)

    def run(self, mode="greedy", seed=1, time_budget=10.0, report=None):
        """Generate a schedule; report(stage, percent) tracks progress."""

        def say(stage, percent):
            if report is not None:
                report(stage, percent)

        options = parse_options(
            {"mode": mode, "seed": seed, "time_budget": time_budget}
        )
        semester = self.get_semester()
        try:
            config = (
                semester.configuration
                if isinstance(semester.configuration, dict)
                else {}
            )
            weights = PenaltyWeights.from_config(config.get("penalty_weights"))

            say("snapshot", 0)
            snapshot = build_snapshot(semester)
            optimising = options["mode"] == "optimise"
            lo, hi = (5, 30) if optimising else (5, 90)

            def on_placed(done, total):
                say("placement", lo + (hi - lo) * done // max(total, 1))

            def on_iteration(fraction, best):
                say("optimisation", 30 + int(60 * fraction))

            result = plan_semester(
                snapshot, progress=on_placed if report else None
            )
            written = result
            optimised = None
            if options["mode"] == "optimise":
                optimised = optimise(
                    snapshot,
                    result,
                    TabuSettings(
                        seed=options["seed"],
                        time_budget=options["time_budget"],
                        weights=weights,
                    ),
                    progress=on_iteration if report else None,
                )
                written = optimised
            # Only the write belongs in the transaction: a multi-second tabu
            # search inside it would hold a SQLite read lock and block writers.
            say("saving", 90)
            with transaction.atomic():
                write_result(semester, written)
            say("saving", 100)
        except APIException:
            raise
        except Exception:
            logger.exception(
                "Schedule generation failed for semester %s", semester.pk
            )
            raise GenerationFailed()

        issues = feasibility_issues(semester, snapshot)
        breakdown = evaluate(
            snapshot,
            [(plan_id, slot_id) for plan_id, slot_id, _ in written.placed],
            weights,
        )

        logs = [*snapshot.warnings, *result.logs]
        if optimised is not None:
            logs.extend(optimised.logs)
        for message in logs:
            logger.info(message)

        unassigned = len(written.unassigned)
        message = (
            "completed successfully"
            if not unassigned
            else f"completed with {unassigned} unassigned lessons"
        )
        response = {
            "success": True,
            "created": len(written.placed),
            "unassigned": unassigned,
            "logs": logs,
            "message": message,
            "issues": issues,
            "mode": options["mode"],
            "metrics": {
                **breakdown.as_dict(),
                "placed": len(written.placed),
                "unassigned": unassigned,
            },
        }
        if optimised is not None:
            response["optimisation"] = {
                "start": optimised.start.as_dict(),
                "iterations": optimised.iterations,
                "stopped_by": optimised.stopped_by,
                "seed": options["seed"],
                "time_budget": options["time_budget"],
                "history": optimised.history,
            }
        return response
