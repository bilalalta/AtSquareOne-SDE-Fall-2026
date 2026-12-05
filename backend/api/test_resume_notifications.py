from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from . import email_service
from .document_storage import DocumentStorageError
from .email_service import EmailDeliveryError
from .models import AccountEmail, Document, NotificationPreferences
from .test_account_email import ADDRESS, FRONTEND, PASSWORD, action, token_from
from .test_documents import pdf_file


@override_settings(FRONTEND_BASE_URL=FRONTEND, PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class ResumeNotificationTests(APITestCase):
    def setUp(self):
        self.owner = User.objects.create_user('resume-uploader', password=PASSWORD, email='legacy@example.test')
        self.client.force_authenticate(self.owner)
        storage = patch('api.views.upload_document')
        self.storage = storage.start()
        self.addCleanup(storage.stop)

    def upload(self, filename='resume.pdf', category='resume'):
        return self.client.post('/api/documents/', {'file': pdf_file(filename), 'category': category}, format='multipart')

    def verified(self):
        return AccountEmail.objects.create(user=self.owner, verified_email=ADDRESS, verified_at=timezone.now())

    def test_eligible_upload_dispatches_once_after_commit_with_protected_library_link(self):
        self.verified()
        filename = 'Resume & <b>Portfolio.pdf'
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            response = self.upload(filename)
            self.assertEqual(response.status_code, 201)
            self.assertEqual(Document.objects.get(pk=response.data['id']).owner, self.owner)
            self.assertFalse(mail.outbox)
        self.assertEqual(len(callbacks), 1)
        self.storage.assert_called_once()
        message, = mail.outbox
        self.assertEqual(message.to, [ADDRESS])
        self.assertEqual(message.attachments, [])
        self.assertIn(filename, message.body)
        self.assertIn(f'{FRONTEND}/documents', message.body)
        self.assertIn('Resume &amp; &lt;b&gt;Portfolio.pdf', message.alternatives[0][0])

    def test_disabled_preference_suppresses_confirmation(self):
        self.verified()
        preferences = NotificationPreferences.for_user(self.owner)
        preferences.resume_upload_confirmation_emails = False
        preferences.save(update_fields=['resume_upload_confirmation_emails'])
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.upload().status_code, 201)
        self.assertFalse(mail.outbox)

    def test_legacy_contact_and_initial_pending_email_are_ineligible(self):
        other = User.objects.create_user('unrelated-verified')
        AccountEmail.objects.create(user=other, verified_email='other@example.test')
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.upload().status_code, 201)
        self.assertFalse(mail.outbox)
        AccountEmail.objects.create(user=self.owner, pending_email=ADDRESS)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.upload().status_code, 201)
        self.assertFalse(mail.outbox)

    def test_verified_address_before_and_after_pending_replacement(self):
        self.verified()
        replacement = 'new-resume-recipient@example.test'
        response = action(self.client, 'change', email=replacement, password=PASSWORD)
        self.assertEqual(response.data['delivery'], 'accepted')
        token = token_from(mail.outbox[-1])
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.upload().status_code, 201)
        self.assertEqual(mail.outbox[-1].to, [ADDRESS])
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.upload().status_code, 201)
            self.assertEqual(action(self.client, 'verify', token=token).status_code, 200)
        self.assertEqual(mail.outbox[-1].to, [replacement])
        self.assertEqual(len(mail.outbox), 3)

    def test_preference_change_before_commit_is_respected(self):
        self.verified()
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.upload().status_code, 201)
            response = self.client.patch('/api/auth/notification-preferences/',
                                         {'resume_upload_confirmation_emails': False}, format='json')
            self.assertEqual(response.status_code, 200)
        self.assertFalse(mail.outbox)

    def test_preference_or_ownership_change_during_preparation_suppresses_delivery(self):
        account = self.verified()
        preferences = NotificationPreferences.for_user(self.owner)

        def opt_out():
            NotificationPreferences.objects.filter(pk=preferences.pk).update(resume_upload_confirmation_emails=False)

        def replace_address():
            AccountEmail.objects.filter(pk=account.pk).update(
                verified_email='replacement@example.test', ownership_revision=1,
            )

        real_render = email_service._render_templates
        for change in (opt_out, replace_address):
            with self.subTest(change=change.__name__):
                def render(*args):
                    rendered = real_render(*args)
                    change()
                    return rendered

                with patch.object(email_service, '_render_templates', side_effect=render) as prepare:
                    with self.captureOnCommitCallbacks(execute=True):
                        self.assertEqual(self.upload().status_code, 201)
                prepare.assert_called_once()
                self.assertFalse(mail.outbox)
                NotificationPreferences.objects.filter(pk=preferences.pk).update(resume_upload_confirmation_emails=True)

    def test_storage_failure_does_not_register_confirmation(self):
        self.verified()
        self.storage.side_effect = DocumentStorageError('Unavailable.')
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            self.assertEqual(self.upload().status_code, 503)
        self.assertEqual(callbacks, [])
        self.assertFalse(Document.objects.exists())
        self.assertFalse(mail.outbox)

    def test_failed_document_persistence_cleans_storage_and_does_not_register_confirmation(self):
        self.verified()
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            with patch('api.views.Document.objects.create', side_effect=IntegrityError), patch('api.views.delete_document') as cleanup:
                with self.assertRaises(IntegrityError):
                    self.upload()
                cleanup.assert_called_once_with(self.storage.call_args.args[1])
        self.assertEqual(callbacks, [])
        self.assertFalse(Document.objects.exists())
        self.assertFalse(mail.outbox)

    def test_rollback_discards_confirmation(self):
        self.verified()
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            with transaction.atomic():
                self.assertEqual(self.upload().status_code, 201)
                transaction.set_rollback(True)
        self.assertEqual(callbacks, [])
        self.assertFalse(Document.objects.exists())
        self.assertFalse(mail.outbox)

    def test_delivery_failure_preserves_upload_and_logs_safely(self):
        self.verified()
        with patch('api.resume_notifications.send_resume_upload_confirmation',
                   side_effect=EmailDeliveryError('private backend details')) as send:
            with self.assertLogs('api.resume_notifications', 'WARNING') as logs:
                with self.captureOnCommitCallbacks(execute=True):
                    response = self.upload()
        self.assertEqual(send.call_args.args, (ADDRESS, 'resume.pdf'))
        send.assert_called_once()
        self.assertEqual(response.status_code, 201)
        self.assertTrue(Document.objects.filter(pk=response.data['id'], owner=self.owner).exists())
        self.assertEqual(logs.output, [
            'WARNING:api.resume_notifications:The email backend could not accept a resume upload confirmation.',
        ])

    def test_other_categories_view_download_and_delete_do_not_register_confirmation(self):
        self.verified()
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            response = self.upload(category='other')
            self.assertEqual(response.status_code, 201)
            path = f"/api/documents/{response.data['id']}/"
            self.assertEqual(self.client.get(path).status_code, 200)
            with patch('api.views.create_download_url', return_value='https://storage.example.test/sample'):
                self.assertEqual(self.client.post(f'{path}access/', {}, format='json').status_code, 200)
            with patch('api.views.delete_document'):
                self.assertEqual(self.client.delete(path).status_code, 204)
        self.assertEqual(callbacks, [])
        self.assertFalse(mail.outbox)
