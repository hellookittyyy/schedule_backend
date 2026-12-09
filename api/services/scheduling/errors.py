"""DRF errors raised by schedule generation."""

from rest_framework.exceptions import APIException


class SemesterRequired(APIException):
    status_code = 400
    default_detail = "Вкажіть семестр для генерації"
    default_code = "semester_required"


class SemesterNotFound(APIException):
    status_code = 404
    default_detail = "Семестр не знайдено"
    default_code = "not_found"


class NoStudyPlans(APIException):
    status_code = 400
    default_detail = "У семестрі немає навчальних планів"
    default_code = "no_study_plans"


class NoTimeSlots(APIException):
    status_code = 400
    default_detail = "Немає доступних пар для планування"
    default_code = "no_time_slots"


class InvalidConstraint(APIException):
    status_code = 400
    default_detail = "Некоректне обмеження"
    default_code = "invalid_constraint"


class GenerationFailed(APIException):
    status_code = 500
    default_detail = "Не вдалося згенерувати розклад"
    default_code = "generation_failed"


class InvalidGenerationOptions(APIException):
    status_code = 400
    default_detail = "Некоректні параметри генерації"
    default_code = "invalid_options"


class GenerationRunning(APIException):
    status_code = 409
    default_detail = "Для цього семестру вже триває генерація"
    default_code = "generation_running"

    def __init__(self, run_data):
        self.run = run_data
        super().__init__()
