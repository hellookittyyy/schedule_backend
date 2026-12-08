from django.core.management.base import BaseCommand, CommandError

from api.models import SemesterConstraint, StudyPlan
from api.services.scheduling.django_adapter import parse_constraint
from api.services.scheduling.errors import InvalidConstraint


class Command(BaseCommand):
    help = 'Перевіряє обмеження семестрів тим самим розбором, що й генератор (лише читання)'

    def handle(self, *args, **options):
        plan_ids_by_semester = {}
        checked = 0
        failures = 0
        for constraint in SemesterConstraint.objects.order_by('id'):
            semester_id = constraint.semester_id
            if semester_id not in plan_ids_by_semester:
                plan_ids_by_semester[semester_id] = set(
                    StudyPlan.objects.filter(
                        semester_id=semester_id
                    ).values_list('id', flat=True)
                )
            checked += 1
            configuration = constraint.configuration
            if not isinstance(configuration, dict):
                configuration = {}
            try:
                parse_constraint(
                    constraint, plan_ids_by_semester[semester_id]
                )
            except InvalidConstraint as exc:
                failures += 1
                self.stdout.write(
                    f"{constraint.id}\t{semester_id}\t"
                    f"{configuration.get('type') or '-'}\t{exc.detail}"
                )

        if failures:
            raise CommandError(f"Некоректних обмежень: {failures}")
        self.stdout.write(f"Усі обмеження коректні ({checked})")
