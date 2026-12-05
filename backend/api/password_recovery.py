"""Verified-email password recovery. Security state is serialized on the user row."""

from copy import copy
from datetime import timedelta
from json import dumps
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.debug import sensitive_variables
from rest_framework import serializers
from rest_framework.exceptions import Throttled, ValidationError

from .account_email import HOUR, charge_limit
from .email_backends import ses_demo_recipient
from .email_service import CONFIRMED_EMAIL_REJECTIONS, EmailDeliveryError, send_password_reset
from .models import AccountEmail

ISSUANCE_COOLDOWN = timedelta(minutes=1)
ATTEMPT_WINDOW = timedelta(minutes=15)


class RecoveryTokenGenerator(PasswordResetTokenGenerator):
    key_salt = 'squareone.password_recovery.RecoveryTokenGenerator'

    def _make_hash_value(self, account, timestamp):
        # Verified ownership is authoritative. Pending email, legacy contact
        # data, and ordinary sign-in do not end a recovery request.
        return dumps([
            account.user_id, account.user.password, account.verified_email,
            account.ownership_revision, account.reset_selector.hex, timestamp,
        ])

    def _issued_timestamp(self, account):
        return self._num_seconds(account.reset_requested_at.replace(tzinfo=None))

    def issue(self, account):
        return self._make_token_with_timestamp(account, self._issued_timestamp(account), self.secret)

    @sensitive_variables('token')
    def authentic(self, account, token):
        # Verify Django's signature against the persisted issuance timestamp
        # before classifying expiration. Use the precise server time for expiry.
        timestamp = self._issued_timestamp(account)
        return any(
            constant_time_compare(self._make_token_with_timestamp(account, timestamp, secret), token)
            for secret in [self.secret, *self.secret_fallbacks]
        )


tokens = RecoveryTokenGenerator()


class NewPassword(serializers.Serializer):
    password = serializers.CharField(trim_whitespace=False, max_length=4096, write_only=True)
    password_confirm = serializers.CharField(trim_whitespace=False, max_length=4096, write_only=True)


def _eligible(user):
    return user.is_active and user.has_usable_password()


@sensitive_variables('token', 'url')
def request_reset(email, source):
    charge_limit('recovery-request-source', source, maximum=30, window=HOUR)
    try:
        charge_limit('recovery-recipient', email, maximum=5, window=HOUR)
    except Throttled:
        return

    # In demo mode, avoid ownership-dependent work for addresses SES cannot
    # deliver to. The transport still enforces an exact recipient match.
    if settings.EMAIL_BACKEND == 'api.email_backends.SESV2EmailBackend':
        demo_recipient = ses_demo_recipient()
        if demo_recipient is not None and email.lower() != demo_recipient.lower():
            return

    owner = AccountEmail.for_verified_email(email)
    if owner is None or not _eligible(owner.user):
        return

    with transaction.atomic(durable=True):
        user = get_user_model().objects.select_for_update().filter(pk=owner.user_id).first()
        if user is None or not _eligible(user):
            return
        # The initial lookup can race a verified email removal or replacement.
        account = AccountEmail.for_verified_email(email)
        if account is None or account.user_id != user.pk:
            return
        now = timezone.now()
        if account.reset_requested_at and now < account.reset_requested_at + ISSUANCE_COOLDOWN:
            return
        try:
            charge_limit('recovery-issuance-account', user.pk, maximum=5, window=HOUR)
        except Throttled:
            return

        selector = uuid4()
        account.reset_selector = selector
        account.reset_requested_at = now
        account.save(update_fields=['reset_selector', 'reset_requested_at'])
        token = tokens.issue(account)

    url = f'{settings.FRONTEND_BASE_URL.rstrip("/")}/reset-password#request={selector}&token={token}'
    try:
        send_password_reset(account.verified_email, url)
    except CONFIRMED_EMAIL_REJECTIONS:
        with transaction.atomic():
            if get_user_model().objects.select_for_update().filter(pk=user.pk).exists():
                AccountEmail.objects.filter(pk=account.pk, reset_selector=selector).update(reset_selector=None)
    except EmailDeliveryError:
        # Acceptance is unknown. Keep the original expiry and do not resend.
        pass


@sensitive_variables('token')
def _link_status(account, token):
    if (
        account is None or not account.verified_email or not _eligible(account.user)
        or not tokens.authentic(account, token)
    ):
        return 'unavailable'
    expires_at = account.reset_requested_at + timedelta(seconds=settings.PASSWORD_RESET_TIMEOUT)
    return 'expired' if timezone.now() >= expires_at else 'valid'


@sensitive_variables('token')
def check_reset(selector, token, *, signed_in_user_id):
    account = AccountEmail.objects.select_related('user').filter(reset_selector=selector).first()
    if account and signed_in_user_id not in (None, account.user_id):
        return 'unavailable'
    return _link_status(account, token)


@sensitive_variables('token', 'password_data', 'serializer', 'password')
@transaction.atomic
def confirm_reset(selector, token, password_data, *, signed_in_user_id):
    user_id = AccountEmail.objects.filter(reset_selector=selector).values_list('user_id', flat=True).first()
    if user_id is None or signed_in_user_id not in (None, user_id):
        return 'unavailable'
    user = get_user_model().objects.select_for_update().filter(pk=user_id).first()
    if user is None:
        return 'unavailable'
    account = AccountEmail.objects.filter(user=user, reset_selector=selector).first()
    if account:
        account.user = user
    result = _link_status(account, token)
    if result != 'valid':
        return result

    serializer = NewPassword(data=password_data)
    serializer.is_valid(raise_exception=True)
    password = serializer.validated_data['password']
    if password != serializer.validated_data['password_confirm']:
        raise ValidationError({'password_confirm': 'Passwords do not match.'})
    # Django's email similarity validator should see the owned address.
    candidate = copy(user)
    candidate.email = account.verified_email
    try:
        validate_password(password, user=candidate)
    except DjangoValidationError as exc:
        raise ValidationError({'password': exc.messages}) from exc

    user.set_password(password)
    user.save(update_fields=['password'])
    account.reset_selector = None
    account.clear_pending_verification()
    account.save(update_fields=[
        'reset_selector', 'pending_email', 'verification_digest', 'verification_expires_at',
    ])
    return 'reset'
