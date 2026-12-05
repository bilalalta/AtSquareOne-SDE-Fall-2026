from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, time
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.db import connection, connections
from django.db.migrations.executor import MigrationExecutor
from django.test import SimpleTestCase, TransactionTestCase
from rest_framework.test import APIClient, APITestCase

from .models import AccountEmail, Application, ApplicationReminder, NotificationPreferences
from .reminder_scheduling import calculate_schedule


User = get_user_model()
ROOT = '/api/auth/timezone/'
NOW = datetime(2026, 12, 9, 12, tzinfo=UTC)


class ScheduleConversionTests(SimpleTestCase):
    def test_iana_conversion_and_dst_policies(self):
        cases = [
            ('America/Chicago', date(2026, 12, 10), None, '2026-12-10T15:00:00+00:00', ''),
            ('America/Chicago', date(2026, 12, 10), time(14, 30), '2026-12-10T20:30:00+00:00', ''),
            ('America/Chicago', date(2026, 3, 8), time(2, 30), '2026-03-08T08:30:00+00:00', 'gap'),
            ('America/Chicago', date(2026, 11, 1), time(1, 30), '2026-11-01T06:30:00+00:00', 'overlap'),
            ('Asia/Kolkata', date(2026, 7, 1), time(0, 15), '2026-06-30T18:45:00+00:00', ''),
            ('Asia/Kolkata', date(2026, 1, 1), time(0, 15), '2025-12-31T18:45:00+00:00', ''),
            ('Australia/Lord_Howe', date(2026, 10, 4), time(2, 15), '2026-10-03T15:45:00+00:00', 'gap'),
            ('Pacific/Apia', date(2011, 12, 30), None, '2011-12-30T19:00:00+00:00', 'gap'),
        ]
        for identifier, due_date, due_time, expected, adjustment in cases:
            with self.subTest(identifier=identifier, due_date=due_date):
                instant, kind = calculate_schedule(due_date, due_time, identifier)
                self.assertEqual(instant, datetime.fromisoformat(expected))
                self.assertIs(instant.tzinfo, UTC)
                self.assertEqual(kind, adjustment)


class TimezoneSchedulingTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user('timezone-owner')
        self.other = User.objects.create_user('timezone-other')
        self.application = Application.objects.create(owner=self.user, job_title='Engineer', company='Example')
        self.reminders = f'/api/applications/{self.application.pk}/reminders/'
        self.client.force_authenticate(self.user)
        clock = patch('api.timezone_views.timezone.now', return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)

    def post(self, url, **data):
        return self.client.post(url, data, format='json')

    def initialize(self, identifier='America/Chicago'):
        return self.post(ROOT + 'initialize/', timezone=identifier)

    def change(self, identifier, revision=1, policy=None, source='manual'):
        payload = {'timezone': identifier, 'expected_revision': revision, 'source': source}
        if policy is not None:
            payload['schedule_policy'] = policy
        return self.post(ROOT + 'change/', **payload)

    def reminder(self, **overrides):
        response = self.post(self.reminders, title='Follow up', **{'due_date': '2026-12-10', **overrides})
        self.assertEqual(response.status_code, 201, response.data)
        return response.data

    def test_timezone_endpoints_require_authentication(self):
        self.client.force_authenticate(None)
        for path in [ROOT, '/api/auth/timezones/']:
            self.assertEqual(self.client.get(path).status_code, 401)
        for action in ['initialize', 'change-preview', 'change', 'reminder-preview']:
            self.assertEqual(self.post(f'{ROOT}{action}/').status_code, 401)

    def test_initialization_is_account_scoped_and_resolves_aliases(self):
        self.assertEqual(self.client.get(ROOT).data, {
            'timezone': 'UTC', 'source': None, 'initialized': False, 'revision': 0,
        })
        self.assertEqual(self.initialize('US/Central').data['timezone'], 'America/Chicago')
        self.assertEqual(self.initialize('Asia/Tokyo').data, self.client.get(ROOT).data)
        self.assertEqual(self.client.get(ROOT).data['source'], 'browser')
        self.assertFalse(AccountEmail.objects.filter(user=self.user).exists())
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(ROOT + f'?owner={self.user.pk}').status_code, 400)
        self.assertEqual(self.client.get(ROOT).data['revision'], 0)
        denied = self.post(ROOT + 'initialize/', timezone='Asia/Tokyo', owner=self.user.pk)
        self.assertEqual(denied.status_code, 400)
        self.assertEqual(self.change('Asia/Calcutta', revision=0).data['timezone'], 'Asia/Kolkata')
        self.assertEqual(self.initialize().data['source'], 'manual')
        self.assertEqual(NotificationPreferences.objects.get(user=self.user).timezone, 'America/Chicago')

    def test_catalog_validation_and_utc_fallback(self):
        catalog = self.client.get('/api/auth/timezones/').data['timezones']
        self.assertGreater(len(catalog), 300)
        self.assertEqual(catalog, sorted(set(catalog)))
        for identifier in ['UTC', 'Australia/Lord_Howe', 'Asia/Baghdad', 'Africa/Nairobi', 'Pacific/Auckland']:
            self.assertIn(identifier, catalog)
        for identifier in ['', 'America/Unknown', '../UTC', 'america/chicago', '+05:30']:
            self.assertEqual(self.initialize(identifier).status_code, 400)
        self.assertEqual(self.client.get(ROOT).data['revision'], 0)
        self.assertEqual(self.initialize(None).data['source'], 'fallback')
        self.assertEqual(self.initialize().data['source'], 'fallback')
        restored = self.change('America/Chicago', source='browser_restored')
        self.assertEqual(restored.data['source'], 'browser_restored')
        self.assertEqual(restored.data['revision'], 2)

    def test_change_validation_and_preference_independence(self):
        self.initialize()
        preferences = NotificationPreferences.objects.get(user=self.user)
        preferences.application_reminder_emails = False
        preferences.resume_upload_confirmation_emails = False
        preferences.save()
        account_email = AccountEmail.objects.create(user=self.user, verified_email='sample@example.test', verified_at=NOW)
        for invalid in [
            {'schedule_policy': 'send_now'}, {'source': 'browser'}, {'owner_id': self.other.pk},
            {'timezone': 'localtime'}, {'expected_revision': -1},
        ]:
            payload = {'timezone': 'America/New_York', 'expected_revision': 1, **invalid}
            self.assertEqual(self.post(ROOT + 'change/', **payload).status_code, 400)
        self.assertEqual(self.change('America/New_York').data['source'], 'manual')
        preferences.refresh_from_db()
        account_email.refresh_from_db()
        self.assertFalse(preferences.application_reminder_emails)
        self.assertFalse(preferences.resume_upload_confirmation_emails)
        self.assertEqual(preferences.application_reminder_emails_enabled_at, self.user.date_joined)
        self.assertEqual(account_email.verified_at, NOW)
        self.assertEqual(self.change('US/Eastern').data['revision'], 2)
        stale = self.change('Asia/Tokyo')
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.data['current']['timezone'], 'America/New_York')
        self.assertEqual(self.initialize().data['source'], 'manual')
        self.assertEqual(len(mail.outbox), 0)

    def test_create_preview_and_persistence(self):
        self.initialize()
        for due_time, utc in [(None, '2026-12-10T15:00:00+00:00'), ('14:30', '2026-12-10T20:30:00+00:00')]:
            with self.subTest(due_time=due_time):
                preview = self.post(ROOT + 'reminder-preview/', due_date='2026-12-10', due_time=due_time)
                saved = self.reminder(due_time=due_time, scheduled_email_at='2099-01-01T00:00:00Z')
                self.assertEqual(preview.status_code, 200, preview.data)
                self.assertEqual(preview.data['scheduled_email_at'], utc)
                self.assertEqual(saved['email_schedule']['local_at'], preview.data['local_at'])
                stored = ApplicationReminder.objects.get(pk=saved['id'])
                self.assertEqual(stored.due_date, date(2026, 12, 10))
                self.assertEqual(stored.due_time, time.fromisoformat(due_time) if due_time else None)
                self.assertEqual(stored.scheduled_email_at, datetime.fromisoformat(utc))
                self.assertEqual(stored.schedule_timezone, 'America/Chicago')
                self.assertEqual(stored.schedule_revision, 1)

    def test_dst_preview_matches_saved_adjustment(self):
        self.initialize()
        fields = {'due_date': '2027-03-14', 'due_time': '02:30'}
        preview = self.post(ROOT + 'reminder-preview/', **fields).data
        saved = self.reminder(**fields)['email_schedule']
        self.assertEqual(saved['local_at'], '2027-03-14T03:30:00-05:00')
        self.assertEqual(saved['adjustment'], 'gap')
        self.assertEqual(preview['scheduled_email_at'], saved['scheduled_email_at'])

    def test_uninitialized_account_can_schedule_using_persistent_fallback(self):
        self.assertEqual(self.reminder()['scheduled_email_at'], '2026-12-10T09:00:00Z')
        self.assertEqual(self.client.get(ROOT).data['source'], 'fallback')
        self.assertEqual(self.initialize().data['timezone'], 'UTC')

    def test_rescheduling_and_non_scheduling_edits(self):
        self.initialize()
        saved = self.reminder(due_time='14:30:27')
        url = f'{self.reminders}{saved["id"]}/'
        self.change('America/New_York', policy='preserve_absolute')
        for values, revision, utc in [
            ({'title': 'An edited title', 'note': 'Description only', 'due_time': '14:30:27'}, 1, '2026-12-10T20:30:27Z'),
            ({'enabled': False}, 1, '2026-12-10T20:30:27Z'),
            ({'reschedule': True}, 2, '2026-12-10T19:30:27Z'),
            ({'due_date': '2026-12-11'}, 3, '2026-12-11T19:30:27Z'),
            ({'due_time': None}, 4, '2026-12-11T14:00:00Z'),
            ({'due_time': '17:55'}, 5, '2026-12-11T22:55:00Z'),
        ]:
            with self.subTest(values=values):
                response = self.client.patch(url, values, format='json')
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data['schedule_revision'], revision)
                self.assertEqual(response.data['scheduled_email_at'], utc)

    def test_timezone_policies_preserve_archive_enablement_owner_and_overdue(self):
        self.initialize()
        future = self.reminder()
        overdue = self.reminder(due_date='2026-12-08')
        other_app = Application.objects.create(owner=self.other, job_title='Engineer', company='Other')
        untouched = ApplicationReminder.objects.create(
            application=other_app, title='Other account', due_date='2026-12-10',
            scheduled_email_at=datetime(2026, 12, 10, 9, tzinfo=UTC), schedule_timezone='UTC', schedule_revision=1,
        )
        prefix = self.reminders.replace('reminders/', '')
        self.assertEqual(self.post(prefix + 'archive/', reminder_action='pause').status_code, 200)
        preview = self.post(ROOT + 'change-preview/', timezone='America/New_York').data
        self.assertEqual(preview['affected_count'], 1)
        self.assertEqual(preview['example']['preserve_absolute']['local_at'], '2026-12-10T10:00:00-05:00')
        self.assertEqual(self.change('America/New_York').data['code'], 'policy_required')
        self.assertEqual(self.change('America/New_York', policy='preserve_absolute').status_code, 200)
        [past, saved] = self.client.get(self.reminders).data
        self.assertEqual(past['scheduled_email_at'], overdue['scheduled_email_at'])
        self.assertEqual(saved['scheduled_email_at'], future['scheduled_email_at'])
        self.assertEqual(saved['email_schedule']['local_at'], '2026-12-10T10:00:00-05:00')
        self.assertEqual(saved['schedule_timezone'], 'America/Chicago')
        self.assertEqual(self.change('Asia/Tokyo', revision=2, policy='preserve_local').status_code, 200)
        changed = ApplicationReminder.objects.get(pk=future['id'])
        self.assertFalse(changed.enabled)
        self.assertIsNotNone(Application.objects.get(pk=self.application.pk).archived_at)
        self.assertEqual(changed.scheduled_email_at, datetime(2026, 12, 10, 0, tzinfo=UTC))
        self.assertEqual(changed.schedule_revision, 2)
        self.assertEqual(self.post(prefix + 'restore/', reminder_action='enable').status_code, 200)
        self.assertEqual(self.post(prefix + 'reminder-control/', enabled=False).status_code, 200)
        changed.refresh_from_db()
        untouched.refresh_from_db()
        self.assertFalse(changed.enabled)
        self.assertEqual(changed.schedule_revision, 2)
        self.assertEqual(untouched.schedule_revision, 1)

    def test_recalculation_uses_dst_rules_and_reports_adjustments(self):
        self.initialize('UTC')
        reminder = self.reminder(due_date='2027-03-14', due_time='02:30')
        result = self.change('America/Chicago', policy='preserve_local')
        self.assertEqual(result.data['adjustments'], {'gap': 1, 'overlap': 0})
        saved = ApplicationReminder.objects.get(pk=reminder['id'])
        self.assertEqual(saved.scheduled_email_at, datetime(2027, 3, 14, 8, 30, tzinfo=UTC))
        self.assertEqual(saved.due_time, time(2, 30))

    def test_recalculation_rejects_overdue_and_rolls_back(self):
        self.initialize()
        self.reminder()
        self.reminder(due_date='2026-12-09', due_time='06:30')
        before = list(self.application.reminders.values_list('scheduled_email_at', 'schedule_revision'))
        result = self.change('America/New_York', policy='preserve_local')
        self.assertEqual(result.status_code, 400)
        self.assertIn('Keep scheduled times', result.data['schedule_policy'])
        self.assertEqual(list(self.application.reminders.values_list('scheduled_email_at', 'schedule_revision')), before)
        self.assertEqual(self.client.get(ROOT).data['timezone'], 'America/Chicago')
        self.assertEqual(self.change('America/New_York', policy='preserve_absolute').status_code, 200)

    def test_legacy_future_only_on_first_reliable_timezone(self):
        def legacy(day, due_time=None):
            return ApplicationReminder.objects.create(
                application=self.application, title='Legacy reminder', due_date=date(2026, 12, day),
                due_time=due_time, enabled=False,
            )

        overdue = legacy(9, time(5))
        future = legacy(10)
        self.initialize(None)
        future.refresh_from_db()
        self.assertIsNone(future.scheduled_email_at)
        self.change('America/Chicago')
        future.refresh_from_db()
        overdue.refresh_from_db()
        self.assertEqual(future.scheduled_email_at, datetime(2026, 12, 10, 15, tzinfo=UTC))
        self.assertFalse(future.enabled)
        self.assertIsNone(future.due_time)
        self.assertIsNone(overdue.scheduled_email_at)
        self.assertEqual(overdue.due_time, time(5))
        self.change('America/Los_Angeles', revision=2, policy='preserve_local')
        overdue.refresh_from_db()
        self.assertEqual(overdue.schedule_revision, 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_recalculation_rolls_back_written_schedules_if_time_passes(self):
        self.initialize()
        self.reminder(due_date='2026-12-09', due_time='07:30')
        self.reminder()
        end = datetime(2026, 12, 9, 12, 30, tzinfo=UTC)
        with patch('api.timezone_views.timezone.now', side_effect=[NOW, end]):
            result = self.change('America/New_York', policy='preserve_local')
        self.assertEqual(result.status_code, 400)
        self.assertEqual(set(self.application.reminders.values_list('schedule_revision', flat=True)), {1})
        self.assertEqual(self.client.get(ROOT).data['revision'], 1)


@skipUnless(connection.vendor == 'postgresql', 'Requires PostgreSQL row locks.')
class TimezoneConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_user('timezone-races')
        self.application = Application.objects.create(owner=self.user, job_title='Example', company='Example')
        self.owner_id = self.user.pk
        self.reminders = f'/api/applications/{self.application.pk}/reminders/'

    def parallel(self, *requests):
        start = Barrier(len(requests), timeout=10)

        def request(worker):
            method, path, data = worker
            try:
                client = APIClient()
                client.force_authenticate(User.objects.get(pk=self.owner_id))
                start.wait()
                response = getattr(client, method)(path, data, format='json')
                return response.status_code, response.data
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(requests)) as executor:
            return list(executor.map(request, requests))

    def test_simultaneous_initialization_keeps_first_zone(self):
        results = self.parallel(*[
            ('post', ROOT + 'initialize/', {'timezone': identifier})
            for identifier in ['Asia/Tokyo', 'America/Chicago']
        ])
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0][0], 200)
        self.assertEqual(NotificationPreferences.objects.get(user=self.user).timezone_revision, 1)

    def test_manual_selection_racing_initialization_returns_conflict_or_wins(self):
        initial, manual = self.parallel(
            ('post', ROOT + 'initialize/', {'timezone': 'America/Chicago'}),
            ('post', ROOT + 'change/', {'timezone': 'Asia/Tokyo', 'expected_revision': 0}),
        )
        self.assertEqual(initial[0], 200)
        preferences = NotificationPreferences.objects.get(user=self.user)
        if manual[0] == 409:
            self.assertEqual(manual[1]['code'], 'stale_timezone')
            self.assertEqual(preferences.timezone_source, 'browser')
        else:
            self.assertEqual(manual[0], 200)
            self.assertEqual(preferences.timezone, 'Asia/Tokyo')
            self.assertEqual(preferences.timezone_source, 'manual')

    def test_timezone_change_racing_reminder_creation_and_preference_update(self):
        client = APIClient()
        client.force_authenticate(self.user)
        client.post(ROOT + 'initialize/', {'timezone': 'America/Chicago'}, format='json')
        results = self.parallel(
            ('post', ROOT + 'change/', {
                'timezone': 'America/New_York', 'expected_revision': 1, 'schedule_policy': 'preserve_local',
            }),
            ('post', self.reminders, {'title': 'Concurrent reminder', 'due_date': '2045-12-10'}),
            ('patch', '/api/auth/notification-preferences/', {'resume_upload_confirmation_emails': False}),
        )
        self.assertEqual([result[0] for result in results], [200, 201, 200])
        reminder = self.application.reminders.get()
        self.assertEqual(reminder.schedule_timezone, 'America/New_York')
        self.assertEqual(reminder.scheduled_email_at, datetime(2045, 12, 10, 14, tzinfo=UTC))
        self.assertFalse(NotificationPreferences.objects.get(user=self.user).resume_upload_confirmation_emails)

    def test_two_confirmed_changes_cannot_both_use_the_same_revision(self):
        client = APIClient()
        client.force_authenticate(self.user)
        client.post(ROOT + 'initialize/', {'timezone': 'America/Chicago'}, format='json')
        results = self.parallel(*[
            ('post', ROOT + 'change/', {'timezone': identifier, 'expected_revision': 1})
            for identifier in ['Asia/Tokyo', 'America/New_York']
        ])
        self.assertEqual(sorted(code for code, _ in results), [200, 409])
        saved = NotificationPreferences.objects.get(user=self.user)
        rejected = next(data for code, data in results if code == 409)
        self.assertEqual(rejected['current']['timezone'], saved.timezone)
        self.assertEqual(saved.timezone_revision, 2)


