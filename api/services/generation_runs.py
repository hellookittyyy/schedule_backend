"""Background schedule generation runs: start, execute, expire stale ones."""

import logging
import threading
import time
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import APIException

from api.models import GenerationRun
from api.services.generator import ScheduleGenerator
from api.services.scheduling.errors import GenerationRunning
from api.services.versions import create_version

logger = logging.getLogger(__name__)

STALE_MESSAGE = "Генерацію перервано (сервер перезапущено)"
FAILED_MESSAGE = "Не вдалося згенерувати розклад"
REPORT_INTERVAL = 0.5


class _Cancelled(APIException):
    # APIException so ScheduleGenerator.run re-raises it as is
    # instead of wrapping it into GenerationFailed.
    pass


def expire_stale(queryset=None) -> None:
    """Mark active runs with no heartbeat for GENERATION_STALE_AFTER s failed."""
    if queryset is None:
        queryset = GenerationRun.objects.all()
    now = timezone.now()
    cutoff = now - timedelta(seconds=settings.GENERATION_STALE_AFTER)
    queryset.filter(status__in=GenerationRun.ACTIVE).filter(
        Q(heartbeat_at__lt=cutoff)
        | Q(heartbeat_at__isnull=True, created_at__lt=cutoff)
    ).update(
        status=GenerationRun.Status.FAILED,
        error=STALE_MESSAGE,
        finished_at=now,
    )


def active_run(semester_id):
    """Expire stale runs of the semester, then return its active run or None."""
    runs = GenerationRun.objects.filter(semester_id=semester_id)
    expire_stale(runs)
    return runs.filter(status__in=GenerationRun.ACTIVE).first()


def start_run(semester, user, options: dict) -> GenerationRun:
    """Create and start a run; options come from parse_options().

    Raises GenerationRunning with the serialized active run."""
    from api.serializers.generation import GenerationRunSerializer

    expire_stale(GenerationRun.objects.filter(semester=semester))
    try:
        with transaction.atomic():
            run = GenerationRun.objects.create(
                semester=semester,
                mode=options["mode"],
                params={
                    "seed": options["seed"],
                    "time_budget": options["time_budget"],
                },
                created_by=user if user.is_authenticated else None,
            )
    except IntegrityError:
        active = active_run(semester.pk)
        if active is None:
            raise
        raise GenerationRunning(GenerationRunSerializer(active).data)

    if settings.GENERATION_RUNNER == "inline":
        _execute(run.id)
        run.refresh_from_db()
    else:
        run_id = run.id
        transaction.on_commit(
            lambda: threading.Thread(
                target=_execute,
                args=(run_id,),
                kwargs={"in_thread": True},
                daemon=True,
                name=f"generation-run-{run_id}",
            ).start()
        )
    return run


def _finish(run_id: int, **fields) -> None:
    """Write a terminal status if the run is still running; retry once."""
    running = GenerationRun.objects.filter(
        pk=run_id, status=GenerationRun.Status.RUNNING
    )
    for attempt in (1, 2):
        try:
            if not running.update(**fields):
                logger.info("Run %s no longer running, not written", run_id)
            return
        except Exception:
            logger.exception(
                "Final status write failed for run %s (attempt %s)",
                run_id,
                attempt,
            )
            if attempt == 1:
                time.sleep(1)


def _execute(run_id: int, in_thread: bool = False) -> None:
    runs = GenerationRun.objects.filter(pk=run_id)
    running = runs.filter(status=GenerationRun.Status.RUNNING)
    try:
        now = timezone.now()
        taken = runs.filter(status=GenerationRun.Status.QUEUED).update(
            status=GenerationRun.Status.RUNNING,
            started_at=now,
            heartbeat_at=now,
            stage="snapshot",
        )
        if not taken:
            return
        run = runs.get()
        params = run.params or {}
        last = {"stage": "snapshot", "at": time.monotonic()}

        def report(stage, percent):
            try:
                moment = time.monotonic()
                if (
                    percent != 100
                    and stage == last["stage"]
                    and moment - last["at"] < REPORT_INTERVAL
                ):
                    return
                last["stage"], last["at"] = stage, moment
                updated = running.update(
                    stage=stage, progress=percent, heartbeat_at=timezone.now()
                )
            except Exception:
                logger.exception("Progress write failed for run %s", run_id)
                if stage == "saving" and percent < 100:
                    raise  # last cancellation check before lessons are written
                return
            if not updated:
                raise _Cancelled()

        try:
            result = ScheduleGenerator(run.semester_id).run(
                run.mode,
                params.get("seed", 1),
                params.get("time_budget", 10.0),
                report=report,
            )
        except _Cancelled:
            logger.info("Run %s is no longer running, stopped", run_id)
            return
        except APIException as exc:
            _finish(
                run_id,
                status=GenerationRun.Status.FAILED,
                error=str(exc.detail),
                finished_at=timezone.now(),
            )
            return
        except Exception:
            logger.exception("Generation run %s failed", run_id)
            _finish(
                run_id,
                status=GenerationRun.Status.FAILED,
                error=FAILED_MESSAGE,
                finished_at=timezone.now(),
            )
            return

        try:
            version = create_version(
                run.semester, source="generation", user=run.created_by, run=run,
                mode=run.mode, seed=params.get("seed"), metrics=result.get("metrics"),
            )
            result["version"] = {"id": version.id, "number": version.number}
        except Exception:
            logger.exception("Version for run %s not saved", run_id)

        now = timezone.now()
        _finish(
            run_id,
            status=GenerationRun.Status.DONE,
            progress=100,
            stage="saving",
            result=result,
            finished_at=now,
            heartbeat_at=now,
        )
    finally:
        if in_thread:
            connection.close()
