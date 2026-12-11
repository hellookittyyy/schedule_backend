"""Semester iCalendar feed (RFC 5545) for a group or a teacher.

Built by hand, without a third-party library, with the same field choices as
the week export on the public page so both files look alike.
"""

from datetime import datetime, timezone as dt_timezone

from django.db.models import Q

from api.models import PublishedLesson, ScheduleVersion, Semester

TZID = "Europe/Kyiv"

# Fixed Europe/Kyiv rules as in the tz database: EEST from the last Sunday of
# March 03:00 local, EET from the last Sunday of October 04:00 local.
VTIMEZONE = [
    "BEGIN:VTIMEZONE",
    f"TZID:{TZID}",
    f"X-LIC-LOCATION:{TZID}",
    "BEGIN:DAYLIGHT",
    "TZOFFSETFROM:+0200",
    "TZOFFSETTO:+0300",
    "TZNAME:EEST",
    "DTSTART:19700329T030000",
    "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU",
    "END:DAYLIGHT",
    "BEGIN:STANDARD",
    "TZOFFSETFROM:+0300",
    "TZOFFSETTO:+0200",
    "TZNAME:EET",
    "DTSTART:19701025T040000",
    "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU",
    "END:STANDARD",
    "END:VTIMEZONE",
]

_MAX_OCTETS = 75


def current_semester():
    """The semester marked current, else the one that starts last."""
    semester = Semester.objects.filter(is_current=True).first()
    if semester is None:
        semester = Semester.objects.order_by("-start_date").first()
    return semester


def published_stamp(semester):
    """When the semester's published version went out, or None."""
    if semester is None:
        return None
    version = ScheduleVersion.objects.filter(
        semester=semester, is_published=True
    ).first()
    return version.published_at if version else None


def lessons_for(kind, obj_id, semester):
    """Placed published lessons of a group (own and stream plans) or a teacher."""
    if semester is None:
        return PublishedLesson.objects.none()
    queryset = PublishedLesson.objects.filter(
        semester=semester, time_slot__isnull=False
    )
    if kind == "group":
        queryset = queryset.filter(
            Q(study_plan__group_id=obj_id) | Q(study_plan__stream__groups=obj_id)
        ).distinct()
    elif kind == "teacher":
        queryset = queryset.filter(study_plan__teacher_id=obj_id)
    else:
        raise ValueError(f"Unknown calendar kind: {kind!r}")
    return queryset.select_related(
        "time_slot",
        "room",
        "study_plan__subject",
        "study_plan__teacher",
        "study_plan__class_type",
        "study_plan__group",
        "study_plan__stream",
    ).order_by("time_slot__date", "time_slot__period_number", "id")


def escape(value):
    """Escape a TEXT value: backslash, semicolon, comma and newlines."""
    text = str(value or "")
    text = text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return text.replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")


def fold(line):
    """Fold a content line at 75 octets without splitting a UTF-8 character."""
    parts = []
    buf = []
    size = 0
    limit = _MAX_OCTETS
    for char in line:
        width = len(char.encode("utf-8"))
        if size + width > limit:
            parts.append("".join(buf))
            buf = []
            size = 0
            limit = _MAX_OCTETS - 1  # continuation lines start with a space
        buf.append(char)
        size += width
    parts.append("".join(buf))
    return "\r\n ".join(parts)


def _local(day, time):
    return f"{day:%Y%m%d}T{time:%H%M%S}"


def _utc(moment):
    return moment.astimezone(dt_timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _event(lesson, stamp):
    plan = lesson.study_plan
    slot = lesson.time_slot
    summary = plan.subject.name if plan.subject else "Заняття"
    if plan.class_type:
        summary += f" ({plan.class_type.name})"
    lines = [
        "BEGIN:VEVENT",
        f"UID:{lesson.semester_id}-{plan.id}-{slot.id}@rozklad",
        f"DTSTAMP:{stamp}",
        f"DTSTART;TZID={TZID}:{_local(slot.date, slot.start_time)}",
        f"DTEND;TZID={TZID}:{_local(slot.date, slot.end_time)}",
        f"SUMMARY:{escape(summary)}",
    ]
    if lesson.room:
        location = f"ауд. {lesson.room.title}"
        if lesson.room.building:
            location += f", {lesson.room.building}"
        lines.append(f"LOCATION:{escape(location)}")
    audience = plan.group or plan.stream
    details = [plan.teacher.name if plan.teacher else "", audience.name if audience else ""]
    lines.append(f"DESCRIPTION:{escape(' · '.join(d for d in details if d))}")
    lines.append("END:VEVENT")
    return lines


def build_calendar(name, lessons, stamp: datetime) -> str:
    """The whole calendar as text: CRLF line ends, folded, ends with CRLF."""
    stamp_text = _utc(stamp)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Rozklad//Semester feed//UK",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escape('Розклад ' + name)}",
        f"X-WR-TIMEZONE:{TZID}",
        "X-PUBLISHED-TTL:PT1H",
        "REFRESH-INTERVAL;VALUE=DURATION:PT1H",
        *VTIMEZONE,
    ]
    for lesson in lessons:
        lines.extend(_event(lesson, stamp_text))
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(line) for line in lines) + "\r\n"
