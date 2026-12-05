from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event
from urllib.parse import parse_qsl, urlsplit
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.db import IntegrityError, connection, connections, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from .account_email import cancel_verification, confirm_verification, remove_email, request_verification
from .email_service import PermanentEmailDeliveryError, TemporaryEmailDeliveryError, UncertainEmailDeliveryError
from .models import AccountEmail, EmailActionLimit
from .password_recovery import confirm_reset, request_reset
from .test_account_email import ADDRESS, FRONTEND, PASSWORD, token_from


RECOVERY = '/api/auth/password-reset/'
NEW_PASSWORD = 'Rainfall-38-Lantern!'
REPLACEMENT = 'replacement@example.test'
GENERIC = {'result': 'received'}
UNAVAILABLE = {'result': 'unavailable'}
CREDENTIALS = {'password': NEW_PASSWORD, 'password_confirm': NEW_PASSWORD}
TEST_SETTINGS = {
    'FRONTEND_BASE_URL': FRONTEND,
    'PASSWORD_HASHERS': ['django.contrib.auth.hashers.MD5PasswordHasher'],
}


def recovery(client, endpoint, **payload):
    return client.post(f'{RECOVERY}{endpoint}/', payload, format='json')


def auth(client, endpoint, **payload):
    return client.post(f'/api/auth/{endpoint}/', payload, format='json')


def credential_from(url):
    return dict(parse_qsl(urlsplit(url).fragment))


def reset_url():
    return next(line.strip() for line in mail.outbox[-1].body.splitlines() if '/reset-password#' in line)


def make_user(username='member', **fields):
    return User.objects.create_user(username, password=PASSWORD, **fields)


