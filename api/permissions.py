from rest_framework.permissions import BasePermission, SAFE_METHODS

from api.roles import teacher_of


class IsStaffOrReadOnly(BasePermission):
    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        user = request.user
        return bool(user and user.is_authenticated and user.is_staff)


TEACHER_CONSTRAINT_TYPES = {"time_block", "day_off", "unwanted_time"}


def _own_payload(data, teacher_id):
    if not isinstance(data, dict):
        return False
    try:
        if int(data.get("teacher")) != teacher_id:
            return False
    except (TypeError, ValueError):
        return False
    for key in ("group", "stream", "room"):
        if data.get(key) is not None:
            return False
    configuration = data.get("configuration")
    return (
        isinstance(configuration, dict)
        and configuration.get("type") in TEACHER_CONSTRAINT_TYPES
    )


class ConstraintAccess(BasePermission):
    """Read: everyone. Write: staff, or a teacher on their own availability."""

    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        user = request.user
        if user and user.is_authenticated and user.is_staff:
            return True
        teacher = teacher_of(user) if user and user.is_authenticated else None
        if teacher is None:
            return False
        if request.method in ("POST", "PUT", "PATCH"):
            return _own_payload(request.data, teacher.id)
        return True  # DELETE: decided per object

    def has_object_permission(self, request, view, obj):
        if request.method in SAFE_METHODS or request.user.is_staff:
            return True
        teacher = teacher_of(request.user)
        return (
            teacher is not None
            and obj.teacher_id == teacher.id
            and obj.group_id is None and obj.stream_id is None and obj.room_id is None
            and isinstance(obj.configuration, dict)
            and obj.configuration.get("type") in TEACHER_CONSTRAINT_TYPES
        )
