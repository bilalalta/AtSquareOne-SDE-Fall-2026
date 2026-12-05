"""AWS SES v2 transport for SquareOne's transactional emails."""

import logging
from email.encoders import encode_base64
from email.utils import parseaddr

import boto3
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError, ClientError, ConnectTimeoutError, EndpointConnectionError,
    NoCredentialsError, ParamValidationError, PartialCredentialsError,
)
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail.backends.base import BaseEmailBackend
from django.core.validators import validate_email

from .email_service import (
    EmailDeliveryError, PermanentEmailDeliveryError, TemporaryEmailDeliveryError,
    UncertainEmailDeliveryError,
)

logger = logging.getLogger(__name__)

_CLIENT_CONFIG = Config(
    connect_timeout=5,
    read_timeout=15,
    retries={'mode': 'standard', 'total_max_attempts': 1},
    ignore_configured_endpoint_urls=True,
)
_THROTTLING_CODES = {'TooManyRequestsException', 'Throttling', 'ThrottlingException'}
_PERMANENT_CODES = {
    'AccessDenied', 'AccessDeniedException', 'AccountSuspendedException',
    'BadRequestException', 'ExpiredToken', 'ExpiredTokenException', 'IncompleteSignature',
    'InvalidClientTokenId', 'InvalidSignatureException', 'LimitExceededException', 'MailFromDomainNotVerifiedException',
    'MalformedHttpRequestException', 'MessageRejected', 'NotAuthorized', 'NotFoundException',
    'OptInRequired', 'RequestEntityTooLargeException', 'SendingPausedException',
    'SignatureDoesNotMatch', 'UnknownOperationException', 'UnrecognizedClientException',
    'ValidationError', 'ValidationException',
}
_RESERVED_HEADERS = {'from', 'sender', 'return-path', 'to', 'cc', 'bcc'}
_SAFE_PROVIDER_CODES = _THROTTLING_CODES | _PERMANENT_CODES | {
    'InternalFailure', 'RequestAbortedException', 'RequestTimeoutException', 'ServiceUnavailable',
}


def ses_demo_recipient():
    if settings.AWS_SES_DEMO_RECIPIENT_ONLY == 'true':
        return settings.EMAIL_FROM_ADDRESS
    return None


def _validate_address(address):
    if not address.isascii() or any(ord(char) < 32 or ord(char) == 127 for char in address):
        raise ValidationError('SES requires a single ASCII email address.')
    validate_email(address)


def validate_ses_configuration():
    """Validate local settings without constructing a client or calling AWS."""
    for name in ('AWS_SES_REGION', 'AWS_SES_ACCESS_KEY_ID', 'AWS_SES_SECRET_ACCESS_KEY'):
        value = getattr(settings, name)
        if not value or any(char.isspace() for char in value):
            raise PermanentEmailDeliveryError(f'{name} must be configured for SES.')
    if settings.AWS_SES_DEMO_RECIPIENT_ONLY not in ('true', 'false'):
        raise PermanentEmailDeliveryError('AWS_SES_DEMO_RECIPIENT_ONLY must be true or false.')
    try:
        _validate_address(settings.EMAIL_FROM_ADDRESS)
        if any(ord(char) < 32 or ord(char) == 127 for char in settings.EMAIL_FROM_NAME):
            raise ValidationError('Invalid sender display name.')
    except ValidationError:
        raise PermanentEmailDeliveryError('Configure a valid SES sender address and display name.') from None


