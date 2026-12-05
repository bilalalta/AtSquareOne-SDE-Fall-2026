from email import policy
from email.parser import BytesParser
from unittest.mock import Mock, patch

import boto3
from botocore.awsrequest import AWSResponse
from botocore.exceptions import ClientError, ConnectionClosedError, EndpointConnectionError, ReadTimeoutError
from django.core.mail import EmailMessage
from django.test import SimpleTestCase, override_settings

from .email_backends import SESV2EmailBackend
from .email_service import (
    PermanentEmailDeliveryError, TemporaryEmailDeliveryError, UncertainEmailDeliveryError,
    send_application_reminder, send_email_verification, send_password_reset, send_resume_upload_confirmation,
)

SES_BACKEND = 'api.email_backends.SESV2EmailBackend'
SENDER = 'demo@example.test'
FRONTEND = 'https://squareone.example'
SES_SETTINGS = {
    'EMAIL_BACKEND': SES_BACKEND,
    'EMAIL_FROM_ADDRESS': SENDER,
    'EMAIL_FROM_NAME': 'SquareOne',
    'FRONTEND_BASE_URL': FRONTEND,
    'AWS_SES_REGION': 'us-east-2',
    'AWS_SES_ACCESS_KEY_ID': 'fake-ses-access-key',
    'AWS_SES_SECRET_ACCESS_KEY': 'fake-ses-secret-key',
    'AWS_SES_DEMO_RECIPIENT_ONLY': 'true',
}


def provider_error(code, status, message='Synthetic rejection for private@example.test'):
    return ClientError({
        'Error': {'Code': code, 'Message': message},
        'ResponseMetadata': {'HTTPStatusCode': status},
    }, 'SendEmail')


