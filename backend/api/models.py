from django.conf import settings
from django.utils import timezone
from django.db import models
from django.db.models.functions import Lower


class Job(models.Model):
    title = models.CharField(max_length=200)
    company = models.CharField(max_length=200)
    location = models.CharField(max_length=200)
    description = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=['deleted_at', '-created_at'],
                name='api_job_archive_created_idx',
            ),
        ]

    def __str__(self):
        return f"{self.title} at {self.company}"




class Application(models.Model):
    class Source(models.TextChoices):
        SQUAREONE = 'squareone', 'SquareOne'
        MANUAL = 'manual', 'Manual'

    class Status(models.TextChoices):
        SAVED = 'saved', 'Saved'
        APPLIED = 'applied', 'Applied'
        INTERVIEWING = 'interviewing', 'Interviewing'
        OFFERED = 'offered', 'Offered'
        ACCEPTED = 'accepted', 'Accepted'
        REJECTED = 'rejected', 'Rejected'
        WITHDRAWN = 'withdrawn', 'Withdrawn'
        CLOSED = 'closed', 'Closed'

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='applications',
    )

    job = models.ForeignKey(
        Job,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='applications',
    )

    # Preserve job details even if the posting is deleted.
    job_title = models.CharField(max_length=200)
    company = models.CharField(max_length=200)
    source = models.CharField(
        max_length=20,
        choices=Source.choices,
        default=Source.SQUAREONE,
        editable=False,
    )
    location = models.CharField(max_length=200, blank=True)
    external_job_url = models.URLField(blank=True)

    class WorkArrangement(models.TextChoices):
        REMOTE = 'remote', 'Remote'
        HYBRID = 'hybrid', 'Hybrid'
        ON_SITE = 'on_site', 'On-site'

    work_arrangement = models.CharField(
        max_length=20,
        choices=WorkArrangement.choices,
        blank=True,
    )

    class EmploymentType(models.TextChoices):
        FULL_TIME = 'full_time', 'Full-time'
        PART_TIME = 'part_time', 'Part-time'
        INTERNSHIP = 'internship', 'Internship'
        CONTRACT = 'contract', 'Contract'

    employment_type = models.CharField(
        max_length=20,
        choices=EmploymentType.choices,
        blank=True,
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.SAVED,
    )

    applied_date = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    archived_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=models.Q(status__in=[
                    'saved',
                    'applied',
                    'interviewing',
                    'offered',
                    'accepted',
                    'rejected',
                    'withdrawn',
                    'closed',
                ]),
                name='api_application_status_valid',
            ),
        ]
        indexes = [
            models.Index(
                fields=['owner', 'archived_at'],
                name='api_app_owner_archive_idx',
            ),
        ]

    def __str__(self):
        return f"{self.job_title} at {self.company} - {self.status}"


