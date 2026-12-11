from django.http import JsonResponse
from django.views.defaults import page_not_found


def not_found(request, exception=None):
    if request.path_info.startswith("/api/"):
        return JsonResponse(
            {"detail": "Не знайдено", "code": "not_found"},
            status=404,
            json_dumps_params={"ensure_ascii": False},
        )
    return page_not_found(request, exception)
