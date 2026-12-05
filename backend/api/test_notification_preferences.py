from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.db import connection, connections
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from .models import AccountEmail, Application, ApplicationReminder, NotificationPreferences
from .test_account_email import ADDRESS, FRONTEND, PASSWORD, action, ready_to_send, token_from


URL = '/api/auth/notification-preferences/'
RESUME = 'resume_upload_confirmation_emails'
REMINDER = 'application_reminder_emails'
ENABLED_AT = 'application_reminder_emails_enabled_at'
DEFAULTS = {RESUME: True, REMINDER: True}
DISABLED = {RESUME: False, REMINDER: False}
REPLACEMENT = 'replacement@example.test'


@override_settings(
    FRONTEND_BASE_URL=FRONTEND,
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'],
)
class NotificationPreferencesTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('preferences-owner', password=PASSWORD)
        self.client.force_authenticate(self.user)

    def update(self, data):
        return self.client.patch(URL, data, format='json')

    def assert_state(self, expected):
        response = self.client.get(URL)
        self.assertEqual((response.status_code, response.data), (200, expected))

    def test_defaults_and_independent_updates_without_email(self):
        self.assert_state(DEFAULTS)
        self.assertEqual(self.update({RESUME: False}).data, {RESUME: False, REMINDER: True})
        self.assertEqual(self.update({REMINDER: False}).data, DISABLED)
        self.assertEqual(self.update({REMINDER: False}).data, DISABLED)
        self.assert_state(DISABLED)
        self.assertFalse(AccountEmail.objects.filter(user=self.user).exists())

    def test_registration_initializes_enabled_preferences(self):
        response = APIClient().post('/api/auth/register/', {
            'username': 'new-preference-owner', 'password': PASSWORD, 'password_confirm': PASSWORD,
        }, format='json')
        self.assertEqual(response.status_code, 201)
        user = User.objects.get(pk=response.data['id'])
        settings = user.notification_preferences
        self.assertTrue(settings.resume_upload_confirmation_emails)
        self.assertTrue(settings.application_reminder_emails)
        self.assertEqual(settings.application_reminder_emails_enabled_at, user.date_joined)

    def test_anonymous_get_and_patch_are_rejected(self):
        client = APIClient()
        self.assertEqual(client.get(URL).status_code, 401)
        self.assertEqual(client.patch(URL, DISABLED, format='json').status_code, 401)

    def test_jwt_sessions_are_isolated_including_staff(self):
        staff = User.objects.create_user('preference-staff', password=PASSWORD, is_staff=True)
        self.update(DISABLED)

        def sign_in(user):
            client = APIClient()
            response = client.post('/api/auth/login/', {
                'username': user.username, 'password': PASSWORD,
            }, format='json')
            self.assertEqual(response.status_code, 200)
            client.credentials(HTTP_AUTHORIZATION='Bearer ' + response.data['access'])
            return client

        staff_session = sign_in(staff)
        self.assertEqual(staff_session.get(URL, {'user_id': self.user.pk}).data, DEFAULTS)
        self.assertEqual(staff_session.patch(URL, {'user_id': self.user.pk, RESUME: True}, format='json').status_code, 400)
        self.assertEqual(staff_session.patch(URL, {REMINDER: False}, format='json').data,
                         {RESUME: True, REMINDER: False})
        for _ in range(2):
            self.assertEqual(sign_in(self.user).get(URL).data, DISABLED)

    def test_rejects_malformed_values_unknown_fields_and_internal_timestamp(self):
        for payload in ({RESUME: 'false'}, {RESUME: 0}, {REMINDER: None}, {REMINDER: []},
                        {ENABLED_AT: '2026-01-01T00:00:00Z', RESUME: False}, {'unknown': False}, [False]):
            with self.subTest(payload=payload):
                self.assertEqual(self.update(payload).status_code, 400)
        self.assert_state(DEFAULTS)

    def test_timestamp_tracks_only_reenable_transition(self):
        self.assert_state(DEFAULTS)
        original = self.user.notification_preferences.application_reminder_emails_enabled_at
        self.assertEqual(original, self.user.date_joined)
        self.update({RESUME: False, REMINDER: True})
        self.update({REMINDER: False})
        preferences = self.user.notification_preferences
        preferences.refresh_from_db()
        self.assertEqual(preferences.application_reminder_emails_enabled_at, original)
        self.update({REMINDER: True})
        preferences.refresh_from_db()
        enabled_at = preferences.application_reminder_emails_enabled_at
        self.assertTrue(timezone.is_aware(enabled_at))
        self.assertGreater(enabled_at, original)
        self.update({REMINDER: True})
        self.update({RESUME: True})
        preferences.refresh_from_db()
        self.assertEqual(preferences.application_reminder_emails_enabled_at, enabled_at)

    def test_pending_replacement_removal_and_reverification_keep_choices_and_security_email(self):
        self.update(DISABLED)
        self.update({REMINDER: True})
        preferences = NotificationPreferences.objects.get(user=self.user)
        enabled_at = preferences.application_reminder_emails_enabled_at
        self.update({REMINDER: False})

        def request_email(operation, **data):
            self.assertEqual(action(self.client, operation, **data).data['delivery'], 'accepted')
            self.assert_state(DISABLED)
            return token_from(mail.outbox[-1])

        def verify(token):
            self.assertEqual(action(self.client, 'verify', token=token).status_code, 200)
            self.assert_state(DISABLED)

        token = request_email('add', email=ADDRESS)
        ready_to_send(self.user)
        self.assertNotEqual(token, request_email('resend'))
        verify(token_from(mail.outbox[-1]))
        response = APIClient().post('/api/auth/password-reset/request/', {'email': ADDRESS}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertIn('/reset-password#', mail.outbox[-1].body)
        ready_to_send(self.user)
        verify(request_email('change', email=REPLACEMENT, password=PASSWORD))
        self.assertEqual(action(self.client, 'remove', password=PASSWORD).status_code, 200)
        self.assert_state(DISABLED)
        ready_to_send(self.user)
        verify(request_email('add', email=ADDRESS))
        preferences.refresh_from_db()
        self.assertEqual(preferences.application_reminder_emails_enabled_at, enabled_at)

    def test_reminder_records_and_application_settings_are_independent(self):
        app = Application.objects.create(owner=self.user, job_title='Intern', company='Example')
        reminder = ApplicationReminder.objects.create(application=app, title='Follow up', due_date=timezone.localdate())
        path = f'/api/applications/{app.pk}/reminders/'
        before = self.client.get(path)
        self.assertEqual(before.status_code, 200)
        app_before = Application.objects.filter(pk=app.pk).values().get()
        self.update({REMINDER: False})
        self.update({REMINDER: True})
        self.assertEqual(self.client.get(path).data, before.data)
        self.assertEqual(Application.objects.filter(pk=app.pk).values().get(), app_before)
        self.assertTrue(ApplicationReminder.objects.filter(pk=reminder.pk, enabled=True).exists())
        self.assertFalse(mail.outbox)


class NotificationPreferencesMigrationTests(TransactionTestCase):
    def test_migration_initializes_existing_accounts_without_changing_email_ownership(self):
        initial = [('api', '0012_password_recovery')]
        updated = [('api', '0013_notification_preferences')]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        executor.migrate(initial)
        old = executor.loader.project_state(initial).apps
        users = old.get_model('auth', 'User').objects
        emails = old.get_model('api', 'AccountEmail').objects
        user = users.create(username='preference-migration', password='fixture-password-hash')
        ownership = emails.create(
            user_id=user.pk, verified_email=ADDRESS, pending_email=REPLACEMENT,
            verified_at=timezone.now(), ownership_revision=2,
        )
        email_before = emails.filter(pk=ownership.pk).values().get()

        executor = MigrationExecutor(connection)
        executor.migrate(updated)
        migrated = executor.loader.project_state(updated).apps
        preferences = migrated.get_model('api', 'NotificationPreferences').objects.get(user_id=user.pk)
        self.assertTrue(preferences.resume_upload_confirmation_emails)
        self.assertTrue(preferences.application_reminder_emails)
        self.assertEqual(preferences.application_reminder_emails_enabled_at, user.date_joined)
        self.assertEqual(emails.filter(pk=ownership.pk).values().get(), email_before)
        self.assertEqual(users.get(pk=user.pk).password, user.password)
        self.assertFalse(mail.outbox)


@skipUnless(connection.vendor == 'postgresql', 'Requires PostgreSQL row locks.')
class NotificationPreferencesConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_user('preferences-parallel')

    def parallel_updates(self, *payloads):
        barrier = Barrier(len(payloads), timeout=10)

        def update(data):
            try:
                user = User.objects.get(pk=self.user.pk)
                client = APIClient()
                client.force_authenticate(user)
                barrier.wait()
                return client.patch(URL, data, format='json').status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(payloads)) as executor:
            return list(executor.map(update, payloads))

    def test_concurrent_first_updates_preserve_both_fields(self):
        self.assertEqual(self.parallel_updates({RESUME: False}, {REMINDER: False}), [200, 200])
        preferences = self.user.notification_preferences
        self.assertFalse(preferences.resume_upload_confirmation_emails)
        self.assertFalse(preferences.application_reminder_emails)
        self.assertEqual(NotificationPreferences.objects.filter(user=self.user).count(), 1)

    def test_concurrent_reenable_updates_timestamp_once(self):
        preferences = NotificationPreferences.for_user(self.user)
        preferences.application_reminder_emails = False
        preferences.save(update_fields=[REMINDER])
        transition = timezone.now()
        with patch('api.notification_preferences.timezone') as clock:
            clock.now.return_value = transition
            self.assertEqual(self.parallel_updates({REMINDER: True}, {REMINDER: True}), [200, 200])
            clock.now.assert_called_once_with()
        preferences.refresh_from_db()
        self.assertTrue(preferences.application_reminder_emails)
        self.assertEqual(preferences.application_reminder_emails_enabled_at, transition)
