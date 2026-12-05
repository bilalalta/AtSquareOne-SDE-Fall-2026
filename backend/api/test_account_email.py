from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from importlib import import_module
import re
from threading import Barrier, Event
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.db import IntegrityError, close_old_connections, connection, connections, transaction
from django.db.migrations.loader import MigrationLoader
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import Throttled
from rest_framework.test import APIClient, APITestCase

from .account_email import (
    EmailStateConflict,
    cancel_verification,
    confirm_verification,
    remove_email,
    request_verification,
)
from .email_service import PermanentEmailDeliveryError, TemporaryEmailDeliveryError, UncertainEmailDeliveryError
from .models import AccountEmail, Application, ApplicationReminder, Document


ROOT = '/api/auth/email/'
PASSWORD = 'Dunes!Glimmer-78Lake'
ADDRESS = 'member@example.test'
FRONTEND = 'https://squareone.example'


def action(client, operation, **payload):
    return client.post(f'{ROOT}{operation}/', payload, format='json')


def token_from(message):
    return re.search(r'/verify-email#token=([A-Za-z0-9_-]{43})', message.body)[1]


def ready_to_send(user):
    AccountEmail.objects.filter(user=user).update(last_requested_at=timezone.now() - timedelta(minutes=2))


@override_settings(
    FRONTEND_BASE_URL=FRONTEND,
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'],
)
class AccountEmailTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('member', password=PASSWORD)
        self.other = User.objects.create_user('other', password=PASSWORD)
        self.client.force_authenticate(self.user)
        self.public = APIClient()

    def register(self, username, **kwargs):
        return self.public.post('/api/auth/register/', {
            'username': username, 'password': PASSWORD, 'password_confirm': PASSWORD, **kwargs,
        }, format='json')

    def add(self, email=ADDRESS):
        response = action(self.client, 'add', email=email)
        self.assertEqual(response.status_code, 200)
        return token_from(mail.outbox[-1])

    def verify(self, token, client=None):
        return action(client or self.public, 'verify', token=token)

    def test_registration_accepts_missing_and_blank_email_and_rejects_invalid(self):
        for i, kwargs in enumerate(({}, {'email': '   '})):
            response = self.register(f'new_member_{i}', **kwargs)
            self.assertEqual(response.status_code, 201)
            self.assertFalse(AccountEmail.objects.filter(user_id=response.data['id']).exists())
        self.assertEqual(self.register('invalid_member', email='invalid').status_code, 400)
        self.assertFalse(mail.outbox)

    def test_registration_email_is_optional_pending_and_uses_configured_origin(self):
        AccountEmail.objects.create(user=self.other, verified_email=ADDRESS)
        response = self.register('new_member', email=' Member@EXAMPLE.TEST ')
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data['email_verification_pending'])
        self.assertEqual(set(response.data), {'id', 'username', 'is_staff', 'email_verification_pending'})
        account = AccountEmail.objects.get(user_id=response.data['id'])
        self.assertIsNone(account.verified_email)
        self.assertEqual(account.pending_email, ADDRESS)
        self.assertEqual(account.user.email, '')
        message = mail.outbox[-1]
        self.assertEqual(message.to, [ADDRESS])
        self.assertIn(f'{FRONTEND}/verify-email#token=', message.body)
        self.assertNotIn(token_from(message), account.verification_digest)

    def test_registration_survives_delivery_failure_and_can_retry(self):
        with patch('api.account_email.send_email_verification', side_effect=PermanentEmailDeliveryError):
            response = self.register('new_member', email=ADDRESS)
        self.assertEqual(response.status_code, 201)
        user = User.objects.get(pk=response.data['id'])
        self.assertTrue(user.check_password(PASSWORD))
        self.assertEqual(user.account_email.pending_email, ADDRESS)
        self.assertIsNone(user.account_email.verification_digest)
        ready_to_send(user)
        self.client.force_authenticate(user)
        self.assertEqual(action(self.client, 'resend').data['delivery'], 'accepted')

    def test_get_never_consumes_verification_and_anonymous_post_is_single_use(self):
        token = self.add()
        self.assertEqual(self.public.get(f'{ROOT}verify/').status_code, 405)
        self.assertIsNone(AccountEmail.objects.get(user=self.user).verified_email)
        result = self.verify(token)
        self.assertEqual(result.data, {'result': 'verified'})
        self.assertFalse(result.cookies)
        self.assertEqual(self.public.get('/api/auth/me/').status_code, 401)
        self.assertEqual(self.verify(token).data, {'result': 'unavailable'})
        self.assertEqual(AccountEmail.for_verified_email(' MEMBER@EXAMPLE.TEST ').user, self.user)

    def test_expiration_at_24_hours(self):
        token = self.add()
        account = AccountEmail.objects.get(user=self.user)
        self.assertEqual(account.verification_expires_at - account.last_requested_at, timedelta(hours=24))
        with patch('api.account_email.timezone.now', return_value=account.verification_expires_at):
            result = self.verify(token)
        self.assertEqual(result.status_code, 410)
        self.assertEqual(result.data, {'result': 'expired'})
        self.assertIsNone(AccountEmail.objects.get(user=self.user).verified_email)

    def test_tampering_and_mismatched_session_do_not_consume_token(self):
        token = self.add()
        self.client.force_authenticate(self.other)
        tampered = ('a' if token[0] != 'a' else 'b') + token[1:]
        self.assertEqual(self.verify(tampered).data, {'result': 'unavailable'})
        self.assertEqual(self.verify(token, self.client).data, {'result': 'unavailable'})
        self.assertFalse(AccountEmail.objects.filter(user=self.other).exists())
        self.assertEqual(self.verify(token).data, {'result': 'verified'})

    def test_resend_cooldown_and_supersession(self):
        first = self.add()
        throttled = action(self.client, 'resend')
        self.assertEqual(throttled.status_code, 429)
        self.assertIn('Retry-After', throttled)
        self.assertEqual(len(mail.outbox), 1)
        ready_to_send(self.user)
        self.assertEqual(action(self.client, 'resend').data['delivery'], 'accepted')
        self.assertEqual(self.verify(first).status_code, 400)
        self.assertEqual(self.verify(token_from(mail.outbox[-1])).status_code, 200)

    def test_failed_resend_revokes_both_tokens_and_later_retry_works(self):
        first = self.add()
        ready_to_send(self.user)
        with patch('api.account_email.send_email_verification', side_effect=TemporaryEmailDeliveryError) as send:
            response = action(self.client, 'resend')
        self.assertEqual(response.data, {
            'verified_email': None, 'pending_email': ADDRESS, 'delivery': 'unavailable',
        })
        failed = send.call_args.args[1].split('#token=')[1]
        for token in (first, failed):
            self.assertEqual(self.verify(token).status_code, 400)
        ready_to_send(self.user)
        self.assertEqual(action(self.client, 'resend').data['delivery'], 'accepted')
        self.assertEqual(self.verify(token_from(mail.outbox[-1])).status_code, 200)

    def test_uncertain_verification_preserves_the_latest_single_use_link(self):
        first = self.add()
        ready_to_send(self.user)
        with patch('api.account_email.send_email_verification', side_effect=UncertainEmailDeliveryError) as send:
            self.assertEqual(action(self.client, 'resend').data['delivery'], 'uncertain')
        send.assert_called_once()
        latest = send.call_args.args[1].split('#token=')[1]
        account = AccountEmail.objects.get(user=self.user)
        self.assertEqual(account.verification_expires_at - account.last_requested_at, timedelta(hours=24))
        self.assertEqual(self.verify(first).status_code, 400)
        self.assertEqual(self.verify(latest).status_code, 200)
        self.assertEqual(self.verify(latest).status_code, 400)

    def test_replace_unverified_address_and_reject_password_or_add_bypass(self):
        original = self.add()
        ready_to_send(self.user)
        self.assertEqual(action(self.client, 'add', email='new@example.test').status_code, 409)
        self.assertEqual(action(self.client, 'change', email='new@example.test', password='wrong').status_code, 400)
        changed = action(self.client, 'change', email='new@example.test', password=PASSWORD)
        self.assertEqual(changed.data['pending_email'], 'new@example.test')
        self.assertIsNone(changed.data['verified_email'])
        self.assertEqual(self.verify(original).status_code, 400)
        self.assertEqual(self.verify(token_from(mail.outbox[-1])).status_code, 200)

    def test_replacement_keeps_current_ownership_until_atomic_success(self):
        self.verify(self.add())
        original = AccountEmail.objects.get(user=self.user)
        ready_to_send(self.user)
        changed = action(self.client, 'change', email='new@example.test', password=PASSWORD)
        self.assertEqual(changed.data['verified_email'], ADDRESS)
        self.assertEqual(changed.data['pending_email'], 'new@example.test')
        self.assertIsNotNone(AccountEmail.for_verified_email(ADDRESS))
        self.assertIsNone(AccountEmail.for_verified_email('new@example.test'))
        self.assertEqual(self.verify(token_from(mail.outbox[-1])).status_code, 200)
        updated = AccountEmail.for_verified_email('new@example.test')
        self.assertIsNone(AccountEmail.for_verified_email(ADDRESS))
        self.assertEqual(updated.ownership_revision, original.ownership_revision + 1)
        self.assertEqual(updated.verified_at, original.verified_at)
        self.assertEqual(updated.pending_email, '')
        canceled = action(self.client, 'cancel')
        self.assertFalse(canceled.data['canceled'])
        self.assertEqual(canceled.data['verified_email'], 'new@example.test')

    def test_cancel_and_failed_replacement_preserve_original_verified_address(self):
        self.verify(self.add())
        ready_to_send(self.user)
        action(self.client, 'change', email='new@example.test', password=PASSWORD)
        token = token_from(mail.outbox[-1])
        response = action(self.client, 'cancel')
        self.assertEqual(response.data, {'verified_email': ADDRESS, 'pending_email': None, 'canceled': True})
        self.assertEqual(self.verify(token).status_code, 400)
        ready_to_send(self.user)
        with patch('api.account_email.send_email_verification', side_effect=PermanentEmailDeliveryError):
            response = action(self.client, 'change', email='other@example.test', password=PASSWORD)
        self.assertEqual(response.data['verified_email'], ADDRESS)
        self.assertEqual(response.data['delivery'], 'unavailable')

    def test_removal_clears_pending_and_verified_and_readding_advances_revision(self):
        app = Application.objects.create(owner=self.user, job_title='Intern', company='Example')
        self.verify(self.add())
        ready_to_send(self.user)
        action(self.client, 'change', email='new@example.test', password=PASSWORD)
        pending = token_from(mail.outbox[-1])
        self.assertEqual(action(self.client, 'remove', password='wrong').status_code, 400)
        self.assertEqual(action(self.client, 'remove', password=PASSWORD).data, {
            'verified_email': None, 'pending_email': None,
        })
        account = AccountEmail.objects.get(user=self.user)
        self.assertIsNone(account.verified_at)
        self.assertEqual(account.ownership_revision, 2)
        self.assertEqual(self.verify(pending).status_code, 400)
        self.assertIsNone(AccountEmail.for_verified_email(ADDRESS))
        ready_to_send(self.user)
        self.verify(self.add())
        account.refresh_from_db()
        self.assertEqual(account.ownership_revision, 3)
        self.assertTrue(Application.objects.filter(owner=self.user, pk=app.pk).exists())
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_pending_email_does_not_reserve_ownership_and_conflict_keeps_current_email(self):
        first = self.add()
        AccountEmail.objects.create(user=self.other, verified_email='previous@example.test')
        self.client.force_authenticate(self.other)
        self.assertEqual(action(self.client, 'change', email=ADDRESS.upper(), password=PASSWORD).status_code, 200)
        second = token_from(mail.outbox[-1])
        self.assertEqual(self.verify(first).status_code, 200)
        self.assertEqual(self.verify(second).data, {'result': 'unavailable'})
        self.assertEqual(AccountEmail.objects.get(user=self.other).verified_email, 'previous@example.test')
        with self.assertRaises(IntegrityError), transaction.atomic():
            AccountEmail.objects.filter(user=self.other).update(verified_email=ADDRESS.upper())

    def test_owner_scoping_and_internal_fields_are_ignored(self):
        for operation in ('add', 'change', 'resend', 'cancel', 'remove'):
            self.assertEqual(action(self.public, operation).status_code, 401)
        self.assertEqual(self.public.get(ROOT).status_code, 401)
        result = action(self.client, 'add', email=ADDRESS, verified_email=ADDRESS,
                        user_id=self.other.pk, ownership_revision=99, verification_digest='invalid')
        self.assertEqual(set(result.data), {'verified_email', 'pending_email', 'delivery'})
        self.assertIsNone(result.data['verified_email'])
        self.assertFalse(AccountEmail.objects.filter(user=self.other).exists())
        self.assertEqual(AccountEmail.objects.get(user=self.user).ownership_revision, 0)

    def test_recipient_limit_applies_across_accounts_including_registration(self):
        for i in range(5):
            response = self.register(f'other_{i}', email=ADDRESS.upper())
            self.assertEqual(response.status_code, 201)
        response = self.register('over_budget', email=ADDRESS)
        self.assertTrue(response.data['email_verification_pending'])
        self.assertEqual(len(mail.outbox), 5)
        self.assertEqual(action(self.client, 'add', email=ADDRESS).status_code, 429)
        self.assertFalse(AccountEmail.objects.filter(user=self.user).exists())

    def test_password_and_invalid_confirmation_limits(self):
        self.add()
        for _ in range(10):
            self.assertEqual(action(self.client, 'remove', password='wrong').status_code, 400)
        self.assertEqual(action(self.client, 'remove', password=PASSWORD).status_code, 429)
        for _ in range(60):
            self.assertEqual(self.verify('malformed').status_code, 400)
        self.assertEqual(self.verify('malformed').status_code, 429)
        self.assertEqual(self.client.get(ROOT).status_code, 200)

    def test_existing_records_are_migrated_as_unverified_without_sending(self):
        legacy = User.objects.create_user('legacy', email='Legacy@EXAMPLE.TEST', password=PASSWORD, is_staff=True)
        duplicate = User.objects.create_user('duplicate', email='legacy@example.test', password=PASSWORD)
        invalid = User.objects.create_user('invalid_legacy', email='invalid', password=PASSWORD)
        app = Application.objects.create(owner=legacy, job_title='Intern', company='Example')
        reminder = ApplicationReminder.objects.create(application=app, title='Follow up', due_date=timezone.localdate())
        document = Document.objects.create(
            owner=legacy, original_filename='sample.pdf', display_name='Sample resume',
            s3_object_key='fixture-only/sample.pdf', file_size=20, content_type='application/pdf',
        )
        migration = import_module('api.migrations.0011_account_email')
        historical_apps = MigrationLoader(connection).project_state(('api', '0011_account_email')).apps
        with connection.schema_editor(atomic=False) as editor:
            migration.copy_legacy_email(historical_apps, editor)
        legacy.refresh_from_db()
        self.assertTrue(legacy.is_staff)
        self.assertTrue(legacy.check_password(PASSWORD))
        self.assertTrue(Application.objects.filter(pk=app.pk, owner=legacy).exists())
        self.assertTrue(ApplicationReminder.objects.filter(pk=reminder.pk, application=app).exists())
        self.assertTrue(Document.objects.filter(pk=document.pk, owner=legacy).exists())
        for user in (legacy, duplicate):
            self.assertEqual(user.account_email.pending_email, 'legacy@example.test')
            self.assertIsNone(user.account_email.verified_email)
            self.assertIsNone(user.account_email.verification_digest)
        invalid.refresh_from_db()
        self.assertEqual(invalid.email, 'invalid')
        self.assertFalse(AccountEmail.objects.filter(user=invalid).exists())
        self.assertFalse(mail.outbox)


