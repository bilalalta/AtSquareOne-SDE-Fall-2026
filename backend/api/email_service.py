"""Build and send SquareOne transactional emails through Django."""

from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.mail import EmailMultiAlternatives
from django.core.mail.backends.base import BaseEmailBackend
from django.core.mail.message import sanitize_address
from django.core.validators import URLValidator, validate_email
from django.template import TemplateDoesNotExist, TemplateSyntaxError
from django.template.loader import render_to_string


class EmailDeliveryError(Exception):
    """The backend did not confirm acceptance of the message."""


class TemporaryEmailDeliveryError(EmailDeliveryError):
    """The backend confirmed nonacceptance and the request can be retried."""


class PermanentEmailDeliveryError(EmailDeliveryError):
    """The request cannot succeed by retrying it unchanged."""


class UncertainEmailDeliveryError(EmailDeliveryError):
    """Backend acceptance is unknown. An automatic retry could duplicate mail."""


CONFIRMED_EMAIL_REJECTIONS = (
    TemporaryEmailDeliveryError, PermanentEmailDeliveryError, ImproperlyConfigured,
    ValidationError, ValueError, TemplateDoesNotExist, TemplateSyntaxError,
)


class DisabledEmailBackend(BaseEmailBackend):
    def send_messages(self, email_messages):
        if not email_messages:
            return 0
        raise PermanentEmailDeliveryError('Email delivery is disabled.')


_validate_web_url = URLValidator(schemes=['https', 'http'])
_loopback_hosts = {'localhost', '127.0.0.1', '::1'}


def _url_origin(url):
    try:
        if '\\' in url or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in url):
            raise ValueError
        _validate_web_url(url)
        parts = urlsplit(url)
        if parts.username is not None or parts.password is not None:
            raise ValueError
        if parts.scheme == 'http' and not (settings.DEBUG and parts.hostname in _loopback_hosts):
            raise ValueError
        port = parts.port
    except (ValidationError, ValueError):
        raise ValueError('Email links require a valid HTTPS URL or an HTTP loopback URL in development.') from None

    default_port = 443 if parts.scheme == 'https' else 80
    return parts.scheme, parts.hostname, default_port if port is None else port


def _action_url(url, *, default_path=None):
    base_url = settings.FRONTEND_BASE_URL
    try:
        origin = _url_origin(base_url)
        if urlsplit(base_url).path not in ('', '/') or '?' in base_url or '#' in base_url:
            raise ValueError
    except ValueError:
        raise ImproperlyConfigured('FRONTEND_BASE_URL must be a valid frontend origin for email links.') from None

    if url is None and default_path is not None:
        return base_url.rstrip('/') + default_path
    if not url or _url_origin(url) != origin:
        raise ValueError('Email action URLs must use the configured frontend origin.')
    return url


def _render_templates(template, context):
    plain_text = render_to_string(f'email/{template}.txt', context).strip()
    html = render_to_string(f'email/{template}.html', context)
    return plain_text, html


def _build_message(recipient, subject, plain_text, html):
    from_address = settings.EMAIL_FROM_ADDRESS
    from_name = settings.EMAIL_FROM_NAME
    if any('\r' in value or '\n' in value for value in (recipient, from_address, from_name)):
        raise ValidationError('Email headers must be on a single line.')
    validate_email(recipient)
    validate_email(from_address)

    message = EmailMultiAlternatives(
        subject=subject,
        body=plain_text,
        from_email=sanitize_address((from_name, from_address), 'utf-8'),
        to=[recipient],
    )
    message.attach_alternative(html, 'text/html')
    return message


def _deliver(message):
    try:
        accepted = message.send(fail_silently=False)
    except EmailDeliveryError:
        raise
    except Exception:
        # A backend exception may contain headers, body text, or security links.
        raise UncertainEmailDeliveryError('The email backend could not accept the message.') from None
    if accepted != 1:
        raise UncertainEmailDeliveryError('The email backend did not accept the message.')
    return accepted


def _send(recipient, template, *, subject, preheader, heading, action_label, action_url,
          still_eligible=None, **details):
    context = {
        'subject': subject,
        'preheader': preheader,
        'heading': heading,
        'action_label': action_label,
        'action_url': action_url,
        **details,
    }
    plain_text, html = _render_templates(template, context)
    message = _build_message(recipient, subject, plain_text, html)
    if still_eligible is not None and not still_eligible():
        return 0
    return _deliver(message)


def send_email_verification(recipient: str, verification_url: str) -> int:
    """Accept a caller-generated verification link and return the backend's acceptance count."""
    return _send(
        recipient,
        'verification',
        subject='Verify your SquareOne email address',
        preheader='Confirm your email to enable account recovery and notifications.',
        heading='Verify your email address',
        action_label='Verify email address',
        action_url=_action_url(verification_url),
    )


def send_password_reset(recipient: str, reset_url: str) -> int:
    """Accept a caller-generated reset link and return the backend's acceptance count."""
    return _send(
        recipient,
        'password_reset',
        subject='Reset your SquareOne password',
        preheader='Use your secure, one-time link to choose a new password.',
        heading='Reset your password',
        action_label='Reset password',
        action_url=_action_url(reset_url),
    )


def send_resume_upload_confirmation(
    recipient: str, filename: str, *, document_url: str | None = None, still_eligible=None,
) -> int:
    """Link to the protected Document Library by default."""
    return _send(
        recipient,
        'resume_upload',
        subject='Your SquareOne resume upload is complete',
        preheader='Your resume is available in your Document Library.',
        heading='Resume uploaded successfully',
        action_label='View Document Library',
        action_url=_action_url(document_url, default_path='/documents'),
        still_eligible=still_eligible,
        filename=filename,
    )


def send_application_reminder(
    recipient: str,
    *,
    job_title: str,
    company: str,
    reminder: str,
    due: str,
    application_url: str | None = None,
) -> int:
    """Accept a localized due display value and link to the protected tracker by default.

    Callers can supply a same-origin application URL once a deep link is available.
    """
    return _send(
        recipient,
        'application_reminder',
        subject='Your SquareOne application reminder is due',
        preheader='A scheduled reminder is ready for your attention.',
        heading='Your application reminder is due',
        action_label='View application',
        action_url=_action_url(application_url, default_path='/applications'),
        job_title=job_title,
        company=company,
        reminder=reminder,
        due=due,
    )