class TimezoneScheduleMigrationTests(TransactionTestCase):
    def test_migration_preserves_existing_state_without_inventing_utc_schedules(self):
        executor = MigrationExecutor(connection)
        initial = [('api', '0013_notification_preferences')]
        added = [('api', '0014_timezone_reminder_scheduling')]
        latest = executor.loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        executor.migrate(initial)
        old = executor.loader.project_state(initial).apps
        user = old.get_model('auth', 'User').objects.create(username='legacy-zone', date_joined=NOW)
        preferences = old.get_model('api', 'NotificationPreferences').objects.create(
            user_id=user.pk, application_reminder_emails=False, application_reminder_emails_enabled_at=NOW,
        )
        application = old.get_model('api', 'Application').objects.create(
            owner_id=user.pk, job_title='Engineer', company='Example', archived_at=NOW,
        )
        reminder = old.get_model('api', 'ApplicationReminder').objects.create(
            application_id=application.pk, title='Keep details', note='Legacy note',
            due_date=date(2026, 12, 10), due_time=time(10, 30), enabled=False,
        )
        MigrationExecutor(connection).migrate(added)
        migrated = executor.loader.project_state(added).apps
        current = migrated.get_model('api', 'NotificationPreferences').objects.get(pk=preferences.pk)
        current_reminder = migrated.get_model('api', 'ApplicationReminder').objects.get(pk=reminder.pk)
        self.assertEqual(current.timezone_revision, 0)
        self.assertEqual(current.timezone, '')
        self.assertFalse(current.application_reminder_emails)
        self.assertEqual(current.application_reminder_emails_enabled_at, NOW)
        self.assertEqual(current_reminder.application.archived_at, NOW)
        self.assertEqual(current_reminder.due_date, date(2026, 12, 10))
        self.assertEqual(current_reminder.due_time, time(10, 30))
        self.assertEqual(current_reminder.note, 'Legacy note')
        self.assertFalse(current_reminder.enabled)
        self.assertIsNone(current_reminder.scheduled_email_at)
        self.assertEqual(current_reminder.schedule_revision, 0)
        self.assertEqual(len(mail.outbox), 0)