class ApplicationActivity(models.Model):
    class EventType(models.TextChoices):
        CREATED = 'created', 'Application created'
        STATUS_CHANGED = 'status_changed', 'Status changed'
        ARCHIVED = 'archived', 'Application archived'
        RESTORED = 'restored', 'Application restored'

    application = models.ForeignKey(
        Application,
        on_delete=models.CASCADE,
        related_name='activities',
    )
    event_type = models.CharField(max_length=30, choices=EventType.choices)
    previous_status = models.CharField(
        max_length=20,
        choices=Application.Status.choices,
        null=True,
        blank=True,
    )
    new_status = models.CharField(
        max_length=20,
        choices=Application.Status.choices,
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']
        indexes = [
            models.Index(
                fields=['application', 'created_at'],
                name='api_activity_app_created_idx',
            ),
        ]

    def __str__(self):
        return f"{self.application_id}: {self.get_event_type_display()}"


class ApplicationReminder(models.Model):
    application = models.ForeignKey(
        Application,
        on_delete=models.CASCADE,
        related_name='reminders',
    )
    title = models.CharField(max_length=200)
    due_date = models.DateField()
    due_time = models.TimeField(null=True, blank=True)
    note = models.TextField(blank=True)
    enabled = models.BooleanField(default=True)
    email_enabled_since = models.DateTimeField(default=timezone.now, editable=False)
    email_schedule_set_at = models.DateTimeField(null=True, editable=False)
    scheduled_email_at = models.DateTimeField(null=True, editable=False)
    schedule_timezone = models.CharField(max_length=100, blank=True, editable=False)
    schedule_adjustment = models.CharField(max_length=12, blank=True, editable=False)
    schedule_revision = models.PositiveBigIntegerField(default=0, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['due_date', 'due_time', 'id']
        constraints = [
            models.CheckConstraint(
                check=(
                    models.Q(scheduled_email_at__isnull=True, schedule_timezone='', schedule_revision=0, schedule_adjustment='')
                    | (models.Q(scheduled_email_at__isnull=False, schedule_revision__gt=0)
                       & ~models.Q(schedule_timezone=''))
                ),
                name='api_reminder_email_schedule_valid',
            ),
        ]
        indexes = [
            models.Index(
                fields=['application', 'enabled', 'due_date'],
                name='api_reminder_app_enabled_idx',
            ),
            models.Index(
                fields=['scheduled_email_at'],
                condition=models.Q(enabled=True, scheduled_email_at__isnull=False),
                name='api_reminder_email_due_idx',
            ),
        ]

    def __str__(self):
        return f"{self.title} for application {self.application_id}"


class Document(models.Model):
    class Category(models.TextChoices):
        RESUME = 'resume', 'Resume'
        COVER_LETTER = 'cover_letter', 'Cover Letter'
        CERTIFICATE = 'certificate', 'Certificate'
        TRANSCRIPT = 'transcript', 'Transcript'
        OTHER = 'other', 'Other'

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='documents',
    )
    original_filename = models.CharField(max_length=255)
    display_name = models.CharField(max_length=255)
    category = models.CharField(
        max_length=20,
        choices=Category.choices,
        default=Category.OTHER,
    )
    s3_object_key = models.CharField(max_length=512, unique=True)
    file_size = models.PositiveBigIntegerField()
    content_type = models.CharField(max_length=100)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    applications = models.ManyToManyField(
        Application,
        through='ApplicationDocument',
        related_name='documents',
    )

    class Meta:
        ordering = ['-uploaded_at', '-id']
        indexes = [
            models.Index(
                fields=['owner', 'category', 'uploaded_at'],
                name='api_doc_owner_cat_time_idx',
            ),
        ]

    def __str__(self):
        return self.display_name


class ApplicationDocument(models.Model):
    application = models.ForeignKey(
        Application,
        on_delete=models.CASCADE,
        related_name='document_links',
    )
    document = models.ForeignKey(
        Document,
        on_delete=models.CASCADE,
        related_name='application_links',
    )
    attached_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['application', 'document'],
                name='api_unique_application_document',
            ),
        ]
        indexes = [
            models.Index(
                fields=['application', 'attached_at'],
                name='api_app_doc_app_time_idx',
            ),
        ]

    def clean(self):
        from django.core.exceptions import ValidationError

        if (
            self.application_id
            and self.document_id
            and self.application.owner_id != self.document.owner_id
        ):
            raise ValidationError(
                'The document and application must have the same owner.'
            )


class AccountEmail(models.Model):
    """Authoritative email ownership. Django User.email is legacy contact data."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='account_email',
    )
    verified_email = models.EmailField(null=True, blank=True)
    pending_email = models.EmailField(blank=True)
    verification_digest = models.CharField(max_length=64, null=True, editable=False, unique=True)
    verification_expires_at = models.DateTimeField(null=True, editable=False)
    last_requested_at = models.DateTimeField(null=True, editable=False)
    ownership_revision = models.PositiveBigIntegerField(default=0, editable=False)
    # Start of continuous verified email ownership, even through a replacement.
    verified_at = models.DateTimeField(null=True, editable=False)
    # Unlike verified_at, a successful replacement starts a new ownership period.
    ownership_started_at = models.DateTimeField(null=True, editable=False)
    reset_selector = models.UUIDField(null=True, unique=True, editable=False)
    reset_requested_at = models.DateTimeField(null=True, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower('verified_email'),
                condition=models.Q(verified_email__isnull=False),
                name='account_verified_email_ci_unique',
            ),
            models.CheckConstraint(
                check=models.Q(reset_selector__isnull=True) | models.Q(reset_requested_at__isnull=False),
                name='account_reset_selector_has_timestamp',
            ),
        ]

    def clear_pending_verification(self):
        self.pending_email = ''
        self.verification_digest = None
        self.verification_expires_at = None

    @classmethod
    def for_verified_email(cls, email):
        """Look up the current owner state for a verified address, if any."""
        return (
            cls.objects.select_related('user')
            .alias(normalized_email=Lower('verified_email'))
            .filter(verified_email__isnull=False, normalized_email=email.strip().lower())
            .first()
        )


class NotificationPreferences(models.Model):
    """Account email choices and reminder timezone, independent of address ownership."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notification_preferences',
    )
    resume_upload_confirmation_emails = models.BooleanField(default=True)
    application_reminder_emails = models.BooleanField(default=True)
    # Initial enablement is the account creation time. Only re-enabling advances it.
    application_reminder_emails_enabled_at = models.DateTimeField(editable=False)
    reminder_account_reactivated_at = models.DateTimeField(null=True, editable=False)

    class TimezoneSource(models.TextChoices):
        BROWSER = 'browser', 'Browser detected'
        MANUAL = 'manual', 'Manually selected'
        BROWSER_RESTORED = 'browser_restored', 'Browser timezone restored'
        FALLBACK = 'fallback', 'UTC fallback'

    timezone = models.CharField(max_length=100, blank=True, editable=False)
    timezone_source = models.CharField(max_length=16, choices=TimezoneSource.choices, blank=True, editable=False)
    timezone_revision = models.PositiveBigIntegerField(default=0, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=(
                    models.Q(timezone='', timezone_source='', timezone_revision=0)
                    | (models.Q(timezone_source__in=['browser', 'manual', 'browser_restored', 'fallback'],
                                timezone_revision__gt=0) & ~models.Q(timezone=''))
                ),
                name='api_account_timezone_state_valid',
            ),
        ]

    @classmethod
    def for_user(cls, user):
        preferences, _ = cls.objects.get_or_create(
            user=user, defaults={'application_reminder_emails_enabled_at': user.date_joined},
        )
        return preferences


