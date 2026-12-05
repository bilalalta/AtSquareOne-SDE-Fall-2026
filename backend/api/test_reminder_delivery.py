from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import StringIO
import signal
from threading import Barrier, Event
from unittest.mock import patch

from botocore.exceptions import ReadTimeoutError
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.mail.backends.locmem import EmailBackend
from django.core.management import CommandError, call_command
from django.db import DatabaseError, IntegrityError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase, override_settings
from rest_framework.test import APIClient

from .account_email import _digest, confirm_verification, remove_email
from .email_service import PermanentEmailDeliveryError, TemporaryEmailDeliveryError
from .models import (
    AccountEmail, Application, ApplicationReminder, NotificationPreferences,
    ReminderDelivery, ReminderDeliveryActivation,
)
from .reminder_delivery import (
    CLAIM_LIFETIME, DeliveryWindow, Outcome, Status, claim_initial,
    claim_retry, dispatch, finalize, prepare_dispatch, process_cycle,
)
from .test_email_backends import SES_SETTINGS, SENDER, provider_error

NOW = datetime(2026, 12, 10, 20, tzinfo=UTC)
HISTORY = NOW - timedelta(days=30)
TRACKER = '/api/applications/'
PREFERENCES = '/api/auth/notification-preferences/'
TIMEZONE = '/api/auth/timezone/'


class ControlledAcceptanceBackend(EmailBackend):
    """A test double for an actual provider, with no external connection."""


