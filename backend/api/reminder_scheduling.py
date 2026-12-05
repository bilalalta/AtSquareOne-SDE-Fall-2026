from datetime import UTC, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import TZPATH, ZoneInfo, ZoneInfoNotFoundError, available_timezones

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from rest_framework import serializers

from .models import ApplicationReminder, NotificationPreferences, ReminderDelivery


DEFAULT_EMAIL_TIME = time(9)
FIRST_SCHEDULE = datetime.min.replace(tzinfo=UTC) + timedelta(days=1)
LAST_SCHEDULE = datetime.max.replace(tzinfo=UTC) - timedelta(days=1)
SCHEDULE_FIELDS = ['scheduled_email_at', 'schedule_timezone', 'schedule_adjustment', 'schedule_revision']
Source = NotificationPreferences.TimezoneSource


@lru_cache(maxsize=1)
def timezone_aliases():
    # Slim system databases may ship the IANA link definitions without the alias files.
    for directory in TZPATH:
        try:
            with (Path(directory) / 'tzdata.zi').open() as database:
                return {
                    alias: target
                    for _, target, alias in (line.split() for line in database if line.startswith('L '))
                }
        except FileNotFoundError:
            continue
    return {}


@lru_cache(maxsize=1)
def installed_timezones():
    return (available_timezones() - {'localtime', 'posixrules'}) | {'UTC'}


def canonical_timezone(identifier):
    aliases = timezone_aliases()
    if identifier not in installed_timezones() and identifier not in aliases:
        raise serializers.ValidationError({'timezone': 'Choose a supported IANA timezone.'})

    while identifier in aliases:
        identifier = aliases[identifier]
    if identifier == 'Etc/UTC':
        identifier = 'UTC'

    try:
        ZoneInfo(identifier)
    except ZoneInfoNotFoundError as exc:
        raise serializers.ValidationError({'timezone': 'Choose a supported IANA timezone.'}) from exc
    return identifier


@lru_cache(maxsize=1)
def timezone_catalog():
    return sorted({canonical_timezone(identifier) for identifier in installed_timezones()})


class StrictSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, dict):
            unknown = data.keys() - self.fields.keys()
            if unknown:
                raise serializers.ValidationError({field: 'Unsupported field.' for field in sorted(unknown)})
        return super().to_internal_value(data)


class ReminderScheduleInput(StrictSerializer):
    due_date = serializers.DateField()
    due_time = serializers.TimeField(required=False, allow_null=True)


def calculate_schedule(due_date, due_time, identifier):
    local = datetime.combine(due_date, due_time or DEFAULT_EMAIL_TIME)
    zone = ZoneInfo(identifier)
    try:
        candidates = sorted({
            local.replace(tzinfo=zone, fold=fold).astimezone(UTC)
            for fold in (0, 1)
        })
        round_trips = [(instant, instant.astimezone(zone).replace(tzinfo=None)) for instant in candidates]
    except OverflowError as exc:
        raise serializers.ValidationError({'due_date': 'This date is outside the supported scheduling range.'}) from exc

    valid = [instant for instant, wall_time in round_trips if wall_time == local]
    if valid:
        result = valid[0]
        adjustment = 'overlap' if len(valid) > 1 else ''
    else:
        # For a gap, the forward round trip advances by the actual transition size.
        result = min(instant for instant, wall_time in round_trips if wall_time > local)
        adjustment = 'gap'
    # Any supported display timezone must remain representable after a timezone change.
    if not FIRST_SCHEDULE <= result <= LAST_SCHEDULE:
        raise serializers.ValidationError({'due_date': 'This date is outside the supported scheduling range.'})
    return result, adjustment


def schedule_display(instant, identifier, adjustment=''):
    local = instant.astimezone(ZoneInfo(identifier))
    return {
        'scheduled_email_at': instant.astimezone(UTC).isoformat(),
        'local_at': local.isoformat(),
        'timezone': identifier,
        'abbreviation': local.tzname(),
        'adjustment': adjustment,
    }


def locked_preferences(user):
    preferences = NotificationPreferences.for_user(user)
    return NotificationPreferences.objects.select_for_update().get(pk=preferences.pk)


