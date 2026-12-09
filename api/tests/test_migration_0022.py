from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


MIGRATE_FROM = [('api', '0021_alter_timeslot_unique_together')]
MIGRATE_TO = [('api', '0022_classtype_is_exam')]


class Migration0022Tests(TransactionTestCase):
    """Перевіряє RunPython-крок міграції 0022 на стані 0021."""

    migrate_from = MIGRATE_FROM
    migrate_to = MIGRATE_TO

    def setUp(self):
        self.executor = MigrationExecutor(connection)
        self.executor.migrate(self.migrate_from)
        self.old_apps = self.executor.loader.project_state(self.migrate_from).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def _migrate_forward(self):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(self.migrate_to)

    def test_marks_exam_names(self):
        ClassType = self.old_apps.get_model('api', 'ClassType')
        lecture, _ = ClassType.objects.get_or_create(name='Лекція')
        exam, _ = ClassType.objects.get_or_create(name='Екзамен')
        lower_exam = ClassType.objects.create(name='екзамен з математики')
        mixed_case_exam = ClassType.objects.create(name='Final EXAM')

        self._migrate_forward()

        new_apps = MigrationExecutor(connection).loader.project_state(self.migrate_to).apps
        ClassType = new_apps.get_model('api', 'ClassType')

        self.assertTrue(ClassType.objects.get(pk=exam.pk).is_exam)
        self.assertTrue(ClassType.objects.get(pk=lower_exam.pk).is_exam)
        self.assertTrue(ClassType.objects.get(pk=mixed_case_exam.pk).is_exam)
        self.assertFalse(ClassType.objects.get(pk=lecture.pk).is_exam)
