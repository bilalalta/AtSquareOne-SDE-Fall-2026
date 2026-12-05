from django.db import transaction
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import ApplicationReminder, NotificationPreferences
from .reminder_scheduling import (
    SCHEDULE_FIELDS,
    ReminderScheduleInput,
    Source,
    StrictSerializer,
    affected_schedules,
    calculate_schedule,
    canonical_timezone,
    initialize_legacy_schedules,
    locked_preferences,
    schedule_display,
    set_timezone,
    timezone_catalog,
    timezone_state,
    update_schedule,
)


POLICIES = ('preserve_absolute', 'preserve_local')


class InitializeTimezoneInput(StrictSerializer):
    timezone = serializers.CharField(max_length=100, allow_null=True, trim_whitespace=False)


class TimezoneTarget(StrictSerializer):
    timezone = serializers.CharField(max_length=100, trim_whitespace=False)
    source = serializers.ChoiceField(choices=[Source.MANUAL, Source.BROWSER_RESTORED], default=Source.MANUAL)

    def validate_timezone(self, value):
        return canonical_timezone(value)


class TimezoneChangeInput(TimezoneTarget):
    expected_revision = serializers.IntegerField(min_value=0)
    schedule_policy = serializers.ChoiceField(choices=POLICIES, required=False)


class TimezoneStateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.query_params:
            raise ValidationError({field: 'Unsupported field.' for field in request.query_params})
        return Response(timezone_state(NotificationPreferences.for_user(request.user)))


class TimezoneCatalogView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response({'timezones': timezone_catalog()})


class TimezoneInitializeView(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        serializer = InitializeTimezoneInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        candidate = serializer.validated_data['timezone']
        identifier = canonical_timezone(candidate) if candidate is not None else 'UTC'
        preferences = locked_preferences(request.user)
        if not preferences.timezone:
            source = Source.FALLBACK if candidate is None else Source.BROWSER
            set_timezone(preferences, identifier, source)
            if source == Source.BROWSER:
                initialize_legacy_schedules(preferences, timezone.now())
        return Response(timezone_state(preferences))


class ReminderSchedulePreviewView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = ReminderScheduleInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        preferences = NotificationPreferences.for_user(request.user)
        state = timezone_state(preferences)
        instant, adjustment = calculate_schedule(
            serializer.validated_data['due_date'],
            serializer.validated_data.get('due_time'),
            state['timezone'],
        )
        return Response({
            **schedule_display(instant, state['timezone'], adjustment),
            'timezone_state': state,
        })


def change_preview(preferences, identifier):
    state = timezone_state(preferences)
    result = {'current': state, 'timezone': identifier, 'affected_count': 0, 'example': None}
    if identifier == state['timezone']:
        return result
    schedules = affected_schedules(preferences, timezone.now())
    reminder = schedules.order_by('scheduled_email_at', 'pk').first()
    if reminder:
        result['affected_count'] = schedules.count()
        example = {
            'current': schedule_display(reminder.scheduled_email_at, state['timezone']),
            'preserve_absolute': schedule_display(reminder.scheduled_email_at, identifier),
            'preserve_local': None,
        }
        try:
            instant, adjustment = calculate_schedule(reminder.due_date, reminder.due_time, identifier)
            example['preserve_local'] = schedule_display(instant, identifier, adjustment)
        except ValidationError:
            pass
        result['example'] = example
    return result


class TimezoneChangePreviewView(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        serializer = TimezoneTarget(data=request.data)
        serializer.is_valid(raise_exception=True)
        preferences = locked_preferences(request.user)
        return Response(change_preview(preferences, serializer.validated_data['timezone']))


class TimezoneChangeView(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        serializer = TimezoneChangeInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        identifier = data['timezone']
        preferences = locked_preferences(request.user)
        initial = preferences.timezone_source in ('', Source.FALLBACK)
        adjustments = {'gap': 0, 'overlap': 0}
        if preferences.timezone == identifier and not initial:
            return Response({**timezone_state(preferences), 'adjustments': adjustments})
        if preferences.timezone_revision != data['expected_revision']:
            return Response(
                {'code': 'stale_timezone', 'detail': 'Your saved timezone changed. Review it and try again.',
                 'current': timezone_state(preferences)},
                status=status.HTTP_409_CONFLICT,
            )

        now = timezone.now()
        if identifier != (preferences.timezone or 'UTC'):
            schedules = affected_schedules(preferences, now)
            policy = data.get('schedule_policy')
            if policy is None and schedules.exists():
                return Response(
                    {'code': 'policy_required', 'detail': 'Review how to update your future reminder schedules.',
                     'preview': change_preview(preferences, identifier)},
                    status=status.HTTP_409_CONFLICT,
                )
            if policy == 'preserve_local':
                adjustments = recalculate_schedules(schedules, identifier, now)

        set_timezone(preferences, identifier, data['source'])
        if initial:
            initialize_legacy_schedules(preferences, now)
        return Response({**timezone_state(preferences), 'adjustments': adjustments})


def recalculate_schedules(schedules, identifier, now):
    adjustments = {'gap': 0, 'overlap': 0}
    overdue_error = {
        'schedule_policy': 'This would make a future reminder due now or in the past. Choose Keep scheduled times.',
    }
    batch = []
    earliest = None
    # Lock reminder rows only, so an archive or bulk enable operation can keep
    # its existing application-first lock order.
    reminders = schedules.select_for_update(of=('self',)).order_by('pk')
    for reminder in reminders.iterator(chunk_size=500):
        try:
            instant, adjustment = calculate_schedule(reminder.due_date, reminder.due_time, identifier)
        except ValidationError as exc:
            raise ValidationError({
                'schedule_policy': 'A reminder is outside the supported range in this timezone. Choose Keep scheduled times.',
            }) from exc
        if instant <= now:
            raise ValidationError(overdue_error)
        if earliest is None or instant < earliest:
            earliest = instant
        if adjustment:
            adjustments[adjustment] += 1
        update_schedule(reminder, identifier, instant, adjustment)
        batch.append(reminder)
        if len(batch) == 500:
            ApplicationReminder.objects.bulk_update(batch, SCHEDULE_FIELDS)
            batch.clear()
    if batch:
        ApplicationReminder.objects.bulk_update(batch, SCHEDULE_FIELDS)
    if earliest is not None and earliest <= timezone.now():
        raise ValidationError(overdue_error)
    return adjustments