def timezone_state(preferences):
    return {
        'timezone': preferences.timezone or 'UTC',
        'source': preferences.timezone_source or None,
        'initialized': bool(preferences.timezone),
        'revision': preferences.timezone_revision,
    }


def set_timezone(preferences, identifier, source):
    preferences.timezone = identifier
    preferences.timezone_source = source
    preferences.timezone_revision += 1
    preferences.save(update_fields=['timezone', 'timezone_source', 'timezone_revision'])


def update_schedule(reminder, identifier, instant, adjustment):
    reminder.scheduled_email_at = instant
    reminder.schedule_timezone = identifier
    reminder.schedule_adjustment = adjustment
    reminder.schedule_revision += 1


def initialize_legacy_schedules(preferences, now):
    # No historical timezone was recorded. Only future local times in the first
    # reliable timezone qualify. Overdue rows remain in-app reminders.
    identifier = preferences.timezone
    legacy = ApplicationReminder.objects.filter(
        application__owner_id=preferences.user_id,
        schedule_revision=0,
        due_date__gte=now.astimezone(ZoneInfo(identifier)).date(),
    ).order_by('pk')
    batch = []
    for reminder in legacy.iterator(chunk_size=500):
        try:
            instant, adjustment = calculate_schedule(reminder.due_date, reminder.due_time, identifier)
        except serializers.ValidationError:
            continue
        if instant > now:
            update_schedule(reminder, identifier, instant, adjustment)
            batch.append(reminder)
            if len(batch) == 500:
                ApplicationReminder.objects.bulk_update(batch, SCHEDULE_FIELDS)
                batch.clear()
    if batch:
        ApplicationReminder.objects.bulk_update(batch, SCHEDULE_FIELDS)


def reminder_save_schedule(serializer, preferences):
    current = serializer.instance
    fields = serializer.validated_data
    due_date = fields.get('due_date', current.due_date if current else None)
    due_time = fields.get('due_time', current.due_time if current else None)
    explicit = fields.pop('reschedule', False)
    if current and not explicit and (due_date, due_time) == (current.due_date, current.due_time):
        return {}

    if not preferences.timezone:
        set_timezone(preferences, 'UTC', Source.FALLBACK)
    instant, adjustment = calculate_schedule(due_date, due_time, preferences.timezone)
    return {
        'scheduled_email_at': instant,
        'email_schedule_set_at': timezone.now(),
        'schedule_timezone': preferences.timezone,
        'schedule_adjustment': adjustment,
        'schedule_revision': current.schedule_revision + 1 if current else 1,
    }


def affected_schedules(preferences, now):
    # An active or terminal delivery owns its schedule identity. Only explicit
    # editing can replace it. Simulation never affects real application behavior.
    deliveries = ReminderDelivery.objects.filter(
        reminder_id=OuterRef('pk'), schedule_revision=OuterRef('schedule_revision'), simulated=False,
    )
    return ApplicationReminder.objects.filter(
        application__owner_id=preferences.user_id, scheduled_email_at__gt=now,
    ).filter(~Exists(deliveries))


def invalidate_replaced_schedule(reminder):
    # A dispatch that crossed the final check may already have reached the
    # backend. Keep its claim fenced so a known outcome can still be recorded.
    status = ReminderDelivery.Status
    reminder.email_deliveries.exclude(schedule_revision=reminder.schedule_revision).filter(
        Q(status=status.RETRY) | Q(status=status.CLAIMED, dispatch_started_at__isnull=True),
    ).update(
        status=status.INVALIDATED, claim_id=None, claim_expires_at=None,
        next_retry_at=None, updated_at=timezone.now(),
    )


def set_application_reminders_enabled(application, enabled):
    # The caller holds the application and preferences locks. The same flag
    # represents individual, bulk and archive-related reminder eligibility.
    now = timezone.now()
    fields = {'enabled': enabled, 'updated_at': now}
    if enabled:
        fields['email_enabled_since'] = now
    return application.reminders.exclude(enabled=enabled).update(**fields)
