"""PostgreSQL reminder delivery claims and short, fenced state transitions."""

import logging
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q
from django.db.models.functions import Greatest
from django.template import TemplateDoesNotExist, TemplateSyntaxError
from django.utils import timezone

from .email_service import PermanentEmailDeliveryError, TemporaryEmailDeliveryError, send_application_reminder
from .models import ApplicationReminder, ReminderDelivery


logger = logging.getLogger(__name__)
Status = ReminderDelivery.Status
Outcome = ReminderDelivery.Outcome
CLAIM_LIFETIME = timedelta(minutes=2)
RETRY_DELAYS = tuple(timedelta(minutes=minutes) for minutes in (1, 5, 15))
BATCH_SIZE = 50

OWNER = 'application__owner__'
EMAIL = OWNER + 'account_email__'
PREFERENCES = OWNER + 'notification_preferences__'


@dataclass(frozen=True)
class DeliveryWindow:
    activated_at: datetime | None
    catchup: timedelta
    simulated: bool = False

    def __post_init__(self):
        if self.activated_at is None and not self.simulated:
            raise ValueError('Actual reminder delivery requires an activation cutoff.')

    def lower_bound(self, now):
        catchup_start = now - self.catchup
        return catchup_start if self.simulated else max(self.activated_at, catchup_start)


def eligible_schedules(window, now):
    return ApplicationReminder.objects.filter(
        enabled=True,
        scheduled_email_at__range=(window.lower_bound(now), now),
        **{
            OWNER + 'is_active': True,
            EMAIL + 'verified_email__isnull': False,
            EMAIL + 'verified_at__isnull': False,
            EMAIL + 'ownership_started_at__isnull': False,
            PREFERENCES + 'application_reminder_emails': True,
        },
    ).exclude(**{EMAIL + 'verified_email': ''}).annotate(
        current_ownership_revision=F(EMAIL + 'ownership_revision'),
        eligible_since=Greatest(
            'email_enabled_since', 'email_schedule_set_at',
            EMAIL + 'verified_at', EMAIL + 'ownership_started_at',
            PREFERENCES + 'application_reminder_emails_enabled_at',
            PREFERENCES + 'reminder_account_reactivated_at',
        ),
        recipient=F(EMAIL + 'verified_email'),
        account_timezone=F(PREFERENCES + 'timezone'),
    ).filter(scheduled_email_at__gte=F('eligible_since'))


def _initial_candidates(window, now):
    deliveries = ReminderDelivery.objects.filter(
        simulated=window.simulated, reminder_id=OuterRef('pk'), schedule_revision=OuterRef('schedule_revision'),
    )
    return eligible_schedules(window, now).filter(~Exists(deliveries)).order_by('scheduled_email_at', 'pk')


def _retry_candidates(window, now):
    eligible = eligible_schedules(window, now).filter(
        pk=OuterRef('reminder_id'), schedule_revision=OuterRef('schedule_revision'),
        scheduled_email_at=OuterRef('scheduled_at'), eligible_since=OuterRef('eligible_since'),
        current_ownership_revision=OuterRef('ownership_revision'),
    )
    return ReminderDelivery.objects.filter(simulated=window.simulated, status=Status.RETRY).filter(
        Q(next_retry_at__lte=now) | ~Exists(eligible),
    ).order_by('next_retry_at', 'pk')


def _lock_reminder(reminder_id, *, skip_locked=False):
    return ApplicationReminder.objects.filter(pk=reminder_id).select_for_update(skip_locked=skip_locked).first()


def _matching_schedule(delivery, window, now):
    return eligible_schedules(window, now).filter(
        pk=delivery.reminder_id, schedule_revision=delivery.schedule_revision, scheduled_email_at=delivery.scheduled_at,
        eligible_since=delivery.eligible_since, current_ownership_revision=delivery.ownership_revision,
    ).select_related('application').first()