class Fixtures:
    def setUp(self):
        super().setUp()
        self.window = DeliveryWindow(None, timedelta(days=7), simulated=True)
        self.clock = self.enterContext(patch('django.utils.timezone.now', return_value=NOW))
        self.user = get_user_model().objects.create_user(
            'reminder-synthetic', password='synthetic-password', date_joined=HISTORY,
        )
        self.account = AccountEmail.objects.create(
            user=self.user, verified_email='reminder@example.test', verified_at=HISTORY,
            ownership_started_at=HISTORY, ownership_revision=1,
        )
        self.preferences = NotificationPreferences.objects.create(
            user=self.user, application_reminder_emails_enabled_at=HISTORY,
            timezone='America/Chicago', timezone_revision=1, timezone_source='manual',
        )
        self.application = Application.objects.create(owner=self.user, job_title='Engineer', company='Test Company')
        self.application_url = f'{TRACKER}{self.application.pk}/'
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def reminder(self, scheduled_at=NOW, **fields):
        return ApplicationReminder.objects.create(
            application=self.application, title='Follow up <today>', due_date=(scheduled_at or NOW).date(),
            scheduled_email_at=scheduled_at, schedule_revision=1 if scheduled_at else 0,
            schedule_timezone='UTC' if scheduled_at else '', email_enabled_since=HISTORY, **fields,
        )

    def edit(self, reminder, **fields):
        response = self.client.patch(f'{self.application_url}reminders/{reminder.pk}/', fields, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        reminder.refresh_from_db()
        return response

    def notify(self, enabled):
        response = self.client.patch(PREFERENCES, {'application_reminder_emails': enabled}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.preferences.refresh_from_db()

    def bulk(self, enabled):
        response = self.client.post(self.application_url + 'reminder-control/', {'enabled': enabled}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def archive(self, action):
        response = self.client.post(self.application_url + 'archive/', {'reminder_action': action}, format='json')
        self.assertEqual(response.status_code, 200, response.data)

    def restore(self, action):
        response = self.client.post(self.application_url + 'restore/', {'reminder_action': action}, format='json')
        self.assertEqual(response.status_code, 200, response.data)

    def replace_email(self, address):
        token = 'synthetic-verification-token'
        self.account.refresh_from_db()
        self.account.pending_email = address
        self.account.verification_digest = _digest(token)
        self.account.verification_expires_at = self.clock.return_value + timedelta(minutes=20)
        self.account.save()
        self.assertEqual(confirm_verification(token), 'verified')

    def cycle(self):
        return process_cycle(self.window)

    def temporary_failure(self, reminder):
        with patch.object(EmailBackend, 'send_messages', side_effect=TemporaryEmailDeliveryError):
            self.assertEqual(self.cycle(), {Status.RETRY: 1})
        return reminder.email_deliveries.get()


@override_settings(FRONTEND_BASE_URL='https://squareone.example')
class ReminderDeliveryTests(Fixtures, TestCase):
    def test_due_reminder_uses_verified_owner_and_multipart_template_once(self):
        reminder = self.reminder()
        self.account.pending_email = 'pending@example.test'
        self.account.save()
        self.assertEqual(self.cycle(), {Status.ACCEPTED: 1})
        message, = mail.outbox
        self.assertEqual(message.to, ['reminder@example.test'])
        self.assertEqual(message.subject, 'Your SquareOne application reminder is due')
        self.assertIn('02:00 PM CST (UTC-0600)', message.body)
        self.assertIn('https://squareone.example/applications', message.body)
        self.assertIn('Follow up &lt;today&gt;', message.alternatives[0][0])
        self.assertEqual(message.alternatives[0][1], 'text/html')
        self.assertEqual(reminder.email_deliveries.get().accepted_at, NOW)
        self.assertFalse(self.cycle())
        self.assertEqual(len(mail.outbox), 1)

    def test_future_missing_schedule_and_disabled_reminders_are_excluded(self):
        self.reminder(NOW + timedelta(seconds=1))
        self.reminder(None)
        self.reminder(enabled=False)
        self.assertFalse(self.cycle())
        self.assertFalse(ReminderDelivery.objects.exists())

    def test_missing_and_pending_initial_email_do_not_suppress_in_app_reminder(self):
        self.account.delete()
        self.reminder()
        self.assertFalse(self.cycle())
        AccountEmail.objects.create(user=self.user, pending_email='pending@example.test')
        self.assertFalse(self.cycle())
        response = self.client.get(self.application_url)
        self.assertTrue(response.data['next_reminder']['id'])

    def test_current_account_preference_and_active_state_are_required(self):
        self.reminder()
        self.notify(False)
        self.assertFalse(self.cycle())
        self.notify(True)
        get_user_model().objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertFalse(self.cycle())
        self.assertFalse(ReminderDelivery.objects.exists())

    def test_deleted_reminder_cascades_ledger_and_never_retries(self):
        reminder = self.reminder()
        self.temporary_failure(reminder)
        self.assertEqual(self.client.delete(f'{self.application_url}reminders/{reminder.pk}/').status_code, 204)
        self.clock.return_value += timedelta(minutes=2)
        self.assertFalse(self.cycle())
        self.assertFalse(ReminderDelivery.objects.exists())

    def test_deleted_application_cascades_ledger(self):
        self.temporary_failure(self.reminder())
        self.assertEqual(self.client.delete(self.application_url).status_code, 204)
        self.assertFalse(ReminderDelivery.objects.exists())

    def test_catchup_boundary_is_inclusive_and_backlog_is_bounded(self):
        self.reminder(NOW - timedelta(days=7, microseconds=1))
        self.reminder(NOW - timedelta(days=7, microseconds=2), enabled=False)
        boundary = self.reminder(NOW - timedelta(days=7))
        later = self.reminder(NOW - timedelta(days=3))
        for expected in (boundary, later):
            self.assertEqual(process_cycle(self.window, batch_size=1), {Status.ACCEPTED: 1})
            self.assertEqual(expected.email_deliveries.get().status, Status.ACCEPTED)
        self.assertFalse(self.cycle())

    def test_account_preference_restoration_and_idempotence(self):
        self.notify(False)
        self.reminder()
        self.clock.return_value += timedelta(days=1)
        self.notify(True)
        stamp = self.preferences.application_reminder_emails_enabled_at
        self.clock.return_value += timedelta(hours=1)
        self.notify(True)
        self.assertEqual(self.preferences.application_reminder_emails_enabled_at, stamp)
        self.assertFalse(self.cycle())

    def test_individual_restoration_timestamp_survives_repeated_enable_and_edits(self):
        reminder = self.reminder()
        self.edit(reminder, enabled=False)
        self.clock.return_value += timedelta(days=1)
        self.edit(reminder, enabled=True)
        stamp = reminder.email_enabled_since
        self.clock.return_value += timedelta(hours=1)
        self.edit(reminder, enabled=True, note='Updated description')
        self.assertEqual(reminder.email_enabled_since, stamp)
        self.assertEqual(reminder.schedule_revision, 1)
        self.assertFalse(self.cycle())

    def test_bulk_restoration_updates_only_newly_enabled_reminders(self):
        first = self.reminder()
        second = self.reminder(enabled=False)
        self.clock.return_value += timedelta(days=1)
        self.assertEqual(self.bulk(True)['affected'], 1)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.email_enabled_since, HISTORY)
        self.assertEqual(second.email_enabled_since, self.clock.return_value)
        self.assertEqual(self.bulk(True)['affected'], 0)
        self.assertEqual(self.cycle(), {Status.ACCEPTED: 1})
        self.assertFalse(second.email_deliveries.exists())

    def test_archive_continue_preserves_catchup_and_pause_restore_interrupts_it(self):
        reminder = self.reminder()
        self.archive('pause')
        self.assertFalse(self.cycle())
        self.clock.return_value += timedelta(days=1)
        self.restore('enable')
        self.assertFalse(self.cycle())
        future = self.reminder(self.clock.return_value + timedelta(minutes=1))
        self.archive('continue')
        self.clock.return_value += timedelta(minutes=2)
        self.assertEqual(self.cycle(), {Status.ACCEPTED: 1})
        self.assertFalse(reminder.email_deliveries.exists())
        self.assertEqual(future.email_deliveries.get().status, Status.ACCEPTED)

    def test_restore_disable_and_archived_bulk_enable_are_honored(self):
        reminder = self.reminder()
        self.archive('continue')
        self.restore('disable')
        reminder.refresh_from_db()
        self.assertFalse(reminder.enabled)
        self.archive('continue')
        self.clock.return_value += timedelta(minutes=1)
        self.bulk(True)
        reminder.refresh_from_db()
        self.assertTrue(reminder.enabled)
        self.assertEqual(reminder.email_enabled_since, self.clock.return_value)
        self.assertFalse(self.cycle())

    def test_first_verification_after_due_prevents_catchup(self):
        self.account.verified_email = self.account.verified_at = self.account.ownership_started_at = None
        self.account.save()
        self.reminder()
        self.clock.return_value += timedelta(days=1)
        self.replace_email('first@example.test')
        self.assertFalse(self.cycle())

    def test_verified_replacement_does_not_redirect_unsent_overdue_schedule(self):
        self.reminder()
        self.clock.return_value += timedelta(days=1)
        self.replace_email('replacement@example.test')
        self.account.refresh_from_db()
        self.assertEqual(self.account.verified_at, HISTORY)
        self.assertEqual(self.account.ownership_started_at, self.clock.return_value)
        self.assertFalse(self.cycle())

    def test_retry_schedule_and_exhaustion_survive_independent_cycles(self):
        reminder = self.reminder()
        delivery = self.temporary_failure(reminder)
        self.assertEqual(delivery.next_retry_at, NOW + timedelta(minutes=1))
        with patch.object(EmailBackend, 'send_messages', side_effect=TemporaryEmailDeliveryError) as sender:
            for attempt, minute, next_minute in ((2, 1, 6), (3, 6, 21), (4, 21, None)):
                due = NOW + timedelta(minutes=minute)
                self.clock.return_value = due - timedelta(microseconds=1)
                self.assertFalse(self.cycle())
                self.clock.return_value = due
                self.cycle()
                delivery.refresh_from_db()
                self.assertEqual(delivery.attempt_count, attempt)
                if next_minute is not None:
                    self.assertEqual(delivery.next_retry_at, NOW + timedelta(minutes=next_minute))
            self.assertEqual(delivery.status, Status.EXHAUSTED)
            self.assertIsNone(delivery.next_retry_at)
            self.clock.return_value += timedelta(days=1)
            self.assertFalse(self.cycle())
            self.assertEqual(sender.call_count, 3)

    def test_retry_outside_original_schedule_boundary_expires(self):
        reminder = self.reminder(NOW - timedelta(days=7))
        delivery = self.temporary_failure(reminder)
        self.clock.return_value += timedelta(minutes=1)
        self.assertEqual(self.cycle(), {Status.EXPIRED: 1})
        delivery.refresh_from_db()
        self.assertEqual(delivery.attempt_count, 1)

    def test_permanent_and_uncertain_backend_outcomes_are_terminal(self):
        self.reminder()
        with patch.object(EmailBackend, 'send_messages', side_effect=PermanentEmailDeliveryError):
            self.assertEqual(self.cycle(), {Status.PERMANENT_FAILURE: 1})
        self.reminder()
        with patch.object(EmailBackend, 'send_messages', side_effect=TimeoutError):
            self.assertEqual(self.cycle(), {Status.UNCERTAIN: 1})
        self.reminder()
        with patch.object(EmailBackend, 'send_messages', return_value=0):
            self.assertEqual(self.cycle(), {Status.UNCERTAIN: 1})
        self.clock.return_value += timedelta(days=1)
        self.assertFalse(self.cycle())

    def test_current_disablement_cancels_retry_before_next_retry_time(self):
        reminder = self.reminder()
        delivery = self.temporary_failure(reminder)
        self.clock.return_value += timedelta(seconds=10)
        self.notify(False)
        self.assertEqual(self.cycle(), {Status.INVALIDATED: 1})
        self.notify(True)
        self.clock.return_value += timedelta(minutes=1)
        self.assertFalse(self.cycle())
        delivery.refresh_from_db()
        self.assertEqual(delivery.attempt_count, 1)

    def test_account_disable_and_restore_between_polls_cancels_retry(self):
        self.temporary_failure(self.reminder())
        self.clock.return_value += timedelta(minutes=1)
        self.notify(False)
        self.notify(True)
        self.assertEqual(self.cycle(), {Status.INVALIDATED: 1})

    def test_individual_disable_and_restore_between_polls_cancels_retry(self):
        reminder = self.reminder()
        self.temporary_failure(reminder)
        self.clock.return_value += timedelta(minutes=1)
        self.edit(reminder, enabled=False)
        self.edit(reminder, enabled=True)
        self.assertEqual(self.cycle(), {Status.INVALIDATED: 1})

    def test_bulk_disable_and_archive_pause_cancel_interrupted_retries(self):
        reminder = self.reminder()
        self.temporary_failure(reminder)
        self.clock.return_value += timedelta(minutes=1)
        self.bulk(False)
        self.bulk(True)
        self.assertEqual(self.cycle(), {Status.INVALIDATED: 1})
        upcoming = self.reminder(self.clock.return_value)
        self.temporary_failure(upcoming)
        self.clock.return_value += timedelta(minutes=1)
        self.archive('pause')
        self.restore('enable')
        self.assertEqual(self.cycle(), {Status.INVALIDATED: 1})

    def test_account_deactivate_reactivate_cancels_retry(self):
        self.temporary_failure(self.reminder())
        get_user_model().objects.filter(pk=self.user.pk).update(is_active=False)
        get_user_model().objects.filter(pk=self.user.pk).update(is_active=True)
        self.preferences.refresh_from_db()
        self.assertIsNotNone(self.preferences.reminder_account_reactivated_at)
        self.clock.return_value = NOW + timedelta(minutes=1)
        self.assertEqual(self.cycle(), {Status.INVALIDATED: 1})

    def test_pending_replacement_archive_continue_and_description_change_preserve_retry(self):
        reminder = self.reminder()
        delivery = self.temporary_failure(reminder)
        self.account.pending_email = 'pending@example.test'
        self.account.save(update_fields=['pending_email'])
        self.archive('continue')
        self.edit(reminder, note='Another description')
        self.clock.return_value += timedelta(minutes=1)
        self.assertEqual(self.cycle(), {Status.ACCEPTED: 1})
        self.assertEqual(mail.outbox[0].to, ['reminder@example.test'])
        delivery.refresh_from_db()
        self.assertEqual(delivery.attempt_count, 2)

    def test_removal_and_readd_same_address_do_not_revive_pending_retry(self):
        self.temporary_failure(self.reminder())
        self.clock.return_value += timedelta(seconds=10)
        remove_email(self.user.pk, 'synthetic-password')
        self.assertEqual(self.cycle(), {Status.INVALIDATED: 1})
        self.replace_email('reminder@example.test')
        self.clock.return_value += timedelta(minutes=1)
        self.assertFalse(self.cycle())

    def test_verified_replacement_cancels_retry_without_redirecting(self):
        self.temporary_failure(self.reminder())
        self.clock.return_value += timedelta(minutes=1)
        self.replace_email('replacement@example.test')
        self.assertEqual(self.cycle(), {Status.INVALIDATED: 1})
        self.assertFalse(mail.outbox)

    def test_removal_and_readd_between_polls_invalidates_retry(self):
        self.temporary_failure(self.reminder())
        self.clock.return_value += timedelta(minutes=1)
        remove_email(self.user.pk, 'synthetic-password')
        self.replace_email('reminder@example.test')
        self.assertEqual(self.cycle(), {Status.INVALIDATED: 1})

    def test_explicit_future_reschedule_cancels_old_retry_and_creates_new_identity(self):
        reminder = self.reminder()
        old = self.temporary_failure(reminder)
        self.edit(reminder, due_date='2026-12-11', due_time='09:00')
        old.refresh_from_db()
        self.assertEqual(old.status, Status.INVALIDATED)
        self.assertEqual(reminder.schedule_revision, 2)
        self.assertFalse(self.cycle())
        self.clock.return_value = reminder.scheduled_email_at
        self.assertEqual(self.cycle(), {Status.ACCEPTED: 1})
        self.assertEqual(reminder.email_deliveries.get(schedule_revision=2).attempt_count, 1)

    def test_new_backdated_schedule_remains_in_app_only(self):
        response = self.client.post(
            self.application_url + 'reminders/', {'title': 'Past reminder', 'due_date': '2026-12-09'},
            format='json',
        )
        self.assertEqual(response.status_code, 201)
        self.assertFalse(self.cycle())
        self.assertEqual(self.client.get(self.application_url).data['next_reminder']['id'], response.data['id'])

    def test_accepted_schedule_survives_toggles_and_explicit_reschedule_creates_new_identity(self):
        reminder = self.reminder()
        self.assertEqual(self.cycle(), {Status.ACCEPTED: 1})
        self.edit(reminder, enabled=False)
        self.edit(reminder, enabled=True, title='Renamed')
        self.assertFalse(self.cycle())
        self.edit(reminder, due_date='2026-12-11', due_time='09:00')
        self.clock.return_value = reminder.scheduled_email_at
        self.assertEqual(self.cycle(), {Status.ACCEPTED: 1})
        self.assertEqual(reminder.email_deliveries.filter(status=Status.ACCEPTED).count(), 2)

    def test_preserve_absolute_keeps_retry_identity_and_displays_in_new_timezone(self):
        reminder = self.reminder()
        delivery = self.temporary_failure(reminder)
        response = self.client.post(
            TIMEZONE + 'change/', {'timezone': 'America/New_York', 'expected_revision': 1,
                                  'schedule_policy': 'preserve_absolute'}, format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        reminder.refresh_from_db()
        self.assertEqual(reminder.schedule_revision, 1)
        self.clock.return_value += timedelta(minutes=1)
        self.assertEqual(self.cycle(), {Status.ACCEPTED: 1})
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, Status.ACCEPTED)
        self.assertIn('03:00 PM EST', mail.outbox[0].body)

    def test_timezone_preview_and_recalculation_protect_ledger_identities(self):
        due = NOW + timedelta(days=1)
        for status in (Status.ACCEPTED, Status.UNCERTAIN, Status.EXHAUSTED, Status.INVALIDATED,
                       Status.PERMANENT_FAILURE, Status.EXPIRED):
            reminder = self.reminder(due)
            ReminderDelivery.objects.create(
                reminder=reminder, schedule_revision=1, scheduled_at=due, eligible_since=HISTORY,
                ownership_revision=1, attempt_count=1, status=status,
                accepted_at=NOW if status == Status.ACCEPTED else None,
            )
        eligible = self.reminder(due, enabled=False)
        self.archive('continue')
        target = {'timezone': 'America/New_York'}
        preview = self.client.post(TIMEZONE + 'change-preview/', target, format='json')
        self.assertEqual(preview.data['affected_count'], 1)
        response = self.client.post(TIMEZONE + 'change/', {
            **target, 'expected_revision': 1, 'schedule_policy': 'preserve_local',
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        eligible.refresh_from_db()
        self.assertEqual(eligible.schedule_revision, 2)
        self.assertEqual(self.application.reminders.filter(schedule_revision=1).count(), 6)

    def test_abandoned_attempt_is_uncertain_even_if_dispatch_not_started(self):
        reminder = self.reminder()
        delivery = claim_initial(reminder.pk, self.window)
        self.clock.return_value += CLAIM_LIFETIME
        self.assertEqual(self.cycle(), {Status.UNCERTAIN: 1})
        delivery.refresh_from_db()
        self.assertEqual(delivery.failure_class, Outcome.ABANDONED)
        self.assertFalse(self.cycle())
        self.assertFalse(mail.outbox)

    def test_db_failure_after_backend_acceptance_does_not_resend(self):
        reminder = self.reminder()
        with patch('api.reminder_delivery.finalize', side_effect=DatabaseError):
            with self.assertRaises(DatabaseError):
                self.cycle()
        delivery = reminder.email_deliveries.get()
        self.assertEqual(delivery.status, Status.CLAIMED)
        self.assertIsNotNone(delivery.dispatch_started_at)
        self.assertEqual(len(mail.outbox), 1)
        self.clock.return_value += CLAIM_LIFETIME
        self.assertEqual(self.cycle(), {Status.UNCERTAIN: 1})
        self.assertFalse(self.cycle())
        self.assertEqual(len(mail.outbox), 1)

    def test_shutdown_finishes_current_attempt_without_claiming_next(self):
        self.reminder()
        second = self.reminder()
        stopping = Event()
        send = EmailBackend.send_messages

        def accept_and_stop(backend, messages):
            stopping.set()
            return send(backend, messages)

        with patch.object(EmailBackend, 'send_messages', autospec=True, side_effect=accept_and_stop):
            self.assertEqual(process_cycle(self.window, stopping=stopping.is_set), {Status.ACCEPTED: 1})
        self.assertFalse(second.email_deliveries.exists())


@override_settings(
    FRONTEND_BASE_URL='https://squareone.example',
    REMINDER_WORKER_ENABLED='true',
    REMINDER_WORKER_ALLOW_SIMULATION=True,
)
class ReminderCommandTests(Fixtures, TransactionTestCase):
    def command(self, *args):
        stdout, stderr = StringIO(), StringIO()
        call_command('process_reminder_emails', *args, stdout=stdout, stderr=stderr)
        return stdout.getvalue(), stderr.getvalue()

    @override_settings(REMINDER_WORKER_ENABLED='false')
    def test_disabled_worker_never_queries_reminders(self):
        self.reminder()
        with self.assertNumQueries(0):
            stdout, _ = self.command('--once')
        self.assertIn('disabled', stdout)

    def test_invalid_configuration_fails_before_database_access(self):
        for setting, value in (
            ('REMINDER_WORKER_ENABLED', 'sometimes'), ('REMINDER_WORKER_POLL_SECONDS', '0'),
            ('REMINDER_WORKER_POLL_SECONDS', '1.5'), ('REMINDER_WORKER_POLL_SECONDS', '100000'),
            ('REMINDER_WORKER_CATCHUP_DAYS', '-7'), ('REMINDER_WORKER_CATCHUP_DAYS', 'never'),
        ):
            with self.subTest(setting=setting, value=value), override_settings(**{setting: value}):
                with self.assertNumQueries(0), self.assertRaisesRegex(CommandError, setting):
                    self.command('--once')

    def test_default_check_reports_configuration_and_activation_readiness(self):
        with override_settings(REMINDER_WORKER_ENABLED='false'):
            stdout, _ = self.command('--check')
        self.assertIn('poll_seconds=60 catchup_days=7 batch_size=50 activation=awaiting activation', stdout)

    def test_pending_migrations_prevent_processing(self):
        with patch.object(MigrationExecutor, 'migration_plan', return_value=[object()]):
            with self.assertRaisesRegex(CommandError, 'Apply Django migrations'):
                self.command('--once', '--simulate')
        self.assertFalse(ReminderDelivery.objects.exists())

    def test_simulation_requires_explicit_test_setting_and_in_memory_backend(self):
        with override_settings(REMINDER_WORKER_ALLOW_SIMULATION=False):
            with self.assertRaisesRegex(CommandError, 'isolated Django test'):
                self.command('--once', '--simulate')
        with override_settings(EMAIL_BACKEND='django.core.mail.backends.console.EmailBackend'):
            with self.assertRaisesRegex(CommandError, 'isolated Django test'):
                self.command('--once', '--simulate')
        with self.assertRaisesRegex(CommandError, 'requires a supported external email backend'):
            self.command('--once')
        with self.assertRaisesRegex(CommandError, 'requires a supported external email backend'):
            self.command('--activate')
        self.assertFalse(ReminderDeliveryActivation.objects.exists())

    @override_settings(EMAIL_BACKEND='api.email_service.DisabledEmailBackend')
    def test_disabled_backend_cannot_activate_or_consume_opportunities(self):
        self.reminder()
        with self.assertRaisesRegex(CommandError, 'supported external'):
            self.command('--once')
        self.assertFalse(ReminderDelivery.objects.exists())

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.console.EmailBackend')
    def test_console_backend_cannot_activate_or_consume_opportunities(self):
        self.reminder()
        for action in ('--once', '--activate'):
            with self.assertRaisesRegex(CommandError, 'supported external'):
                self.command(action)
        self.assertFalse(ReminderDeliveryActivation.objects.exists())
        self.assertFalse(ReminderDelivery.objects.exists())

    def test_simulated_command_uses_real_template_and_persists_isolated_result(self):
        reminder = self.reminder()
        stdout, _ = self.command('--once', '--simulate')
        self.assertIn('mode=simulated', stdout)
        self.assertIn('accepted=1', stdout)
        self.assertIn('no eligible work', self.command('--once', '--simulate')[0])
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(reminder.email_deliveries.get().simulated)
        self.assertFalse(ReminderDeliveryActivation.objects.exists())
        actual_window = DeliveryWindow(HISTORY, timedelta(days=7))
        self.assertIsNotNone(claim_initial(reminder.pk, actual_window))

    @override_settings(
        EMAIL_BACKEND='api.test_reminder_delivery.ControlledAcceptanceBackend',
        REMINDER_ACTUAL_EMAIL_BACKENDS={'api.test_reminder_delivery.ControlledAcceptanceBackend'},
    )
    def test_actual_activation_is_required_inclusive_persistent_and_idempotent(self):
        backlog = self.reminder(NOW - timedelta(seconds=1))
        at_cutoff = self.reminder()
        with self.assertRaisesRegex(CommandError, 'awaiting explicit activation'):
            self.command('--once')
        self.assertFalse(ReminderDelivery.objects.exists())
        self.assertIn('created', self.command('--activate')[0])
        self.assertIn('accepted=1', self.command('--once')[0])
        self.clock.return_value += timedelta(minutes=1)
        self.assertIn('already exists', self.command('--activate')[0])
        self.assertEqual(ReminderDeliveryActivation.objects.get().activated_at, NOW)
        self.assertFalse(backlog.email_deliveries.exists())
        self.assertFalse(at_cutoff.email_deliveries.get().simulated)
        self.assertIn('no eligible work', self.command('--once')[0])
        self.edit(backlog, due_date='2026-12-11', due_time='09:00')
        self.clock.return_value = backlog.scheduled_email_at
        self.assertIn('accepted=1', self.command('--once')[0])

    def test_command_restarts_preserve_retry_timing_interruption_and_uncertainty(self):
        retry, interrupted, uncertain = [self.reminder() for _ in range(3)]
        send = EmailBackend.send_messages

        def first_cycle(backend, messages):
            if first_cycle.outcomes:
                raise first_cycle.outcomes.pop(0)
            return send(backend, messages)

        first_cycle.outcomes = [TemporaryEmailDeliveryError(), TemporaryEmailDeliveryError(), TimeoutError()]
        with patch.object(EmailBackend, 'send_messages', autospec=True, side_effect=first_cycle):
            stdout, stderr = self.command('--once', '--simulate')
        self.assertIn('retry=2 uncertain=1', stdout)
        self.assertIn('status=uncertain', stderr)
        self.assertNotIn('reminder@example.test', stdout + stderr)
        self.assertEqual(retry.email_deliveries.get().next_retry_at, NOW + timedelta(minutes=1))
        self.clock.return_value += timedelta(seconds=30)
        self.edit(interrupted, enabled=False)
        self.edit(interrupted, enabled=True)
        self.assertIn('invalidated=1', self.command('--once', '--simulate')[0])
        self.clock.return_value += timedelta(seconds=30)
        self.assertIn('accepted=1', self.command('--once', '--simulate')[0])
        self.assertEqual(retry.email_deliveries.get().attempt_count, 2)
        self.assertEqual(interrupted.email_deliveries.get().attempt_count, 1)
        self.assertEqual(uncertain.email_deliveries.get().status, Status.UNCERTAIN)
        self.assertFalse(ReminderDeliveryActivation.objects.exists())

    @override_settings(**SES_SETTINGS)
    def test_ses_actual_ledger_retries_only_confirmed_temporary_failures(self):
        self.account.verified_email = SENDER
        self.account.save(update_fields=['verified_email'])
        retry, rejected, timeout, server_error = [self.reminder() for _ in range(4)]
        with patch('api.email_backends.boto3.client') as factory:
            send = factory.return_value.send_email
            send.side_effect = [
                provider_error('TooManyRequestsException', 429),
                provider_error('MessageRejected', 400),
                ReadTimeoutError(endpoint_url='https://ses.example.test'),
                provider_error('InternalFailure', 500),
                {'MessageId': 'synthetic-accepted'},
            ]
            with self.assertRaisesRegex(CommandError, 'awaiting explicit activation'):
                self.command('--once')
            factory.assert_not_called()
            with override_settings(AWS_SES_SECRET_ACCESS_KEY=''):
                with self.assertRaisesRegex(CommandError, 'AWS_SES_SECRET_ACCESS_KEY'):
                    self.command('--activate')
            self.assertFalse(ReminderDeliveryActivation.objects.exists())
            self.assertIn('created', self.command('--activate')[0])
            self.assertIn('permanent_failure=1 retry=1 uncertain=2', self.command('--once')[0])
            self.assertEqual(send.call_count, 4)
            self.assertEqual(retry.email_deliveries.get().next_retry_at, NOW + timedelta(minutes=1))
            self.assertEqual(rejected.email_deliveries.get().status, Status.PERMANENT_FAILURE)
            self.assertEqual(timeout.email_deliveries.get().status, Status.UNCERTAIN)
            self.assertEqual(server_error.email_deliveries.get().status, Status.UNCERTAIN)
            self.assertIn('no eligible work', self.command('--once')[0])
            self.clock.return_value += timedelta(minutes=1)
            self.assertIn('accepted=1', self.command('--once')[0])
            self.assertIn('no eligible work', self.command('--once')[0])
            self.assertEqual(send.call_count, 5)
            self.assertEqual(factory.call_args.kwargs['config'].retries['total_max_attempts'], 1)
        delivery = retry.email_deliveries.get()
        self.assertFalse(delivery.simulated)
        self.assertEqual(delivery.status, Status.ACCEPTED)
        self.assertEqual(delivery.attempt_count, 2)
        self.assertEqual(delivery.accepted_at, NOW + timedelta(minutes=1))

    @override_settings(**SES_SETTINGS)
    def test_ses_retry_revalidates_ownership_eligibility_and_schedule_revision(self):
        self.account.verified_email = SENDER
        self.account.save(update_fields=['verified_email'])
        invalidated_by_switch, invalidated_by_revision, invalidated_by_ownership = [
            self.reminder() for _ in range(3)
        ]
        with patch('api.email_backends.boto3.client') as factory:
            send = factory.return_value.send_email
            send.side_effect = provider_error('TooManyRequestsException', 429)
            self.command('--activate')
            self.assertIn('retry=3', self.command('--once')[0])
            self.edit(invalidated_by_switch, enabled=False)
            self.edit(invalidated_by_switch, enabled=True)
            self.edit(invalidated_by_revision, due_date='2026-12-11', due_time='09:00')
            self.assertEqual(invalidated_by_revision.email_deliveries.get().status, Status.INVALIDATED)
            self.clock.return_value += timedelta(seconds=30)
            self.assertIn('invalidated=1', self.command('--once')[0])
            self.replace_email('replacement@example.test')
            self.clock.return_value += timedelta(seconds=30)
            self.assertIn('invalidated=1', self.command('--once')[0])
            self.assertEqual(send.call_count, 3)
            for reminder in (invalidated_by_switch, invalidated_by_revision, invalidated_by_ownership):
                self.assertEqual(reminder.email_deliveries.get().status, Status.INVALIDATED)

    @override_settings(
        EMAIL_BACKEND='api.test_reminder_delivery.ControlledAcceptanceBackend',
        REMINDER_ACTUAL_EMAIL_BACKENDS={'api.test_reminder_delivery.ControlledAcceptanceBackend'},
        REMINDER_WORKER_POLL_SECONDS='12',
    )
    def test_polling_waits_and_term_handler_stops_loop(self):
        ReminderDeliveryActivation.objects.create()
        previous_handler = signal.getsignal(signal.SIGTERM)

        def first_wait(interval):
            self.assertEqual(interval, 12)
            signal.raise_signal(signal.SIGTERM)

        with patch('api.management.commands.process_reminder_emails.Event', wraps=Event) as event_factory:
            event = Event()
            self.enterContext(patch.object(event, 'wait', side_effect=first_wait))
            event_factory.return_value = event
            with patch('api.management.commands.process_reminder_emails.process_cycle', side_effect=DatabaseError) as cycle:
                stdout, stderr = self.command()
        cycle.assert_called_once()
        self.assertIn('database operation failed', stderr)
        self.assertIn('stopped', stdout)
        self.assertIs(signal.getsignal(signal.SIGTERM), previous_handler)


@override_settings(FRONTEND_BASE_URL='https://squareone.example')
class ReminderClaimConcurrencyTests(Fixtures, TransactionTestCase):
    def concurrent(self, *actions):
        gate = Barrier(len(actions))

        def run(action):
            try:
                gate.wait(timeout=10)
                return action()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(actions)) as pool:
            results = [pool.submit(run, action) for action in actions]
            return [result.result(timeout=15) for result in results]

    def test_two_connections_can_only_claim_initial_attempt_once(self):
        reminder = self.reminder()
        claim = lambda: claim_initial(reminder.pk, self.window)
        results = self.concurrent(claim, claim)
        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(reminder.email_deliveries.count(), 1)

    def test_two_connections_can_only_claim_due_retry_once(self):
        reminder = self.reminder()
        delivery = self.temporary_failure(reminder)
        self.clock.return_value += timedelta(minutes=1)
        claim = lambda: claim_retry(delivery.pk, reminder.pk, self.window)[0]
        results = self.concurrent(claim, claim)
        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(reminder.email_deliveries.get().attempt_count, 2)

    def test_busy_reminder_row_is_skipped_while_unrelated_work_can_be_claimed(self):
        busy, available = self.reminder(), self.reminder()
        with transaction.atomic():
            ApplicationReminder.objects.select_for_update().get(pk=busy.pk)

            def attempt():
                return claim_initial(busy.pk, self.window), claim_initial(available.pk, self.window)

            with ThreadPoolExecutor(max_workers=1) as pool:
                def threaded():
                    try:
                        return attempt()
                    finally:
                        connections.close_all()

                blocked, free = pool.submit(threaded).result(timeout=10)
        self.assertIsNone(blocked)
        self.assertEqual(free.reminder_id, available.pk)

    def test_constraint_rejects_duplicate_identity_and_claim_rollback_leaves_no_row(self):
        reminder = self.reminder()
        create = ReminderDelivery.objects.get_or_create

        def abort(*args, **kwargs):
            create(*args, **kwargs)
            raise DatabaseError('rollback after insert')

        with patch.object(ReminderDelivery.objects, 'get_or_create', side_effect=abort):
            with self.assertRaises(DatabaseError):
                claim_initial(reminder.pk, self.window)
        self.assertFalse(reminder.email_deliveries.exists())
        delivery = claim_initial(reminder.pk, self.window)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ReminderDelivery.objects.create(
                reminder=reminder, simulated=True, schedule_revision=1, scheduled_at=NOW,
                eligible_since=HISTORY, ownership_revision=1, status=Status.UNCERTAIN, attempt_count=1,
            )
        self.assertEqual(reminder.email_deliveries.get().claim_id, delivery.claim_id)

    def test_committed_schedule_edit_between_claim_and_dispatch_blocks_stale_worker(self):
        reminder = self.reminder()
        claimed, edited = Event(), Event()

        def worker():
            delivery = claim_initial(reminder.pk, self.window)
            claimed.set()
            self.assertTrue(edited.wait(10))
            return dispatch(delivery, self.window)

        def editor():
            self.assertTrue(claimed.wait(10))
            try:
                self.edit(reminder, due_date='2026-12-11')
            finally:
                edited.set()

        with patch('api.reminder_delivery.send_application_reminder') as sender:
            self.concurrent(worker, editor)
        sender.assert_not_called()
        self.assertEqual(reminder.email_deliveries.get().status, Status.INVALIDATED)

    def test_committed_eligibility_change_between_claim_and_dispatch_is_revalidated(self):
        reminder = self.reminder()
        claimed, changed = Event(), Event()

        def worker():
            delivery = claim_initial(reminder.pk, self.window)
            claimed.set()
            self.assertTrue(changed.wait(10))
            return dispatch(delivery, self.window)

        def disable():
            self.assertTrue(claimed.wait(10))
            try:
                self.notify(False)
            finally:
                changed.set()

        with patch('api.reminder_delivery.send_application_reminder') as sender:
            status, _ = self.concurrent(worker, disable)
        self.assertEqual(status, Status.INVALIDATED)
        sender.assert_not_called()

    def test_only_one_connection_can_cross_dispatch_boundary_for_same_claim(self):
        delivery = claim_initial(self.reminder().pk, self.window)
        prepare = lambda: prepare_dispatch(delivery, self.window)[0]
        results = self.concurrent(prepare, prepare)
        self.assertEqual(sum(result is not None for result in results), 1)

    def test_backend_call_runs_after_claim_commit_without_blocking_lifecycle_writes(self):
        reminder = self.reminder()
        entered, edited = Event(), Event()

        def accept(*args, **kwargs):
            self.assertFalse(connection.in_atomic_block)
            self.assertIsNotNone(reminder.email_deliveries.get().dispatch_started_at)
            entered.set()
            self.assertTrue(edited.wait(10))

        def edit_during_dispatch():
            self.assertTrue(entered.wait(10))
            try:
                self.edit(reminder, note='Changed while the backend was responding')
            finally:
                edited.set()

        with patch('api.reminder_delivery.send_application_reminder', side_effect=accept):
            result, _ = self.concurrent(self.cycle, edit_during_dispatch)
        self.assertEqual(result, {Status.ACCEPTED: 1})

    def test_recovery_fences_late_finalize_from_another_connection(self):
        reminder = self.reminder()
        delivery = claim_initial(reminder.pk, self.window)
        prepared, _ = prepare_dispatch(delivery, self.window)
        self.assertIsNotNone(prepared)
        self.clock.return_value += CLAIM_LIFETIME
        recovered = Event()

        def recover():
            try:
                self.assertEqual(self.cycle(), {Status.UNCERTAIN: 1})
            finally:
                recovered.set()

        def late_result():
            self.assertTrue(recovered.wait(10))
            return finalize(delivery, self.window, Status.ACCEPTED)

        _, result = self.concurrent(recover, late_result)
        self.assertIsNone(result)
        self.assertEqual(reminder.email_deliveries.get().failure_class, Outcome.ABANDONED)
        self.assertFalse(self.cycle())


class ReminderDeliveryMigrationTests(TransactionTestCase):
    def test_existing_schedules_and_email_state_survive_without_activation(self):
        executor = MigrationExecutor(connection)
        before = [('api', '0014_timezone_reminder_scheduling')]
        latest = executor.loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        executor.migrate(before)
        old = executor.loader.project_state(before).apps
        user = old.get_model('auth', 'User').objects.create(username='legacy-m8-account', date_joined=HISTORY)
        old.get_model('api', 'AccountEmail').objects.create(
            user_id=user.pk, verified_email='legacy@example.test', verified_at=HISTORY, ownership_revision=6,
        )
        application = old.get_model('api', 'Application').objects.create(
            owner_id=user.pk, job_title='Engineer', company='Test Company', archived_at=HISTORY,
        )
        scheduled = old.get_model('api', 'ApplicationReminder').objects.create(
            application_id=application.pk, title='Future or previously due', due_date=NOW.date(),
            scheduled_email_at=NOW, schedule_revision=5, schedule_timezone='UTC', enabled=False,
        )
        legacy = old.get_model('api', 'ApplicationReminder').objects.create(
            application_id=application.pk, title='Legacy in-app reminder', due_date=HISTORY.date(),
        )

        MigrationExecutor(connection).migrate(latest)
        current = ApplicationReminder.objects.get(pk=scheduled.pk)
        self.assertEqual(current.schedule_revision, 5)
        self.assertEqual(current.scheduled_email_at, NOW)
        self.assertFalse(current.enabled)
        self.assertEqual(current.application.archived_at, HISTORY)
        self.assertIsNotNone(current.email_enabled_since)
        self.assertIsNone(ApplicationReminder.objects.get(pk=legacy.pk).scheduled_email_at)
        account = AccountEmail.objects.get(user_id=user.pk)
        self.assertEqual(account.verified_at, HISTORY)
        self.assertEqual(account.ownership_revision, 6)
        self.assertIsNotNone(account.ownership_started_at)
        self.assertFalse(ReminderDeliveryActivation.objects.exists())
        self.assertFalse(ReminderDelivery.objects.exists())
