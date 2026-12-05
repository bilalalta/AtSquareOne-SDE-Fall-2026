"""Email ownership and verification transitions for SquareOne accounts."""

from datetime import timedelta
from hashlib import sha256
from math import ceil
from secrets import token_urlsafe

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.debug import sensitive_variables
from rest_framework.exceptions import APIException, Throttled, ValidationError

from .email_service import CONFIRMED_EMAIL_REJECTIONS, EmailDeliveryError, send_email_verification
from .models import AccountEmail, EmailActionLimit


LINK_LIFETIME = timedelta(hours=24)
SEND_COOLDOWN = timedelta(seconds=60)
HOUR = timedelta(hours=1)


class EmailStateConflict(APIException):
    status_code = 409


def charge_limit(scope, subject, *, maximum, window):
    """Serialize each rate bucket using its database row, including the first request."""
    key = salted_hmac(f'account-email.limit.{scope}', str(subject), algorithm='sha256').hexdigest()
    with transaction.atomic():
        bucket, _ = EmailActionLimit.objects.select_for_update().get_or_create(
            key=key, defaults={'expires_at': timezone.now() + window},
        )
        now = timezone.now()
        if bucket.expires_at <= now:
            bucket.expires_at = now + window
            bucket.attempts = 0
        if bucket.attempts >= maximum:
            raise Throttled(wait=ceil((bucket.expires_at - now).total_seconds()))
        bucket.attempts += 1
        bucket.save(update_fields=['attempts', 'expires_at'])


def _locked_account(user_id):
    user = get_user_model().objects.select_for_update().get(pk=user_id)
    account, _ = AccountEmail.objects.get_or_create(user=user)
    return user, account


def _check_password(user, password):
    if not user.check_password(password):
        raise ValidationError({'password': 'Enter your current password.'})


def _digest(token):
    return sha256(token.encode('ascii')).hexdigest()


@sensitive_variables('password', 'token', 'url')
def request_verification(user_id, source, *, operation, email=None, password=None):
    """Commit before delivery and revoke only on confirmed rejection."""
    charge_limit('send-source', source, maximum=30, window=HOUR)
    with transaction.atomic(durable=True):
        user, account = _locked_account(user_id)
        has_email = bool(account.pending_email or account.verified_email)
        if operation == 'add':
            if has_email:
                raise EmailStateConflict('An email address already exists. Refresh Profile and try again.')
        elif operation == 'change':
            _check_password(user, password)
            if not has_email:
                raise EmailStateConflict('There is no email address to change.')
            if email in (account.pending_email, account.verified_email):
                raise EmailStateConflict('Enter a different email address or resend verification.')
        else:  # Registration and resends draw from the already committed pending address.
            email = account.pending_email
            if not email:
                raise EmailStateConflict('There is no pending email address to verify.')

        now = timezone.now()
        if account.last_requested_at and now < account.last_requested_at + SEND_COOLDOWN:
            wait = account.last_requested_at + SEND_COOLDOWN - now
            raise Throttled(wait=ceil(wait.total_seconds()))

        charge_limit('send-account', user_id, maximum=10, window=HOUR)
        charge_limit('send-recipient', email, maximum=5, window=HOUR)

        token = token_urlsafe(32)
        digest = _digest(token)
        account.pending_email = email
        account.verification_digest = digest
        account.verification_expires_at = now + LINK_LIFETIME
        account.last_requested_at = now
        account.save()

    url = f'{settings.FRONTEND_BASE_URL.rstrip("/")}/verify-email#token={token}'
    try:
        send_email_verification(email, url)
    except CONFIRMED_EMAIL_REJECTIONS:
        # Use the same user lock as account mutations, which can save the whole
        # account row. The digest also fences cleanup against newer requests.
        with transaction.atomic():
            if get_user_model().objects.select_for_update().filter(pk=user_id).exists():
                AccountEmail.objects.filter(pk=account.pk, verification_digest=digest).update(
                    verification_digest=None, verification_expires_at=None,
                )
        return 'unavailable'
    except EmailDeliveryError:
        return 'uncertain'
    return 'accepted'


@transaction.atomic
def cancel_verification(user_id):
    _, account = _locked_account(user_id)
    if not account.pending_email:
        return False
    account.clear_pending_verification()
    account.save()
    return True


@transaction.atomic
def remove_email(user_id, password):
    user, account = _locked_account(user_id)
    _check_password(user, password)
    if account.verified_email:
        account.ownership_revision += 1
    account.verified_email = None
    account.verified_at = None
    account.ownership_started_at = None
    account.clear_pending_verification()
    account.save()
    if user.email:
        # Clear the built-in legacy contact field as well when explicitly removing email.
        user.email = ''
        user.save(update_fields=['email'])


@sensitive_variables('token')
def confirm_verification(token, *, signed_in_user_id=None):
    digest = _digest(token)
    user_id = AccountEmail.objects.filter(verification_digest=digest).values_list('user_id', flat=True).first()
    if user_id is None or (signed_in_user_id is not None and signed_in_user_id != user_id):
        return 'unavailable'

    with transaction.atomic():
        # Match the lock order used by every authenticated mutation.
        user = get_user_model().objects.select_for_update().filter(pk=user_id, is_active=True).first()
        if user is None:
            return 'unavailable'
        account = AccountEmail.objects.filter(user=user, verification_digest=digest).first()
        if account is None or not account.pending_email or not account.verification_expires_at:
            return 'unavailable'
        now = timezone.now()
        if now >= account.verification_expires_at:
            return 'expired'
        # A committed owner means this request cannot succeed. The unique index
        # still arbitrates racing claims for addresses with no current owner.
        owner = AccountEmail.for_verified_email(account.pending_email)
        if owner is not None and owner.user_id != user_id:
            return 'unavailable'
        if not account.verified_email:
            account.verified_at = now
        account.ownership_started_at = now
        account.verified_email = account.pending_email
        account.ownership_revision += 1
        account.clear_pending_verification()
        try:
            with transaction.atomic():
                account.save()
        except IntegrityError as exc:
            constraint = getattr(getattr(exc.__cause__, 'diag', None), 'constraint_name', None)
            if constraint != 'account_verified_email_ci_unique':
                raise
            return 'unavailable'
    return 'verified'
