"""Copy the SQLite database to a timestamped backup file and rotate old ones."""

import re
import sqlite3
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Back up the SQLite database before a deployment migrates it'

    def add_arguments(self, parser):
        parser.add_argument(
            '--source',
            help='SQLite file to copy (default: the configured database)',
        )
        parser.add_argument(
            '--dir',
            help='Directory for backup files (default: ../backups/schedule_api)',
        )
        parser.add_argument(
            '--keep',
            type=int,
            default=20,
            help='Number of backups to keep, newest first (default: 20)',
        )
        parser.add_argument(
            '--label',
            default='',
            help='Optional label in the file name, e.g. a short git sha',
        )

    def handle(self, *args, **options):
        source = (
            Path(options['source'])
            if options['source']
            else Path(settings.DATABASES['default']['NAME'])
        )
        backup_dir = (
            Path(options['dir'])
            if options['dir']
            else Path(settings.BASE_DIR).parent / 'backups' / 'schedule_api'
        )
        keep = options['keep']
        label = re.sub(r'[^A-Za-z0-9._-]', '', options['label'] or '')

        if keep < 1:
            raise CommandError('--keep must be at least 1')
        if not source.is_file():
            raise CommandError(f'Database file not found: {source}')

        try:
            backup_dir.mkdir(parents=True, exist_ok=True)
        except OSError as err:
            raise CommandError(f'Cannot create backup directory {backup_dir}: {err}')

        target = self._free_target(backup_dir, label)

        src = dst = None
        try:
            src = sqlite3.connect(f'file:{source.as_posix()}?mode=ro', uri=True)
            dst = sqlite3.connect(target)
            src.backup(dst)
        except (sqlite3.Error, OSError) as err:
            if target.exists():
                target.unlink()
            raise CommandError(f'Backup failed: {err}')
        finally:
            if dst is not None:
                dst.close()
            if src is not None:
                src.close()

        removed = self._rotate(backup_dir, keep)

        self.stdout.write(str(target))
        if removed:
            self.stdout.write(f'Removed {removed} old backup(s)')

    @staticmethod
    def _free_target(backup_dir, label):
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
        suffix = f'-{label}' if label else ''
        target = backup_dir / f'db-{stamp}{suffix}.sqlite3'
        counter = 1
        while target.exists():
            target = backup_dir / f'db-{stamp}{suffix}-{counter}.sqlite3'
            counter += 1
        return target

    @staticmethod
    def _rotate(backup_dir, keep):
        backups = sorted(
            backup_dir.glob('db-*.sqlite3'), key=lambda path: path.name, reverse=True
        )
        removed = 0
        for old in backups[keep:]:
            old.unlink()
            removed += 1
        return removed