def _build_request(message):
    if len(message.to) != 1 or message.cc or message.bcc:
        raise PermanentEmailDeliveryError('SES transactional email requires exactly one To recipient.')
    if any(name.lower() in _RESERVED_HEADERS or name.lower().startswith(('x-ses-', 'resent-'))
           for name in message.extra_headers):
        raise PermanentEmailDeliveryError('SES sender and recipient headers cannot be overridden.')

    recipient, = message.to
    sender = settings.EMAIL_FROM_ADDRESS
    try:
        _validate_address(recipient)
        if parseaddr(message.from_email)[1] != sender:
            raise ValidationError('Invalid SES message sender.')
        demo_recipient = ses_demo_recipient()
        if demo_recipient is not None and recipient != demo_recipient:
            raise ValidationError('Recipient is outside SES demonstration configuration.')

        mime = message.message()
        # Django may use 8bit for short UTF-8 bodies. Preserve their bytes in
        # transit by encoding those MIME parts before serializing the message.
        for part in mime.walk():
            if part.get('Content-Transfer-Encoding') == '8bit':
                part.set_payload(part.get_payload(decode=True))
                del part['Content-Transfer-Encoding']
                encode_base64(part)
        raw = mime.as_bytes(linesep='\r\n')
    except (ValidationError, ValueError, TypeError):
        raise PermanentEmailDeliveryError('SES message or recipient failed local validation.') from None

    return {
        'FromEmailAddress': sender,
        'Destination': {'ToAddresses': [recipient]},
        'Content': {'Raw': {'Data': raw}},
    }


def _provider_failure(exc):
    error = exc.response.get('Error', {})
    code = error.get('Code')
    status = exc.response.get('ResponseMetadata', {}).get('HTTPStatusCode')
    if isinstance(code, str) and isinstance(status, int) and 400 <= status < 500:
        if code in _THROTTLING_CODES:
            if 'daily message quota exceeded' in str(error.get('Message', '')).lower():
                # Short reminder retries are unsuitable for a rolling daily quota.
                return PermanentEmailDeliveryError('SES rejected email because its daily quota was exceeded.')
            return TemporaryEmailDeliveryError(f'SES throttled email ({code}).')
        if code in _PERMANENT_CODES:
            return PermanentEmailDeliveryError(f'SES rejected email ({code}).')
    status_label = status if isinstance(status, int) and 100 <= status <= 599 else 'unknown'
    code_label = code if isinstance(code, str) and code in _SAFE_PROVIDER_CODES else 'unclassified'
    return UncertainEmailDeliveryError(f'SES acceptance is unknown (HTTP {status_label}, code {code_label}).')


class SESV2EmailBackend(BaseEmailBackend):
    """Submit Django MIME messages to SES with one SDK attempt per message."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._client = None

    def _send(self, message):
        validate_ses_configuration()
        request = _build_request(message)
        if self._client is None:
            try:
                self._client = boto3.client(
                    'sesv2',
                    region_name=settings.AWS_SES_REGION,
                    aws_access_key_id=settings.AWS_SES_ACCESS_KEY_ID,
                    aws_secret_access_key=settings.AWS_SES_SECRET_ACCESS_KEY,
                    config=_CLIENT_CONFIG,
                )
            except (BotoCoreError, ValueError):
                raise PermanentEmailDeliveryError('SES client configuration is invalid.') from None
        try:
            response = self._client.send_email(**request)
        except ClientError as exc:
            raise _provider_failure(exc) from None
        except (ConnectTimeoutError, EndpointConnectionError):
            raise TemporaryEmailDeliveryError('Could not establish an SES connection.') from None
        except (ParamValidationError, NoCredentialsError, PartialCredentialsError):
            raise PermanentEmailDeliveryError('SES request or credentials are invalid.') from None
        except Exception as exc:
            raise UncertainEmailDeliveryError(f'SES acceptance is unknown ({type(exc).__name__}).') from None

        message_id = response.get('MessageId') if isinstance(response, dict) else None
        if not isinstance(message_id, str) or not message_id or any(
            char.isspace() or not char.isprintable() for char in message_id
        ):
            raise UncertainEmailDeliveryError('SES returned no valid acceptance identifier.')
        logger.info('SES accepted a transactional email.')

    def send_messages(self, email_messages):
        accepted = 0
        for message in email_messages or ():
            if not message.recipients():
                continue
            try:
                self._send(message)
            except EmailDeliveryError as exc:
                logger.warning('SES email outcome %s. %s', type(exc).__name__, exc)
                if not self.fail_silently:
                    raise
            else:
                accepted += 1
        return accepted