def _claim_fields(now):
    return {
        'status': Status.CLAIMED,
        'claim_id': uuid.uuid4(),
        'claimed_at': now,
        'claim_expires_at': now + CLAIM_LIFETIME,
        'dispatch_started_at': None,
        'next_retry_at': None,
    }


@transaction.atomic(durable=True)
def claim_initial(reminder_id, window):
    if _lock_reminder(reminder_id, skip_locked=True) is None:
        return None
    now = timezone.now()
    reminder = eligible_schedules(window, now).filter(pk=reminder_id).first()
    if reminder is None:
        return None
    # The reminder lock serializes workers. get_or_create also handles a
    # uniqueness conflict without leaving the outer transaction broken.
    delivery, created = ReminderDelivery.objects.get_or_create(
        reminder_id=reminder_id, schedule_revision=reminder.schedule_revision, simulated=window.simulated,
        defaults={
            **_claim_fields(now), 'attempt_count': 1,
            'scheduled_at': reminder.scheduled_email_at, 'eligible_since': reminder.eligible_since,
            'ownership_revision': reminder.current_ownership_revision,
        },
    )
    return delivery if created else None


def _unavailable_status(delivery, window, now):
    return Status.EXPIRED if delivery.scheduled_at < window.lower_bound(now) else Status.INVALIDATED


def _clear_claim(status, now):
    return {
        'status': status, 'claim_id': None, 'claim_expires_at': None,
        'next_retry_at': None, 'updated_at': now,
    }


@transaction.atomic(durable=True)
def claim_retry(delivery_id, reminder_id, window):
    if _lock_reminder(reminder_id, skip_locked=True) is None:
        return None, None
    delivery = ReminderDelivery.objects.select_for_update().filter(
        pk=delivery_id, reminder_id=reminder_id, simulated=window.simulated, status=Status.RETRY,
    ).first()
    if delivery is None:
        return None, None
    now = timezone.now()
    if _matching_schedule(delivery, window, now) is None:
        status = _unavailable_status(delivery, window, now)
        ReminderDelivery.objects.filter(pk=delivery_id).update(**_clear_claim(status, now))
        return None, status
    if delivery.next_retry_at > now:
        return None, None

    fields = {**_claim_fields(now), 'attempt_count': delivery.attempt_count + 1}
    for name, value in fields.items():
        setattr(delivery, name, value)
    delivery.save(update_fields=[*fields, 'updated_at'])
    return delivery, None


def _owned_claim(delivery, now):
    return ReminderDelivery.objects.filter(
        pk=delivery.pk, claim_id=delivery.claim_id, status=Status.CLAIMED, claim_expires_at__gt=now,
    )


@transaction.atomic(durable=True)
def prepare_dispatch(delivery, window):
    # Follow the lifecycle's reminder-before-ledger lock order. Account email
    # and preferences are read together in a fresh snapshot after these locks.
    if _lock_reminder(delivery.reminder_id) is None:
        return None, None
    claim = _owned_claim(delivery, timezone.now()).filter(dispatch_started_at__isnull=True)
    if not claim.select_for_update().first():
        return None, None

    now = timezone.now()
    reminder = _matching_schedule(delivery, window, now)
    checked_at = timezone.now()
    if reminder is None:
        status = _unavailable_status(delivery, window, checked_at)
        changed = claim.filter(claim_expires_at__gt=checked_at).update(**_clear_claim(status, checked_at))
        return None, status if changed else None
    changed = claim.filter(claim_expires_at__gt=checked_at).update(
        dispatch_started_at=checked_at, updated_at=checked_at,
    )
    return (reminder if changed else None), None


