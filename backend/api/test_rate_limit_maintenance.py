from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.db import connection, connections, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from .models import EmailActionLimit


def prune(*, dry_run=False):
    out = StringIO()
    call_command('prune_email_action_limits', dry_run=dry_run, stdout=out)
    return out.getvalue().strip()


class RateLimitMaintenanceTests(TestCase):
    def test_preview_expiry_boundary_and_repeat(self):
        now = timezone.now()
        for key, expiry in [('past', now - timedelta(seconds=1)), ('boundary', now),
                            ('active', now + timedelta(seconds=1))]:
            EmailActionLimit.objects.create(key=key, expires_at=expiry, attempts=3)

        with patch('api.management.commands.prune_email_action_limits.timezone.now', return_value=now):
            self.assertEqual(prune(dry_run=True), 'Expired email action rate limits: 2.')
            self.assertEqual(EmailActionLimit.objects.count(), 3)
            self.assertEqual(prune(), 'Deleted expired email action rate limits: 2.')
            self.assertEqual(prune(), 'Deleted expired email action rate limits: 0.')
        self.assertEqual(list(EmailActionLimit.objects.values_list('key', 'attempts')), [('active', 3)])


class RateLimitMaintenanceConcurrencyTests(TransactionTestCase):
    def test_prune_skips_bucket_being_renewed_in_another_connection(self):
        if connection.vendor != 'postgresql':
            self.skipTest('PostgreSQL row locking required')

        now = timezone.now()
        EmailActionLimit.objects.create(key='renewed', expires_at=now - timedelta(seconds=1))
        EmailActionLimit.objects.create(key='expired', expires_at=now - timedelta(seconds=1))

        def prune_in_thread():
            try:
                return prune()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                EmailActionLimit.objects.select_for_update().get(pk='renewed')
                EmailActionLimit.objects.filter(pk='renewed').update(expires_at=now + timedelta(hours=1))
                self.assertEqual(pool.submit(prune_in_thread).result(5), 'Deleted expired email action rate limits: 1.')
        self.assertEqual(list(EmailActionLimit.objects.values_list('key', flat=True)), ['renewed'])