@override_settings(**TEST_SETTINGS)
class PasswordRecoveryTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user()
        self.account = AccountEmail.objects.create(user=self.user, verified_email=ADDRESS)

    def issue(self, email=ADDRESS):
        response = recovery(self.client, 'request', email=email)
        self.assertEqual((response.status_code, response.data), (200, GENERIC))
        return credential_from(reset_url())

    def confirm(self, credential, client=None, **fields):
        return recovery(client or self.client, 'confirm', **(credential | CREDENTIALS | fields))

    def validate(self, credential, client=None):
        return recovery(client or self.client, 'validate', **credential)

    def login(self, user, password=PASSWORD):
        client = APIClient()
        response = auth(client, 'login', username=user.username, password=password)
        self.assertEqual(response.status_code, 200)
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + response.data['access'])
        return client

    def verification(self, operation, email):
        request_verification(self.user.pk, 'verification-source', operation=operation,
                             email=email, password=PASSWORD)
        return token_from(mail.outbox[-1])

    def test_only_current_verified_ownership_is_eligible_and_case_insensitive(self):
        make_user('no-email')
        make_user('legacy', email='legacy@example.test')
        AccountEmail.objects.create(user=make_user('pending'), pending_email='pending@example.test')
        AccountEmail.objects.create(user=make_user('inactive', is_active=False),
                                    verified_email='inactive@example.test')
        unusable = make_user('unusable')
        unusable.set_unusable_password()
        unusable.save(update_fields=['password'])
        AccountEmail.objects.create(user=unusable, verified_email='unusable@example.test')
        self.account.pending_email = REPLACEMENT
        self.account.save(update_fields=['pending_email'])
        for address in ('unknown@example.test', 'legacy@example.test', 'pending@example.test',
                        'inactive@example.test', 'unusable@example.test', REPLACEMENT):
            with self.subTest(address=address):
                response = recovery(self.client, 'request', email=address)
                self.assertEqual((response.status_code, response.data), (200, GENERIC))
        self.assertEqual(len(mail.outbox), 0)
        self.issue(' MEMBER@EXAMPLE.TEST ')
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [ADDRESS])
        self.assertEqual(urlsplit(reset_url()).netloc, 'squareone.example')
        self.assertEqual(urlsplit(reset_url()).path, '/reset-password')
        self.assertEqual(urlsplit(reset_url()).query, '')
        self.assertTrue(mail.outbox[0].alternatives)

    def test_invalid_syntax_and_csrf(self):
        self.assertIn('email', recovery(self.client, 'request', email='invalid').data)
        csrf_client = APIClient(enforce_csrf_checks=True)
        for endpoint in ('request', 'validate', 'confirm'):
            self.assertEqual(recovery(csrf_client, endpoint, email=ADDRESS).status_code, 403)
        response = csrf_client.get('/api/auth/csrf/')
        csrf_client.credentials(HTTP_X_CSRFTOKEN=response.cookies[settings.CSRF_COOKIE_NAME].value)
        self.assertEqual(recovery(csrf_client, 'request', email=ADDRESS).data, GENERIC)

    def test_check_is_read_only_and_success_is_single_use_with_no_new_session(self):
        credential = self.issue()
        self.assertEqual(self.client.get(f'{RECOVERY}validate/').status_code, 405)
        self.assertEqual(self.validate(credential).data, {'result': 'valid'})
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))
        response = self.confirm(credential)
        self.assertEqual(response.data, {'result': 'reset'})
        self.assertEqual(response.cookies[settings.AUTH_REFRESH_COOKIE_NAME]['max-age'], 0)
        self.assertEqual(self.client.get('/api/auth/me/').status_code, 401)
        self.assertEqual(self.validate(credential).data, UNAVAILABLE)
        self.assertEqual(self.confirm(credential).data, UNAVAILABLE)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))
        self.assertFalse(self.user.check_password(PASSWORD))

    def test_expired_only_if_authentic_at_the_exact_hour_boundary(self):
        credential = self.issue()
        self.account.refresh_from_db()
        expiry = self.account.reset_requested_at + timedelta(hours=1)
        with patch('api.password_recovery.timezone.now', return_value=expiry - timedelta(microseconds=1)):
            self.assertEqual(self.validate(credential).data, {'result': 'valid'})
        with patch('api.password_recovery.timezone.now', return_value=expiry):
            for response in (self.validate(credential), self.confirm(credential)):
                self.assertEqual((response.status_code, response.data), (410, {'result': 'expired'}))
            forged = credential | {'token': 'a-' + '0' * 32}
            self.assertEqual(self.confirm(forged).data, UNAVAILABLE)
            self.assertEqual(self.validate(forged).data, UNAVAILABLE)

    def test_tampering_and_cross_account_substitution_are_unavailable(self):
        other = make_user('different')
        AccountEmail.objects.create(user=other, verified_email=REPLACEMENT)
        credential = self.issue()
        foreign = self.issue(REPLACEMENT)
        for altered in (credential | {'token': foreign['token']},
                        credential | {'request': foreign['request']},
                        credential | {'token': 'malformed'}):
            self.assertEqual(self.confirm(altered).data, UNAVAILABLE)
        self.assertEqual(self.validate(credential).data, {'result': 'valid'})
        self.assertEqual(self.validate(foreign).data, {'result': 'valid'})

    def test_cooldown_is_generic_and_rapidly_accepted_issuance_is_unique(self):
        now = timezone.now()
        with patch('api.password_recovery.timezone.now', return_value=now):
            first = self.issue()
            self.assertEqual(recovery(self.client, 'request', email=ADDRESS).data, GENERIC)
            self.assertEqual(len(mail.outbox), 1)
            with patch('api.password_recovery.ISSUANCE_COOLDOWN', timedelta(0)):
                second = self.issue()
        self.assertNotEqual(first, second)
        self.assertNotEqual(first['token'], second['token'])
        self.assertEqual(self.confirm(first).data, UNAVAILABLE)
        self.assertEqual(self.validate(second).data, {'result': 'valid'})

    def test_recipient_and_source_limits_leave_existing_token_usable(self):
        with patch('api.password_recovery.ISSUANCE_COOLDOWN', timedelta(0)):
            for _ in range(5):
                latest = self.issue()
            self.assertEqual(recovery(self.client, 'request', email=ADDRESS.upper()).data, GENERIC)
            for _ in range(5):
                self.assertEqual(recovery(self.client, 'request', email='unknown@example.test').data, GENERIC)
            # Recipient buckets are charged for both eligible and unknown addresses.
            self.assertEqual(EmailActionLimit.objects.filter(attempts=5).count(), 3)
            for _ in range(19):
                self.assertEqual(recovery(self.client, 'request', email='unknown@example.test').data, GENERIC)
            for address in (ADDRESS, 'unknown@example.test'):
                response = recovery(self.client, 'request', email=address)
                self.assertEqual(response.status_code, 429)
                self.assertGreater(int(response['Retry-After']), 0)
        self.assertEqual(len(mail.outbox), 5)
        self.assertEqual(self.validate(latest).data, {'result': 'valid'})

    def test_account_limit_spans_email_ownership_changes(self):
        with patch('api.password_recovery.ISSUANCE_COOLDOWN', timedelta(0)):
            for _ in range(5):
                self.issue()
            self.assertEqual(confirm_verification(self.verification('change', REPLACEMENT)), 'verified')
            sent = len(mail.outbox)
            self.assertEqual(recovery(self.client, 'request', email=REPLACEMENT).data, GENERIC)
        self.assertEqual(len(mail.outbox), sent)

    def test_invalid_link_and_confirmation_attempts_are_source_limited_independently(self):
        for endpoint, maximum in (('validate', 60), ('confirm', 30)):
            for _ in range(maximum):
                self.assertEqual(recovery(self.client, endpoint, token='bad').data, UNAVAILABLE)
            response = recovery(self.client, endpoint, token='bad')
            self.assertEqual(response.status_code, 429)
            self.assertIn('Retry-After', response)
        # The application does not accept a spoofable forwarding header as the source.
        self.client.credentials(HTTP_X_FORWARDED_FOR='192.0.2.10')
        self.assertEqual(recovery(self.client, 'confirm', token='bad').status_code, 429)
        different = APIClient(REMOTE_ADDR='192.0.2.11')
        self.assertEqual(recovery(different, 'confirm', token='bad').data, UNAVAILABLE)

    def test_delivery_failure_is_generic_and_revokes_failed_and_superseded_links(self):
        first = self.issue()
        with patch('api.password_recovery.ISSUANCE_COOLDOWN', timedelta(0)):
            with patch('api.password_recovery.send_password_reset', side_effect=TemporaryEmailDeliveryError) as send:
                response = recovery(self.client, 'request', email=ADDRESS)
                failed = credential_from(send.call_args.args[1])
            self.assertEqual((response.status_code, response.data), (200, GENERIC))
            self.assertEqual(self.validate(first).data, UNAVAILABLE)
            self.assertEqual(self.validate(failed).data, UNAVAILABLE)
            self.user.refresh_from_db()
            self.assertTrue(self.user.check_password(PASSWORD))
            self.assertEqual(self.validate(self.issue()).data, {'result': 'valid'})

    def test_uncertain_reset_can_be_consumed_once(self):
        with patch('api.password_recovery.send_password_reset', side_effect=UncertainEmailDeliveryError) as send:
            response = recovery(self.client, 'request', email=ADDRESS)
        self.assertEqual((response.status_code, response.data), (200, GENERIC))
        send.assert_called_once()
        credential = credential_from(send.call_args.args[1])
        self.assertEqual(self.validate(credential).data, {'result': 'valid'})
        self.assertEqual(self.confirm(credential).data, {'result': 'reset'})
        self.assertEqual(self.confirm(credential).data, UNAVAILABLE)

    @override_settings(EMAIL_BACKEND='api.email_backends.SESV2EmailBackend',
                       AWS_SES_DEMO_RECIPIENT_ONLY='true', EMAIL_FROM_ADDRESS='demo@example.test')
    def test_demo_recovery_skips_ownership_work_for_non_deliverable_addresses(self):
        with patch.object(AccountEmail, 'for_verified_email', return_value=None) as lookup:
            for email in (ADDRESS, 'missing@example.test'):
                response = recovery(self.client, 'request', email=email)
                self.assertEqual((response.status_code, response.data), (200, GENERIC))
            lookup.assert_not_called()
            self.assertEqual(recovery(self.client, 'request', email='DEMO@example.test').data, GENERIC)
            lookup.assert_called_once_with('demo@example.test')

    def test_reset_clears_pending_replacement_and_preserves_verified_ownership(self):
        verification = self.verification('change', REPLACEMENT)
        issued = self.issue()
        self.assertEqual(self.confirm(issued).data, {'result': 'reset'})
        self.account.refresh_from_db()
        self.assertEqual(self.account.verified_email, ADDRESS)
        self.assertEqual(self.account.pending_email, '')
        self.assertIsNone(self.account.verification_digest)
        self.assertIsNone(self.account.verification_expires_at)
        self.assertEqual(confirm_verification(verification), 'unavailable')

    def test_pending_replacement_and_cancel_preserve_link_but_successful_replacement_revokes(self):
        issued = self.issue()
        token = self.verification('change', REPLACEMENT)
        self.assertEqual(self.validate(issued).data, {'result': 'valid'})
        self.assertTrue(cancel_verification(self.user.pk))
        self.assertEqual(confirm_verification(token), 'unavailable')
        self.assertEqual(self.validate(issued).data, {'result': 'valid'})
        self.account.refresh_from_db()
        AccountEmail.objects.filter(pk=self.account.pk).update(last_requested_at=None)
        self.assertEqual(confirm_verification(self.verification('change', REPLACEMENT)), 'verified')
        self.assertEqual(self.confirm(issued).data, UNAVAILABLE)
        self.assertIsNone(AccountEmail.for_verified_email(ADDRESS))

    def test_removal_and_readding_same_address_do_not_resurrect_old_link(self):
        issued = self.issue()
        remove_email(self.user.pk, PASSWORD)
        self.assertEqual(self.validate(issued).data, UNAVAILABLE)
        self.assertEqual(recovery(self.client, 'request', email=ADDRESS).data, GENERIC)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(confirm_verification(self.verification('add', ADDRESS)), 'verified')
        self.assertEqual(self.confirm(issued).data, UNAVAILABLE)

    def test_password_change_from_another_path_invalidates_link(self):
        issued = self.issue()
        self.user.set_password(NEW_PASSWORD)
        self.user.save(update_fields=['password'])
        self.assertEqual(self.confirm(issued).data, UNAVAILABLE)

    def test_failed_consumption_rolls_back_password_and_session_revocation(self):
        session = self.login(self.user)
        issued = self.issue()
        with patch.object(AccountEmail, 'save', side_effect=IntegrityError('Simulated transaction failure')):
            with self.assertRaises(IntegrityError):
                self.confirm(issued)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))
        self.assertEqual(session.get('/api/auth/me/').status_code, 200)
        self.assertEqual(auth(session, 'refresh').status_code, 200)
        self.assertEqual(self.validate(issued).data, {'result': 'valid'})

    def test_mismatch_and_django_validators_leave_link_and_password_unchanged(self):
        issued = self.issue()
        self.assertIn('password_confirm', self.confirm(issued, password_confirm='mismatch').data)
        for bad_password in ('short', 'password', '123456789', 'member@example.test'):
            with self.subTest(validator_input=bad_password):
                response = self.confirm(issued, password=bad_password, password_confirm=bad_password)
                self.assertIn('password', response.data)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))
        self.assertEqual(self.validate(issued).data, {'result': 'valid'})
        self.assertEqual(self.confirm(issued).data, {'result': 'reset'})

    def test_another_signed_in_account_cannot_validate_or_consume_link(self):
        other = make_user('different')
        bearer_and_cookie = self.login(other)
        cookie_only = APIClient()
        cookie_only.cookies = bearer_and_cookie.cookies.copy()
        bearer_only = self.login(other)
        bearer_only.cookies.clear()
        issued = self.issue()
        for client in (bearer_only, cookie_only, bearer_and_cookie):
            self.assertEqual(self.validate(issued, client).data, UNAVAILABLE)
            self.assertEqual(self.confirm(issued, client).data, UNAVAILABLE)
        self.assertEqual(bearer_and_cookie.get('/api/auth/me/').status_code, 200)
        self.assertEqual(self.validate(issued).data, {'result': 'valid'})

    def test_reset_revokes_signed_access_and_refresh_across_sessions_and_rotation(self):
        first, second = self.login(self.user), self.login(self.user)
        other = self.login(make_user('different'))
        pre_rotation = first.cookies[settings.AUTH_REFRESH_COOKIE_NAME].value
        old_jti = RefreshToken(pre_rotation)['jti']
        rotated = auth(first, 'refresh')
        self.assertEqual(rotated.status_code, 200)
        first.credentials(HTTP_AUTHORIZATION='Bearer ' + rotated.data['access'])
        self.assertTrue(BlacklistedToken.objects.filter(token__jti=old_jti).exists())
        self.assertTrue(OutstandingToken.objects.filter(user=self.user).exists())
        issued = self.issue()
        self.assertEqual(self.confirm(issued, second).data, {'result': 'reset'})
        self.assertEqual(second.cookies[settings.AUTH_REFRESH_COOKIE_NAME].value, '')
        for browser in (first, second):
            self.assertEqual(browser.get('/api/auth/me/').status_code, 401)
            self.assertEqual(auth(browser, 'refresh').status_code, 401)
        first.cookies[settings.AUTH_REFRESH_COOKIE_NAME] = pre_rotation
        self.assertEqual(auth(first, 'refresh').status_code, 401)
        self.assertEqual(other.get('/api/auth/me/').status_code, 200)
        self.assertEqual(auth(other, 'refresh').status_code, 200)
        self.assertEqual(auth(other, 'logout').status_code, 204)
        self.assertEqual(auth(other, 'refresh').status_code, 401)
        self.assertEqual(auth(self.client, 'login', username=self.user.username, password=PASSWORD).status_code, 401)
        new_session = self.login(self.user, NEW_PASSWORD)
        self.assertEqual(new_session.get('/api/auth/me/').status_code, 200)
        self.assertEqual(auth(new_session, 'refresh').status_code, 200)

    def test_signed_legacy_tokens_without_password_claim_cannot_authorize_or_rotate(self):
        legacy = RefreshToken.for_user(self.user)
        del legacy[api_settings.REVOKE_TOKEN_CLAIM]
        for _ in range(2):
            self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + str(legacy.access_token))
            self.client.cookies[settings.AUTH_REFRESH_COOKIE_NAME] = str(legacy)
            self.assertEqual(self.client.get('/api/auth/me/').status_code, 401)
            self.assertEqual(auth(self.client, 'refresh').status_code, 401)
            if not mail.outbox:
                self.assertEqual(self.confirm(self.issue()).data, {'result': 'reset'})