@override_settings(
    FRONTEND_BASE_URL=FRONTEND,
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'],
)
class AccountEmailConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_user('member', password=PASSWORD)

    def parallel(self, *operations):
        barrier = Barrier(len(operations), timeout=10)

        def run(operation):
            close_old_connections()
            try:
                barrier.wait()
                return operation()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(operations)) as executor:
            return list(executor.map(run, operations))

    def issue(self, user=None):
        request_verification((user or self.user).pk, 'initial-source', operation='add', email=ADDRESS)
        return token_from(mail.outbox[-1])

    def test_simultaneous_confirmation_consumes_once(self):
        token = self.issue()
        verify = lambda: confirm_verification(token)
        self.assertCountEqual(self.parallel(verify, verify), ['verified', 'unavailable'])
        self.assertEqual(AccountEmail.objects.get(user=self.user).ownership_revision, 1)

    def test_simultaneous_claims_allow_one_account_to_own_address(self):
        other = User.objects.create_user('other', password=PASSWORD)
        first, second = self.issue(), self.issue(other)
        self.assertCountEqual(self.parallel(lambda: confirm_verification(first),
                                            lambda: confirm_verification(second)), ['verified', 'unavailable'])
        self.assertEqual(AccountEmail.objects.filter(verified_email=ADDRESS).count(), 1)

    def test_simultaneous_resends_obey_cooldown(self):
        original = self.issue()
        ready_to_send(self.user)

        def resend():
            try:
                return request_verification(self.user.pk, 'parallel', operation='resend')
            except Throttled:
                return 'throttled'

        self.assertCountEqual(self.parallel(resend, resend), ['accepted', 'throttled'])
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(confirm_verification(original), 'unavailable')

    def test_older_verification_rejection_does_not_revoke_newer_link(self):
        in_delivery, finish_delivery = Event(), Event()
        tokens = []

        def send(recipient, url):
            tokens.append(url.split('#token=')[1])
            if len(tokens) == 1:
                in_delivery.set()
                if not finish_delivery.wait(5):
                    raise AssertionError('Resend did not commit during delivery')
                raise PermanentEmailDeliveryError('Test rejection')

        def issue_initial():
            try:
                return request_verification(self.user.pk, 'first', operation='add', email=ADDRESS)
            finally:
                connections.close_all()

        with patch('api.account_email.send_email_verification', side_effect=send):
            with ThreadPoolExecutor(max_workers=1) as pool:
                first = pool.submit(issue_initial)
                try:
                    self.assertTrue(in_delivery.wait(5))
                    ready_to_send(self.user)
                    self.assertEqual(request_verification(self.user.pk, 'second', operation='resend'), 'accepted')
                finally:
                    finish_delivery.set()
                self.assertEqual(first.result(10), 'unavailable')

        self.assertEqual(confirm_verification(tokens[0]), 'unavailable')
        self.assertEqual(confirm_verification(tokens[1]), 'verified')

    def test_concurrent_issuance_cannot_exceed_recipient_budget(self):
        users = [self.user] + [
            User.objects.create_user(f'member_{index}', password=PASSWORD) for index in range(5)
        ]
        for user in users[:4]:
            self.issue(user)

        def issue(user):
            try:
                return request_verification(user.pk, str(user.pk), operation='add', email=ADDRESS)
            except Throttled:
                return 'throttled'

        self.assertCountEqual(self.parallel(lambda: issue(users[4]), lambda: issue(users[5])),
                              ['accepted', 'throttled'])
        self.assertEqual(len(mail.outbox), 5)
        self.assertEqual(AccountEmail.objects.filter(pending_email=ADDRESS).count(), 5)

    def test_confirmation_racing_resend_preserves_the_winning_transition(self):
        original = self.issue()
        ready_to_send(self.user)

        def resend():
            try:
                return request_verification(self.user.pk, 'parallel', operation='resend')
            except EmailStateConflict:
                return False

        confirmed, sent = self.parallel(lambda: confirm_verification(original), resend)
        if sent:
            self.assertEqual(confirmed, 'unavailable')
            self.assertEqual(confirm_verification(token_from(mail.outbox[-1])), 'verified')
        else:
            self.assertEqual(confirmed, 'verified')
            self.assertEqual(len(mail.outbox), 1)

    def test_confirmation_racing_cancel_has_one_winner(self):
        token = self.issue()
        confirmed, canceled = self.parallel(
            lambda: confirm_verification(token), lambda: cancel_verification(self.user.pk),
        )
        self.assertEqual(confirmed, 'unavailable' if canceled else 'verified')
        account = AccountEmail.objects.get(user=self.user)
        self.assertEqual(account.verified_email, None if canceled else ADDRESS)
        self.assertEqual(account.pending_email, '')
        self.assertIsNone(account.verification_digest)

    def test_confirmation_racing_remove_never_leaves_ownership(self):
        token = self.issue()
        confirmed, _ = self.parallel(
            lambda: confirm_verification(token), lambda: remove_email(self.user.pk, PASSWORD),
        )
        account = AccountEmail.objects.get(user=self.user)
        self.assertEqual(account.ownership_revision, 2 if confirmed == 'verified' else 0)
        self.assertIsNone(account.verified_email)
        self.assertIsNone(account.verification_digest)