@transaction.atomic(durable=True)
def finalize(delivery, window, status, failure_class=''):
    # Only a confirmed temporary failure may lead to another claim. Recheck
    # eligibility before scheduling a retry, including changes during dispatch.
    now = timezone.now()
    if status == Status.RETRY:
        reminder = _lock_reminder(delivery.reminder_id)
        checked_at = timezone.now()
        if reminder is None or _matching_schedule(delivery, window, checked_at) is None:
            status = _unavailable_status(delivery, window, checked_at)
        elif delivery.attempt_count > len(RETRY_DELAYS):
            status = Status.EXHAUSTED
    fields = {**_clear_claim(status, timezone.now()), 'failure_class': failure_class}
    if status == Status.RETRY:
        fields['next_retry_at'] = now + RETRY_DELAYS[delivery.attempt_count - 1]
    if status == Status.ACCEPTED:
        fields['accepted_at'] = now
    changed = _owned_claim(delivery, timezone.now()).filter(dispatch_started_at__isnull=False).update(**fields)
    if not changed:
        logger.warning('Reminder result could not finalize its claim delivery=%s', delivery.pk)
    return status if changed else None


@transaction.atomic(durable=True)
def recover_abandoned(window, batch_size):
    now = timezone.now()
    expired = ReminderDelivery.objects.select_for_update(skip_locked=True).filter(
        simulated=window.simulated, status=Status.CLAIMED, claim_expires_at__lte=now,
    ).order_by('claim_expires_at', 'pk')
    ids = list(expired.values_list('pk', flat=True)[:batch_size])
    ReminderDelivery.objects.filter(pk__in=ids).update(
        **_clear_claim(Status.UNCERTAIN, now), failure_class=Outcome.ABANDONED,
    )
    return ids


def dispatch(delivery, window):
    reminder, status = prepare_dispatch(delivery, window)
    if reminder is None or timezone.now() >= delivery.claim_expires_at:
        return status

    # The transaction above has committed. A lifecycle change can still occur
    # between validation and provider acceptance, which cannot be rolled back.
    try:
        local = delivery.scheduled_at.astimezone(ZoneInfo(reminder.account_timezone or 'UTC'))
        send_application_reminder(
            reminder.recipient,
            job_title=reminder.application.job_title,
            company=reminder.application.company,
            reminder=reminder.title,
            due=local.strftime('%b %d, %Y at %I:%M %p %Z (UTC%z)'),
        )
    except TemporaryEmailDeliveryError:
        return finalize(delivery, window, Status.RETRY, Outcome.TEMPORARY)
    except (PermanentEmailDeliveryError, ImproperlyConfigured, ValidationError,
            TemplateDoesNotExist, TemplateSyntaxError, ZoneInfoNotFoundError):
        return finalize(delivery, window, Status.PERMANENT_FAILURE, Outcome.PERMANENT)
    except Exception:
        # Backend exceptions may contain addresses or message contents.
        return finalize(delivery, window, Status.UNCERTAIN, Outcome.AMBIGUOUS)
    return finalize(delivery, window, Status.ACCEPTED)


def process_cycle(window, *, stopping=lambda: False, batch_size=BATCH_SIZE):
    counts = Counter()

    def record(delivery_id, status):
        if status is None:
            return
        counts[status] += 1
        if status != Status.ACCEPTED:
            logger.log(
                logging.WARNING if status == Status.UNCERTAIN else logging.INFO,
                'Reminder outcome delivery=%s status=%s simulated=%s', delivery_id, status, window.simulated,
            )

    if stopping():
        return counts
    for delivery_id in recover_abandoned(window, batch_size):
        record(delivery_id, Status.UNCERTAIN)

    now = timezone.now()
    retries = _retry_candidates(window, now).values_list('pk', 'reminder_id')[:batch_size]
    for delivery_id, reminder_id in list(retries):
        if stopping():
            return counts
        delivery, status = claim_retry(delivery_id, reminder_id, window)
        record(delivery_id, dispatch(delivery, window) if delivery else status)

    initial = _initial_candidates(window, timezone.now()).values_list('pk', flat=True)[:batch_size]
    for reminder_id in list(initial):
        if stopping():
            break
        delivery = claim_initial(reminder_id, window)
        if delivery:
            record(delivery.pk, dispatch(delivery, window))
    return counts
