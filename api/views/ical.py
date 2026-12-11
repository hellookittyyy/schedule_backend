"""Public .ics subscription feeds (plain Django views, no DRF auth)."""

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET

from api.models import Group, Teacher
from api.services.ical import (
    build_calendar,
    current_semester,
    lessons_for,
    published_stamp,
)


def _feed(kind, obj):
    semester = current_semester()
    stamp = published_stamp(semester) or timezone.now()
    body = build_calendar(obj.name, lessons_for(kind, obj.id, semester), stamp)
    response = HttpResponse(body, content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = f'inline; filename="rozklad-{kind}-{obj.id}.ics"'
    response["Cache-Control"] = "public, max-age=900"
    return response


# csrf_exempt: read-only views; without it a POST gets 403 from CSRF, not 405.
@csrf_exempt
@require_GET
def ical_group(request, pk):
    return _feed("group", get_object_or_404(Group, pk=pk))


# csrf_exempt: read-only views; without it a POST gets 403 from CSRF, not 405.
@csrf_exempt
@require_GET
def ical_teacher(request, pk):
    return _feed("teacher", get_object_or_404(Teacher, pk=pk))
