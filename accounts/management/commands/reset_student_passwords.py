from django.core.management.base import BaseCommand

from accounts.student_accounts import reset_student_passwords


class Command(BaseCommand):
    help = (
        'Create missing student accounts and reset ALL student passwords to the default. '
        'Admin, faculty, accounts, staff and superuser accounts are never modified.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run', action='store_true',
            help='Report what would change without writing anything.',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        result = reset_student_passwords(dry_run=dry_run)
        for line in result['skipped']:
            self.stdout.write(self.style.WARNING(f'Skipped {line}'))
        prefix = 'DRY RUN, nothing changed. Would have: ' if dry_run else ''
        self.stdout.write(self.style.SUCCESS(
            f"{prefix}created {result['created']}, linked {result['linked']}, "
            f"reset {result['reset']}, skipped {len(result['skipped'])}."
        ))
