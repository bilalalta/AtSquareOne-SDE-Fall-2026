from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from api.models import EmailActionLimit


BATCH_SIZE = 1000


class Command(BaseCommand):
    help = 'Remove expired email action rate limits. Use --dry-run to preview the count.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Count expired records without deleting them.')

    def handle(self, *args, **options):
        expired = EmailActionLimit.objects.filter(expires_at__lte=timezone.now())
        if options['dry_run']:
            self.stdout.write(f'Expired email action rate limits: {expired.count()}.')
            return

        deleted = 0
        while True:
            with transaction.atomic():
                keys = list(
                    expired.order_by('expires_at', 'pk').select_for_update(skip_locked=True)
                    .values_list('pk', flat=True)[:BATCH_SIZE]
                )
                if not keys:
                    break
                count, _ = expired.filter(pk__in=keys).delete()
                deleted += count

        self.stdout.write(f'Deleted expired email action rate limits: {deleted}.')
