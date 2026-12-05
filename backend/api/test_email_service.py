import os
import runpy
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import patch

from django.conf import settings
from django.core import mail
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.mail import EmailMultiAlternatives
from django.test import SimpleTestCase, override_settings
from django.utils.html import escape

from config import settings as project_settings

from .test_email_backends import SES_BACKEND
from .email_service import (
    EmailDeliveryError,
    send_application_reminder,
    send_email_verification,
    send_password_reset,
    send_resume_upload_confirmation,
)


CONSOLE_BACKEND = 'django.core.mail.backends.console.EmailBackend'
TEST_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
DISABLED_BACKEND = 'api.email_service.DisabledEmailBackend'
FRONTEND = 'https://squareone.example'
RECIPIENT = 'candidate@example.com'


@override_settings(
    FRONTEND_BASE_URL=FRONTEND,
    EMAIL_FROM_ADDRESS='sample-sender@example.com',
    EMAIL_FROM_NAME='SquareOne',
)
class EmailServiceTests(SimpleTestCase):
    def assert_email(self, subject, preheader, heading, action, url, content):
        self.assertEqual(settings.EMAIL_BACKEND, TEST_BACKEND)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, [RECIPIENT])
        self.assertEqual(message.recipients(), [RECIPIENT])
        self.assertEqual(message.from_email, 'SquareOne <sample-sender@example.com>')
        self.assertEqual(str(message.message()['From']), message.from_email)
        self.assertEqual(message.subject, subject)
        self.assertEqual(message.content_subtype, 'plain')
        self.assertEqual(message.attachments, [])
        self.assertEqual(len(message.alternatives), 1)
        html, mimetype = message.alternatives[0]
        self.assertEqual(mimetype, 'text/html')
        self.assertIn(preheader, html)
        self.assertIn(url, message.body)
        self.assertIn(f'href="{escape(url)}"', html)
        self.assertEqual(html.count('href='), 1)
        for snippet in ('SquareOne · Career Discovery', heading, action, *content):
            with self.subTest(snippet=snippet):
                self.assertIn(snippet, message.body)
                self.assertIn(escape(snippet), html)
        return message, html

    def test_verification(self):
        url = f'{FRONTEND}/verify-email?example=synthetic&source=test'
        self.assertEqual(send_email_verification(RECIPIENT, url), 1)
        self.assert_email(
            'Verify your SquareOne email address',
            'Confirm your email to enable account recovery and notifications.',
            'Verify your email address',
            'Verify email address',
            url,
            (
                'password recovery and email notifications',
                'Link expires in 24 hours',
                'This link can only be used once.',
                'request a new verification email',
                'you can ignore this email',
                'does not sign you in',
                'account security message from SquareOne',
            ),
        )

    def test_password_reset(self):
        url = f'{FRONTEND}/reset-password?example=synthetic'
        self.assertEqual(send_password_reset(RECIPIENT, url), 1)
        self.assert_email(
            'Reset your SquareOne password',
            'Use your secure, one-time link to choose a new password.',
            'Reset your password',
            'Reset password',
            url,
            (
                'We received a request to reset the password',
                'Link expires in 1 hour',
                'Only your latest reset link is valid, and it can only be used once.',
                'ignore this email',
                'Never share your reset link or password',
                'Your password will not change unless you complete the reset.',
                'account security message from SquareOne',
            ),
        )

    def test_resume_confirmation(self):
        filename = 'Resume <draft> & portfolio.pdf'
        self.assertEqual(send_resume_upload_confirmation(RECIPIENT, filename), 1)
        _, html = self.assert_email(
            'Your SquareOne resume upload is complete',
            'Your resume is available in your Document Library.',
            'Resume uploaded successfully',
            'View Document Library',
            f'{FRONTEND}/documents',
            (
                'Your resume has been uploaded',
                'Uploaded file',
                filename,
                'Sign in to SquareOne to view and manage your documents.',
                'resume upload confirmation emails are enabled',
                'Manage email notifications in your SquareOne Profile.',
            ),
        )
        self.assertNotIn(filename, html)

    def test_reminder(self):
        details = {
            'job_title': 'Platform <Engineer>',
            'company': 'Northwind & Labs',
            'reminder': 'Follow up <img src=x onerror=alert(1)>',
            'due': 'December 5, 2026 · 9:00 AM CST',
        }
        url = f'{FRONTEND}/applications?example=42'
        self.assertEqual(send_application_reminder(RECIPIENT, **details, application_url=url), 1)
        _, html = self.assert_email(
            'Your SquareOne application reminder is due',
            'A scheduled reminder is ready for your attention.',
            'Your application reminder is due',
            'View application',
            url,
            (
                *details.values(),
                'Sign in to SquareOne to view the application and manage your reminders.',
                'application reminder emails are enabled',
                'Manage email notifications in your SquareOne Profile.',
            ),
        )
        self.assertNotIn('<img', html)

    def test_default_tracker_and_supplied_document_links(self):
        send_application_reminder(
            RECIPIENT, job_title='Engineer', company='Northwind',
            reminder='Follow up', due='December 5, 2026 · 9:00 AM CST',
        )
        send_resume_upload_confirmation(
            RECIPIENT, 'Resume.pdf', document_url=f'{FRONTEND}/documents?example=library',
        )
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn(f'{FRONTEND}/applications', mail.outbox[0].body)
        self.assertIn(f'{FRONTEND}/documents?example=library', mail.outbox[1].body)

    def test_rejects_unsafe_action_urls(self):
        for url in (
            'javascript:alert(1)',
            '//squareone.example/verify',
            'http://squareone.example/verify',
            'https://external.example/verify',
            'https://squareone.example:8443/verify',
            'https://squareone.example@external.example/verify',
            'https://intruder@squareone.example/verify',
            'https://squareone.example\\@external.example/verify',
            'https://squareone.example/verify\n',
            '/verify',
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                send_email_verification(RECIPIENT, url)
        self.assertEqual(mail.outbox, [])

    def test_rejects_unsafe_or_missing_frontend_origins(self):
        for origin in (
            '', 'http://localhost:5173', 'https://squareone.example/path',
            'https://squareone.example/?', 'https://squareone.example/#',
            'https://user:secret@squareone.example', 'https://squareone.example:99999',
        ):
            with self.subTest(origin=origin), override_settings(FRONTEND_BASE_URL=origin):
                with self.assertRaisesMessage(ImproperlyConfigured, 'FRONTEND_BASE_URL'):
                    send_resume_upload_confirmation(RECIPIENT, 'Resume.pdf')
        self.assertEqual(mail.outbox, [])

    @override_settings(DEBUG=True, FRONTEND_BASE_URL='http://localhost:5173')
    def test_debug_allows_http_loopback_only(self):
        send_resume_upload_confirmation(RECIPIENT, 'Resume.pdf')
        self.assertIn('http://localhost:5173/documents', mail.outbox[0].body)
        with override_settings(FRONTEND_BASE_URL='http://squareone.example'):
            with self.assertRaises(ImproperlyConfigured):
                send_resume_upload_confirmation(RECIPIENT, 'Resume.pdf')

    def test_rejects_recipient_and_sender_header_injection(self):
        with self.assertRaisesMessage(ValidationError, 'single line'):
            send_resume_upload_confirmation('candidate@example.com\r\nBcc: extra@example.com', 'Resume.pdf')
        for setting in ('EMAIL_FROM_ADDRESS', 'EMAIL_FROM_NAME'):
            with self.subTest(setting=setting), override_settings(**{setting: 'unsafe\nBcc: extra@example.com'}):
                with self.assertRaisesMessage(ValidationError, 'single line'):
                    send_resume_upload_confirmation(RECIPIENT, 'Resume.pdf')
        with self.assertRaises(ValidationError):
            send_resume_upload_confirmation('candidate@example.com, extra@example.com', 'Resume.pdf')
        self.assertEqual(mail.outbox, [])

    def test_backend_reporting_zero_raises_delivery_error(self):
        with patch.object(EmailMultiAlternatives, 'send', return_value=0) as send:
            with self.assertRaisesMessage(EmailDeliveryError, 'did not accept'):
                send_resume_upload_confirmation(RECIPIENT, 'Resume.pdf')
        send.assert_called_once_with(fail_silently=False)
        self.assertEqual(mail.outbox, [])

    def test_backend_raises_sanitized_delivery_error(self):
        url = f'{FRONTEND}/reset-password?example=synthetic'
        with patch.object(EmailMultiAlternatives, 'send', side_effect=OSError(url)):
            with self.assertRaisesMessage(EmailDeliveryError, 'could not accept') as error:
                send_password_reset(RECIPIENT, url)
        self.assertNotIn(url, str(error.exception))
        self.assertTrue(error.exception.__suppress_context__)
        self.assertEqual(mail.outbox, [])

    @override_settings(DEBUG=False, EMAIL_BACKEND=DISABLED_BACKEND)
    def test_disabled_backend_fails_without_printing_message(self):
        stdout = StringIO()
        stderr = StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            with self.assertRaisesMessage(EmailDeliveryError, 'Email delivery is disabled.'):
                send_password_reset(RECIPIENT, f'{FRONTEND}/reset-password?example=synthetic')
        self.assertEqual(stdout.getvalue(), '')
        self.assertEqual(stderr.getvalue(), '')
        self.assertEqual(mail.outbox, [])


class EmailSettingsTests(SimpleTestCase):
    def load_project_settings(self, **env):
        with patch.dict(os.environ, env, clear=True):
            return runpy.run_path(project_settings.__file__)

    def test_local_defaults(self):
        config = self.load_project_settings(DEBUG='True')
        self.assertEqual(config['EMAIL_BACKEND'], CONSOLE_BACKEND)
        self.assertEqual(config['EMAIL_FROM_ADDRESS'], 'no-reply@squareone.example')
        self.assertEqual(config['EMAIL_FROM_NAME'], 'SquareOne')
        self.assertEqual(config['FRONTEND_BASE_URL'], 'http://localhost:5173')

    def test_local_environment_overrides(self):
        config = self.load_project_settings(
            DEBUG='True', EMAIL_BACKEND=TEST_BACKEND, EMAIL_FROM_ADDRESS='dev@example.com',
            EMAIL_FROM_NAME='SquareOne Test', FRONTEND_BASE_URL='http://localhost:4200',
        )
        self.assertEqual(config['EMAIL_BACKEND'], TEST_BACKEND)
        self.assertEqual(config['EMAIL_FROM_ADDRESS'], 'dev@example.com')
        self.assertEqual(config['EMAIL_FROM_NAME'], 'SquareOne Test')
        self.assertEqual(config['FRONTEND_BASE_URL'], 'http://localhost:4200')

    def test_production_defaults_to_disabled(self):
        config = self.load_project_settings(AWS_SES_ACCESS_KEY_ID='fixture', AWS_SES_SECRET_ACCESS_KEY='fixture')
        self.assertEqual(config['EMAIL_BACKEND'], DISABLED_BACKEND)
        self.assertEqual(config['FRONTEND_BASE_URL'], '')

    def test_production_permits_explicit_ses_and_has_no_sender_fallback(self):
        config = self.load_project_settings(EMAIL_BACKEND=SES_BACKEND)
        self.assertEqual(config['EMAIL_BACKEND'], SES_BACKEND)
        self.assertEqual(config['EMAIL_FROM_ADDRESS'], '')
        self.assertEqual(config['REMINDER_ACTUAL_EMAIL_BACKENDS'], {SES_BACKEND})
        self.assertEqual(config['AWS_SES_DEMO_RECIPIENT_ONLY'], 'true')

    def test_rejects_backends_that_could_leak_or_send_messages(self):
        smtp_backend = 'django.core.mail.backends.smtp.EmailBackend'
        for debug, backend in (
            ('False', CONSOLE_BACKEND),
            ('False', TEST_BACKEND),
            ('False', smtp_backend),
            ('True', smtp_backend),
        ):
            with self.subTest(debug=debug, backend=backend):
                with self.assertRaisesMessage(ImproperlyConfigured, 'EMAIL_BACKEND'):
                    self.load_project_settings(DEBUG=debug, EMAIL_BACKEND=backend)
