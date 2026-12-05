import logging

from .email_service import EmailDeliveryError, send_resume_upload_confirmation
from .models import AccountEmail


logger = logging.getLogger(__name__)


def confirm_resume_upload(owner_id, filename):
    """Attempt an optional confirmation once the document transaction has committed."""
    try:
        # A missing preferences row (e.g. a new CLI-created user) has enabled defaults.
        eligible = (
            AccountEmail.objects.filter(user_id=owner_id, user__is_active=True, verified_email__isnull=False)
            .exclude(user__notification_preferences__resume_upload_confirmation_emails=False)
        )
        ownership = eligible.values_list('verified_email', 'ownership_revision').first()
        if ownership:
            recipient, revision = ownership
            send_resume_upload_confirmation(
                recipient, filename, still_eligible=eligible.filter(
                    verified_email=recipient, ownership_revision=revision,
                ).exists,
            )
    except EmailDeliveryError:
        logger.warning('The email backend could not accept a resume upload confirmation.')
    except Exception:
        # A post-commit failure (including configuration or lookup errors) cannot
        # invalidate the upload. Exception details can contain private data.
        logger.error('Could not prepare a resume upload confirmation.')