@override_settings(**SES_SETTINGS)
class SESV2EmailBackendTests(SimpleTestCase):
    def setUp(self):
        self.create_client = self.enterContext(patch('api.email_backends.boto3.client'))
        self.send = self.create_client.return_value.send_email
        self.send.return_value = {'MessageId': 'synthetic-accepted'}
        self.backend = SESV2EmailBackend()

    def message(self, recipient=SENDER, **kwargs):
        return EmailMessage('Synthetic subject', 'Synthetic body', SENDER, [recipient], **kwargs)

    def test_lazy_client_and_empty_list(self):
        self.assertEqual(self.backend.send_messages([]), 0)
        self.assertEqual(self.backend.send_messages([EmailMessage()]), 0)
        self.create_client.assert_not_called()

    def test_client_uses_explicit_ses_credentials_and_effective_retry_config(self):
        session = boto3.session.Session()
        # Real client construction with fixture credentials, but stub the operation.
        with patch.object(session, 'client', wraps=session.client) as factory:
            def build(*args, **kwargs):
                client = factory(*args, **kwargs)
                client.send_email = self.send
                self.assertEqual(client.meta.config.region_name, 'us-east-2')
                self.assertEqual(client.meta.config.connect_timeout, 5)
                self.assertEqual(client.meta.config.read_timeout, 15)
                self.assertEqual(client.meta.config.retries, {'mode': 'standard', 'total_max_attempts': 1})
                return client

            self.create_client.side_effect = build
            self.assertEqual(self.backend.send_messages([self.message(), self.message()]), 2)
        self.create_client.assert_called_once()
        args, kwargs = self.create_client.call_args
        self.assertEqual(args, ('sesv2',))
        self.assertEqual(kwargs['aws_access_key_id'], SES_SETTINGS['AWS_SES_ACCESS_KEY_ID'])
        self.assertEqual(kwargs['aws_secret_access_key'], SES_SETTINGS['AWS_SES_SECRET_ACCESS_KEY'])
        self.assertEqual(self.send.call_count, 2)

    def test_all_templates_use_single_recipient_and_preserve_multipart_mime(self):
        calls = [
            (send_email_verification, (SENDER, FRONTEND + '/verify-email#test'), {}, '/verify-email#test'),
            (send_password_reset, (SENDER, FRONTEND + '/reset-password#test'), {}, '/reset-password#test'),
            (send_resume_upload_confirmation, (SENDER, 'Résumé <draft>.pdf'), {}, '/documents'),
            (send_application_reminder, (SENDER,), {
                'job_title': 'Engineer', 'company': 'Test', 'reminder': 'Café <today>', 'due': '9:00 AM',
            }, '/applications'),
        ]
        for send, args, kwargs, path in calls:
            with self.subTest(workflow=send.__name__):
                self.assertEqual(send(*args, **kwargs), 1)
                request = self.send.call_args.kwargs
                self.assertEqual(request['FromEmailAddress'], SENDER)
                self.assertEqual(request['Destination'], {'ToAddresses': [SENDER]})
                raw = request['Content']['Raw']['Data']
                mime = BytesParser(policy=policy.default).parsebytes(raw)
                self.assertEqual(mime['From'].addresses[0].display_name, 'SquareOne')
                self.assertEqual(mime['From'].addresses[0].addr_spec, SENDER)
                self.assertEqual(mime['To'].addresses[0].addr_spec, SENDER)
                self.assertNotIn('Bcc', mime)
                self.assertEqual(mime.get_content_type(), 'multipart/alternative')
                plain, html = tuple(mime.iter_parts())
                self.assertEqual(plain.get_content_type(), 'text/plain')
                self.assertEqual(html.get_content_type(), 'text/html')
                self.assertIn(FRONTEND + path, plain.get_content())
                self.assertIn(FRONTEND + path, html.get_content())
                self.assertIn('SquareOne · Career Discovery', plain.get_content())
                self.assertFalse(list(mime.iter_attachments()))
        self.assertIn('Café <today>', plain.get_content())
        self.assertIn('Café &lt;today&gt;', html.get_content())
        raw.decode('ascii')
        self.assertEqual(self.send.call_count, 4)

    def test_real_sdk_transport_does_not_retry_an_http_server_error(self):
        session = boto3.session.Session()
        sent = Mock()

        def build(*args, **kwargs):
            client = session.client(*args, **kwargs)
            raw = Mock()
            raw.stream.return_value = iter([b'{"message": "Synthetic service failure"}'])
            sent.return_value = AWSResponse(
                client.meta.endpoint_url, 503, {'x-amzn-errortype': 'ServiceUnavailable'}, raw,
            )
            client.meta.events.register('before-send.sesv2.SendEmail', sent)
            return client

        self.create_client.side_effect = build
        with self.assertLogs('api.email_backends', 'WARNING'):
            with self.assertRaisesMessage(UncertainEmailDeliveryError, 'HTTP 503, code ServiceUnavailable'):
                self.backend.send_messages([self.message()])
        sent.assert_called_once()

    def test_incomplete_configuration_never_creates_a_client(self):
        for name in ('AWS_SES_REGION', 'AWS_SES_ACCESS_KEY_ID', 'AWS_SES_SECRET_ACCESS_KEY',
                     'EMAIL_FROM_ADDRESS', 'AWS_SES_DEMO_RECIPIENT_ONLY'):
            with self.subTest(name=name), override_settings(**{name: ''}):
                with self.assertRaises(PermanentEmailDeliveryError):
                    self.backend.send_messages([self.message()])
        self.create_client.assert_not_called()

    def test_unauthorized_recipients_and_header_overrides_never_dispatch(self):
        for message in (
            self.message('other@example.test'), self.message(cc=['other@example.test']),
            self.message(bcc=['other@example.test']), self.message(headers={'bCc': SENDER}),
            self.message(headers={'From': 'other@example.test'}),
            self.message(headers={'Subject': 'Synthetic\nBcc: other@example.test'}),
        ):
            with self.assertRaises(PermanentEmailDeliveryError):
                self.backend.send_messages([message])
        self.create_client.assert_not_called()

    @override_settings(AWS_SES_DEMO_RECIPIENT_ONLY='false')
    def test_demo_restriction_can_be_disabled_for_a_different_iam_policy(self):
        self.assertEqual(self.backend.send_messages([self.message('other@example.test')]), 1)
        self.assertEqual(self.send.call_args.kwargs['Destination'], {'ToAddresses': ['other@example.test']})

    def test_documented_rejections_and_ambiguous_errors_are_sanitized(self):
        for error, expected in (
            (provider_error('TooManyRequestsException', 429), TemporaryEmailDeliveryError),
            (provider_error('ThrottlingException', 400, 'Daily message quota exceeded.'),
             PermanentEmailDeliveryError),
            (provider_error('AccessDeniedException', 403), PermanentEmailDeliveryError),
            (provider_error('UnrecognizedClientException', 403), PermanentEmailDeliveryError),
            (provider_error('ExpiredTokenException', 403), PermanentEmailDeliveryError),
            (provider_error('BadRequestException', 400), PermanentEmailDeliveryError),
            (provider_error('MessageRejected', 400, 'Email address is not verified: private@example.test'),
             PermanentEmailDeliveryError),
            (provider_error('MailFromDomainNotVerifiedException', 400), PermanentEmailDeliveryError),
            (provider_error('SendingPausedException', 400), PermanentEmailDeliveryError),
            (provider_error('AccountSuspendedException', 400), PermanentEmailDeliveryError),
            (provider_error('InternalFailure', 500), UncertainEmailDeliveryError),
            (provider_error('TooManyRequestsException', 503), UncertainEmailDeliveryError),
            (provider_error('RequestAbortedException', 400), UncertainEmailDeliveryError),
            (EndpointConnectionError(endpoint_url='https://ses.example.test'), TemporaryEmailDeliveryError),
            (ReadTimeoutError(endpoint_url='https://ses.example.test'), UncertainEmailDeliveryError),
            (ConnectionClosedError(endpoint_url='https://ses.example.test'), UncertainEmailDeliveryError),
            (RuntimeError('private@example.test'), UncertainEmailDeliveryError),
        ):
            with self.subTest(error=type(error).__name__):
                self.send.reset_mock(side_effect=True)
                self.send.side_effect = error
                with self.assertLogs('api.email_backends', 'WARNING') as captured:
                    with self.assertRaises(expected) as raised:
                        self.backend.send_messages([self.message()])
                self.assertNotIn('private@example.test', str(raised.exception) + ''.join(captured.output))
                self.send.assert_called_once()

    def test_missing_or_invalid_message_id_does_not_count_as_acceptance(self):
        backend = SESV2EmailBackend(fail_silently=True)
        for response in ({}, {'MessageId': None}, {'MessageId': 123}, {'MessageId': ' '}, None):
            self.send.return_value = response
            with self.assertLogs('api.email_backends', 'WARNING'):
                self.assertEqual(backend.send_messages([self.message()]), 0)