class ReminderDeliveryActivation(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    activated_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(check=models.Q(id=1), name='api_reminder_activation_singleton'),
        ]


class ReminderDelivery(models.Model):
    class Status(models.TextChoices):
        CLAIMED = 'claimed', 'Claimed'
        RETRY = 'retry', 'Waiting for retry'
        ACCEPTED = 'accepted', 'Backend accepted'
        PERMANENT_FAILURE = 'permanent_failure', 'Permanent failure'
        EXHAUSTED = 'exhausted', 'Retries exhausted'
        UNCERTAIN = 'uncertain', 'Uncertain outcome'
        INVALIDATED = 'invalidated', 'Invalidated'
        EXPIRED = 'expired', 'Outside catch-up window'

    class Outcome(models.TextChoices):
        TEMPORARY = 'temporary', 'Confirmed temporary failure'
        PERMANENT = 'permanent', 'Confirmed permanent failure'
        AMBIGUOUS = 'ambiguous', 'Backend outcome unknown'
        ABANDONED = 'abandoned', 'Claim expired without a recorded outcome'

    reminder = models.ForeignKey(ApplicationReminder, on_delete=models.CASCADE, related_name='email_deliveries')
    schedule_revision = models.PositiveBigIntegerField()
    scheduled_at = models.DateTimeField()
    simulated = models.BooleanField(default=False)
    eligible_since = models.DateTimeField()
    ownership_revision = models.PositiveBigIntegerField()
    status = models.CharField(max_length=20, choices=Status.choices)
    attempt_count = models.PositiveSmallIntegerField()
    claim_id = models.UUIDField(null=True, editable=False)
    claimed_at = models.DateTimeField(null=True)
    claim_expires_at = models.DateTimeField(null=True)
    dispatch_started_at = models.DateTimeField(null=True)
    next_retry_at = models.DateTimeField(null=True)
    accepted_at = models.DateTimeField(null=True)
    failure_class = models.CharField(max_length=12, choices=Outcome.choices, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['reminder', 'schedule_revision', 'simulated'], name='api_reminder_delivery_identity',
            ),
            models.CheckConstraint(
                check=models.Q(attempt_count__range=(1, 4)), name='api_reminder_delivery_attempts',
            ),
            models.CheckConstraint(
                check=(
                    models.Q(status='claimed', claim_id__isnull=False, claim_expires_at__isnull=False)
                    | (~models.Q(status='claimed') & models.Q(claim_id__isnull=True, claim_expires_at__isnull=True))
                ),
                name='api_reminder_delivery_claim',
            ),
            models.CheckConstraint(
                check=(
                    models.Q(status='retry', next_retry_at__isnull=False, attempt_count__lt=4)
                    | (~models.Q(status='retry') & models.Q(next_retry_at__isnull=True))
                ),
                name='api_reminder_delivery_retry',
            ),
        ]
        indexes = [
            models.Index(
                fields=['simulated', 'next_retry_at', 'id'],
                condition=models.Q(status='retry'), name='api_reminder_retry_due_idx',
            ),
            models.Index(
                fields=['simulated', 'claim_expires_at', 'id'],
                condition=models.Q(status='claimed'), name='api_reminder_claim_exp_idx',
            ),
        ]


class EmailActionLimit(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    expires_at = models.DateTimeField(db_index=True)
    attempts = models.PositiveIntegerField(default=0)