@override_settings(**TEST_SETTINGS)
class RecoveryConcurrencyTests(TransactionTestCase):
    def setUp(self):
        if connection.vendor != 'postgresql':
            self.skipTest('PostgreSQL row locking required')
        cache.clear()
        self.user = make_user()
        AccountEmail.objects.create(user=self.user, verified_email=ADDRESS)

    def issue(self):
        request_reset(ADDRESS, 'issue-source')
        value = credential_from(reset_url())
        return {'selector': value['request'], 'token': value['token']}

    def reset(self, credential):
        return confirm_reset(**credential, password_data=CREDENTIALS, signed_in_user_id=None)

    def parallel(self, *operations):
        ready = Barrier(len(operations))
        def run(operation):
            ready.wait(5)
            try:
                return operation()
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=len(operations)) as pool:
            futures = [pool.submit(run, operation) for operation in operations]
            return [future.result(10) for future in futures]

    def during_user_write(self, write, contender):
        # Signal at execution of the contender's user-lock SQL while the main
        # connection is still holding that row. No sleep or timing guess.
        reached_lock = Event()
        def run_contender():
            def observe(execute, sql, params, many, context):
                if '"auth_user"' in sql and 'FOR UPDATE' in sql:
                    reached_lock.set()
                return execute(sql, params, many, context)
            try:
                with connection.execute_wrapper(observe):
                    return contender()
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                User.objects.select_for_update().get(pk=self.user.pk)
                write()
                result = pool.submit(run_contender)
                self.assertTrue(reached_lock.wait(5), 'Contender reached its user-row lock')
            return result.result(10)

    def test_concurrent_issuance_cannot_bypass_cooldown(self):
        self.parallel(*(lambda: request_reset(ADDRESS, 'same-source') for _ in range(4)))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(EmailActionLimit.objects.filter(attempts=4).count(), 2)

    def test_concurrent_issuance_cannot_bypass_recipient_quota(self):
        with patch('api.password_recovery.ISSUANCE_COOLDOWN', timedelta(0)):
            self.parallel(*(lambda: request_reset(ADDRESS, 'same-source') for _ in range(7)))
        self.assertEqual(len(mail.outbox), 5)

    def test_two_concurrent_confirmations_consume_only_once(self):
        issued = self.issue()
        self.assertCountEqual(self.parallel(lambda: self.reset(issued), lambda: self.reset(issued)),
                              ['reset', 'unavailable'])

    def test_confirmation_waiting_for_email_removal_checks_fresh_ownership(self):
        issued = self.issue()
        result = self.during_user_write(lambda: remove_email(self.user.pk, PASSWORD),
                                        lambda: self.reset(issued))
        self.assertEqual(result, 'unavailable')

    def test_confirmation_waiting_for_email_replacement_checks_fresh_ownership(self):
        issued = self.issue()
        request_verification(self.user.pk, 'verification-source', operation='change',
                             email=REPLACEMENT, password=PASSWORD)
        token = token_from(mail.outbox[-1])
        result = self.during_user_write(lambda: self.assertEqual(confirm_verification(token), 'verified'),
                                        lambda: self.reset(issued))
        self.assertEqual(result, 'unavailable')

    def test_verification_waiting_for_recovery_cannot_replace_the_verified_address(self):
        request_verification(self.user.pk, 'verification-source', operation='change',
                             email=REPLACEMENT, password=PASSWORD)
        token = token_from(mail.outbox[-1])
        issued = self.issue()
        result = self.during_user_write(lambda: self.assertEqual(self.reset(issued), 'reset'),
                                        lambda: confirm_verification(token))
        self.assertEqual(result, 'unavailable')
        self.assertEqual(AccountEmail.objects.get(user=self.user).verified_email, ADDRESS)

    def test_refresh_waiting_on_reset_rejects_the_old_password_claim(self):
        session = APIClient()
        self.assertEqual(auth(session, 'login', username=self.user.username, password=PASSWORD).status_code, 200)
        issued = self.issue()
        response = self.during_user_write(lambda: self.assertEqual(self.reset(issued), 'reset'),
                                          lambda: auth(session, 'refresh'))
        self.assertEqual(response.status_code, 401)
        self.assertNotIn(settings.AUTH_REFRESH_COOKIE_NAME, response.cookies)

    def test_refresh_that_wins_the_lock_still_cannot_survive_reset(self):
        session = APIClient()
        self.assertEqual(auth(session, 'login', username=self.user.username, password=PASSWORD).status_code, 200)
        issued = self.issue()
        def refresh_first():
            response = auth(session, 'refresh')
            self.assertEqual(response.status_code, 200)
            session.credentials(HTTP_AUTHORIZATION='Bearer ' + response.data['access'])

        self.assertEqual(self.during_user_write(refresh_first, lambda: self.reset(issued)), 'reset')
        self.assertEqual(session.get('/api/auth/me/').status_code, 401)
        self.assertEqual(auth(session, 'refresh').status_code, 401)

    def test_old_password_login_waiting_on_reset_cannot_issue_tokens(self):
        issued = self.issue()
        response = self.during_user_write(
            lambda: self.assertEqual(self.reset(issued), 'reset'),
            lambda: auth(APIClient(), 'login', username=self.user.username, password=PASSWORD),
        )
        self.assertEqual(response.status_code, 401)
        self.assertNotIn(settings.AUTH_REFRESH_COOKIE_NAME, response.cookies)

    def test_older_delivery_failure_cannot_revoke_selected_newer_link(self):
        entered_delivery, finish_delivery = Event(), Event()
        urls = []

        def send(recipient, url):
            urls.append(url)
            if len(urls) == 1:
                entered_delivery.set()
                if not finish_delivery.wait(5):
                    raise AssertionError('New issuance did not commit while old delivery was pending')
                raise PermanentEmailDeliveryError('Simulated delivery error')

        def issue_in_thread():
            try:
                request_reset(ADDRESS, 'first-source')
            finally:
                connections.close_all()

        with patch('api.password_recovery.send_password_reset', side_effect=send), \
                patch('api.password_recovery.ISSUANCE_COOLDOWN', timedelta(0)):
            with ThreadPoolExecutor(max_workers=1) as pool:
                old = pool.submit(issue_in_thread)
                try:
                    self.assertTrue(entered_delivery.wait(5))
                    request_reset(ADDRESS, 'second-source')
                finally:
                    finish_delivery.set()
                old.result(10)

        first, second = map(credential_from, urls)
        self.assertEqual(recovery(APIClient(), 'validate', **first).data, UNAVAILABLE)
        self.assertEqual(recovery(APIClient(), 'validate', **second).data, {'result': 'valid'})
