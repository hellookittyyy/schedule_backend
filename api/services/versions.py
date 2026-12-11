"""Schedule versions: snapshot, publish, restore and compare."""

import time
from collections import Counter

from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Max
from django.utils import timezone

from api.models import (
    Lesson,
    PublishedLesson,
    Room,
    ScheduleVersion,
    StudyPlan,
    TimeSlot,
)
from api.services.scheduling.django_adapter import build_feasibility_snapshot
from api.services.scheduling.errors import InvalidConstraint, NoStudyPlans
from api.services.scheduling.penalty import PenaltyWeights, evaluate


def snapshot_rows(semester) -> list:
    """Every lesson of the semester as [plan, slot, room, is_locked] rows."""
    rows = (
        Lesson.objects.filter(study_plan__semester=semester)
        .order_by("id")
        .values_list("study_plan_id", "time_slot_id", "room_id", "is_locked")
    )
    return [list(row) for row in rows]


def current_metrics(semester) -> dict:
    """Penalty breakdown of the current schedule; {} without plans or slots."""
    config = (
        semester.configuration
        if isinstance(semester.configuration, dict)
        else {}
    )
    weights = PenaltyWeights.from_config(config.get("penalty_weights"))

    try:
        snapshot = build_feasibility_snapshot(semester)
    except (NoStudyPlans, InvalidConstraint):
        return {}
    if not snapshot.slots:
        return {}

    placements = [
        (plan_id, slot_id)
        for plan_id, slot_id in Lesson.objects.filter(
            study_plan__semester=semester, is_locked=False
        )
        .exclude(time_slot__isnull=True)
        .order_by("id")
        .values_list("study_plan_id", "time_slot_id")
    ]
    breakdown = evaluate(snapshot, placements, weights)
    unassigned = (
        Lesson.objects.filter(
            study_plan__semester=semester,
            is_locked=False,
            time_slot__isnull=True,
        ).count()
    )
    return {
        **breakdown.as_dict(),
        "placed": len(placements),
        "unassigned": unassigned,
    }


def create_version(
    semester,
    *,
    source,
    user=None,
    run=None,
    mode="",
    seed=None,
    metrics=None,
    comment="",
) -> ScheduleVersion:
    """Freeze the semester's lessons into a new numbered version."""
    metrics = metrics if metrics is not None else current_metrics(semester)

    for attempt in (1, 2):
        try:
            with transaction.atomic():
                number = (
                    ScheduleVersion.objects.filter(semester=semester).aggregate(
                        Max("number")
                    )["number__max"]
                    or 0
                ) + 1
                rows = snapshot_rows(semester)
                return ScheduleVersion.objects.create(
                    semester=semester,
                    number=number,
                    source=source,
                    run=run,
                    mode=mode,
                    seed=seed,
                    metrics=metrics,
                    lessons=rows,
                    comment=comment,
                    created_by=user,
                )
        except (IntegrityError, OperationalError):
            if attempt == 2:
                raise
            time.sleep(1)


def _copyable_rows(semester, rows, taken=None):
    """Rows whose plan and slot still exist, with stale rooms and clashes cleared.

    Returns (valid_rows, skipped, room_cleared); valid rows are
    (plan_id, slot_id, room_id, is_locked) tuples.
    """
    plan_ids = set(
        StudyPlan.objects.filter(semester=semester).values_list("id", flat=True)
    )
    slot_ids = set(
        TimeSlot.objects.filter(semester=semester).values_list("id", flat=True)
    )
    room_ids = set(Room.objects.values_list("id", flat=True))

    valid = []
    skipped = 0
    room_cleared = 0
    for plan_id, slot_id, room_id, is_locked in rows:
        if plan_id not in plan_ids:
            skipped += 1
            continue
        if slot_id is not None and slot_id not in slot_ids:
            skipped += 1
            continue
        if room_id is not None and room_id not in room_ids:
            room_id = None
            room_cleared += 1
        if taken is not None and room_id is not None and slot_id is not None:
            key = (room_id, slot_id)
            if key in taken:
                room_id = None
                room_cleared += 1
            else:
                taken.add(key)
        valid.append((plan_id, slot_id, room_id, is_locked))
    return valid, skipped, room_cleared


def publish(version) -> dict:
    """Make the version's copy the published schedule of its semester."""
    with transaction.atomic():
        semester = version.semester
        ScheduleVersion.objects.filter(
            semester_id=version.semester_id, is_published=True
        ).exclude(pk=version.pk).update(is_published=False)
        PublishedLesson.objects.filter(semester_id=version.semester_id).delete()

        valid, skipped, room_cleared = _copyable_rows(semester, version.lessons)
        PublishedLesson.objects.bulk_create(
            [
                PublishedLesson(
                    version=version,
                    semester_id=version.semester_id,
                    study_plan_id=plan_id,
                    time_slot_id=slot_id,
                    room_id=room_id,
                    is_locked=is_locked,
                )
                for plan_id, slot_id, room_id, is_locked in valid
            ]
        )
        ScheduleVersion.objects.filter(pk=version.pk).update(
            is_published=True, published_at=timezone.now()
        )
    return {
        "published": len(valid),
        "skipped": skipped,
        "room_cleared": room_cleared,
    }


def restore(version) -> dict:
    """Rewrite the semester's lessons from the version."""
    from api.serializers.generation import GenerationRunSerializer
    from api.services.generation_runs import active_run
    from api.services.scheduling.errors import GenerationRunning

    run = active_run(version.semester_id)
    if run is not None:
        raise GenerationRunning(GenerationRunSerializer(run).data)

    with transaction.atomic():
        semester = version.semester
        Lesson.objects.filter(study_plan__semester_id=version.semester_id).delete()
        valid, skipped, room_cleared = _copyable_rows(
            semester, version.lessons, taken=set()
        )
        Lesson.objects.bulk_create(
            [
                Lesson(
                    study_plan_id=plan_id,
                    time_slot_id=slot_id,
                    room_id=room_id,
                    is_locked=is_locked,
                )
                for plan_id, slot_id, room_id, is_locked in valid
            ]
        )
    return {
        "restored": len(valid),
        "skipped": skipped,
        "room_cleared": room_cleared,
    }


def compare(a, b) -> dict:
    """Differences between two versions of the same semester."""
    if a.semester_id != b.semester_id:
        raise ValueError("Версії належать різним семестрам")

    def group(rows):
        placements = {}
        unplaced = 0
        for plan_id, slot_id, room_id, _ in rows:
            if slot_id is None:
                unplaced += 1
                continue
            placements.setdefault(plan_id, Counter())[(slot_id, room_id)] += 1
        return placements, unplaced

    a_plans, unplaced_a = group(a.lessons)
    b_plans, unplaced_b = group(b.lessons)

    moved = 0
    unchanged = 0
    for plan_id in set(a_plans) | set(b_plans):
        a_counter = a_plans.get(plan_id, Counter())
        b_counter = b_plans.get(plan_id, Counter())
        common = a_counter & b_counter
        unchanged += sum(common.values())
        moved += min(
            sum((a_counter - b_counter).values()),
            sum((b_counter - a_counter).values()),
        )

    return {
        "a": a.id,
        "b": b.id,
        "moved": moved,
        "unchanged": unchanged,
        "unplaced_delta": unplaced_b - unplaced_a,
        "penalty": {"a": a.metrics.get("total"), "b": b.metrics.get("total")},
    }
