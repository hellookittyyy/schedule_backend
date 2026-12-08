import io
import sqlite3
import tempfile
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase


class BackupDbTests(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / 'source.sqlite3'
        self.backup_dir = self.root / 'backups'
        self._make_source()

    def _make_source(self):
        conn = sqlite3.connect(self.source)
        conn.execute('CREATE TABLE a (id integer)')
        conn.execute('CREATE TABLE b (name text)')
        conn.executemany('INSERT INTO a (id) VALUES (?)', [(1,), (2,), (3,)])
        conn.executemany('INSERT INTO b (name) VALUES (?)', [('x',), ('y',)])
        conn.commit()
        conn.close()

    def _run(self, *args):
        stdout = io.StringIO()
        call_command(
            'backup_db',
            '--source',
            str(self.source),
            '--dir',
            str(self.backup_dir),
            *args,
            stdout=stdout,
        )
        return stdout.getvalue().strip().splitlines()

    def test_copy_has_same_tables_and_rows(self):
        lines = self._run()
        target = Path(lines[0])

        self.assertTrue(target.exists())
        self.assertEqual(target.parent, self.backup_dir)

        source_conn = sqlite3.connect(self.source)
        backup_conn = sqlite3.connect(target)
        try:
            source_tables = {
                row[0]
                for row in source_conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            backup_tables = {
                row[0]
                for row in backup_conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            self.assertEqual(backup_tables, source_tables)
            self.assertEqual(backup_conn.execute('SELECT COUNT(*) FROM a').fetchone()[0], 3)
            self.assertEqual(backup_conn.execute('SELECT COUNT(*) FROM b').fetchone()[0], 2)
        finally:
            source_conn.close()
            backup_conn.close()

    def test_label_in_name(self):
        lines = self._run('--label', 'abc1234')
        name = Path(lines[0]).name
        self.assertRegex(name, r'^db-\d{8}-\d{6}-abc1234\.sqlite3$')

        lines = self._run('--label', 'a b/c')
        name = Path(lines[0]).name
        self.assertRegex(name, r'^db-\d{8}-\d{6}-abc\.sqlite3$')

    def test_rotation_keeps_n(self):
        self.backup_dir.mkdir(parents=True)
        for i in range(5):
            (self.backup_dir / f'db-20200101-00000{i}-x.sqlite3').write_text('')
        (self.backup_dir / 'notes.txt').write_text('keep me')

        lines = self._run('--keep', '3')
        created = Path(lines[0])

        remaining = sorted(path.name for path in self.backup_dir.glob('db-*.sqlite3'))
        expected = sorted(
            [
                created.name,
                'db-20200101-000004-x.sqlite3',
                'db-20200101-000003-x.sqlite3',
            ]
        )
        self.assertEqual(remaining, expected)
        self.assertEqual(lines[1], 'Removed 3 old backup(s)')
        self.assertTrue((self.backup_dir / 'notes.txt').exists())

    def test_missing_dir_is_created(self):
        nested = self.root / 'x' / 'y' / 'z'
        stdout = io.StringIO()
        call_command(
            'backup_db',
            '--source',
            str(self.source),
            '--dir',
            str(nested),
            stdout=stdout,
        )
        target = Path(stdout.getvalue().strip())
        self.assertTrue(nested.is_dir())
        self.assertEqual(target.parent, nested)
        self.assertTrue(target.exists())

    def test_unwritable_dir_fails(self):
        blocker = self.root / 'blocker'
        blocker.write_text('not a directory')
        with self.assertRaises(CommandError):
            self._run('--dir', str(blocker))

    def test_missing_source_fails(self):
        missing = self.root / 'nope.sqlite3'
        with self.assertRaises(CommandError):
            call_command(
                'backup_db',
                '--source',
                str(missing),
                '--dir',
                str(self.backup_dir),
                stdout=io.StringIO(),
            )
        self.assertFalse(missing.exists())

    def test_keep_zero_fails(self):
        with self.assertRaises(CommandError):
            self._run('--keep', '0')

    def test_same_second_does_not_overwrite(self):
        first = Path(self._run('--label', 'same')[0])
        second = Path(self._run('--label', 'same')[0])

        self.assertNotEqual(first, second)
        self.assertTrue(first.exists())
        self.assertTrue(second.exists())
