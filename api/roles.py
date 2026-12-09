from api.models import Teacher

ADMIN = "admin"
TEACHER = "teacher"


def teacher_of(user):
    """The Teacher linked to this user, or None (never raises)."""
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    try:
        return getattr(user, "teacher_profile", None)
    except Teacher.DoesNotExist:
        return None


def role_of(user) -> str | None:
    if user is None or not user.is_authenticated:
        return None
    if user.is_staff:
        return ADMIN
    return TEACHER if teacher_of(user) is not None else None
