from collections import Counter
from datetime import datetime, time, timedelta

from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import serializers

from .models import Application


PRESET_DAYS = {'last_7': 7, 'last_30': 30, 'last_90': 90, 'last_365': 365}
MAX_CUSTOM_DAYS = 3660
MAX_YEARLY_BUCKETS = 120
TOP_CATEGORY_LIMIT = 10
TEXT_CHARTS = {
    'location_distribution': 'location',
    'job_title_distribution': 'job_title',
    'company_distribution': 'company',
}


class AnalyticsFilterSerializer(serializers.Serializer):
    status = serializers.ListField(
        child=serializers.ChoiceField(choices=Application.Status.choices),
        default=Application.Status.values,
    )
    archive_state = serializers.ChoiceField(
        choices=('all', 'active', 'archived'), default='all',
    )
    date_range = serializers.ChoiceField(
        choices=('all_time', *PRESET_DAYS, 'custom'), default='all_time',
    )
    start_date = serializers.DateField(required=False)
    end_date = serializers.DateField(required=False)

    def validate(self, attrs):
        start = attrs.get('start_date')
        end = attrs.get('end_date')
        if attrs['date_range'] == 'custom':
            missing = {
                field: 'This field is required for a custom date range.'
                for field in ('start_date', 'end_date') if field not in attrs
            }
            if missing:
                raise serializers.ValidationError(missing)
            if start > end:
                raise serializers.ValidationError({
                    'end_date': 'End date must be on or after start date.',
                })
            if (end - start).days >= MAX_CUSTOM_DAYS:
                raise serializers.ValidationError({
                    'end_date': f'Choose a date range of {MAX_CUSTOM_DAYS:,} days or fewer.',
                })
        elif start is not None or end is not None:
            raise serializers.ValidationError({
                'date_range': 'Use custom when supplying start_date or end_date.',
            })
        return attrs


def parse_filters(query_params):
    serializer = AnalyticsFilterSerializer()
    data = {}
    errors = {}
    for field, values in query_params.lists():
        if field == 'format':  # DRF renderer selection
            continue
        if field not in serializer.fields:
            errors[field] = 'Unsupported analytics filter.'
        elif field == 'status':
            data[field] = [] if values == [''] else values
        elif len(values) == 1:
            data[field] = values[0]
        else:
            errors[field] = 'Provide this filter only once.'
    if errors:
        raise serializers.ValidationError(errors)

    serializer = AnalyticsFilterSerializer(data=data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def category(key, label, count):
    return {'key': key, 'label': label, 'count': count}


def choice_distribution(choices, counts, *, include_unspecified=False):
    distribution = [category(key, label, counts[key]) for key, label in choices]
    if include_unspecified:
        specified_count = sum(item['count'] for item in distribution)
        distribution.append(category(
            'unspecified', 'Unspecified', sum(counts.values()) - specified_count,
        ))
    return distribution


def text_distribution(counts, labels):
    keys = sorted(counts, key=lambda key: (-counts[key], key))
    distribution = [
        category(f'value:{key}' if key else 'unspecified', labels[key], counts[key])
        for key in keys[:TOP_CATEGORY_LIMIT]
    ]
    if len(keys) > TOP_CATEGORY_LIMIT:
        distribution.append(category(
            'other', 'Other', sum(counts[key] for key in keys[TOP_CATEGORY_LIMIT:]),
        ))
    return distribution


def general_analytics(queryset):
    text_counts = {field: Counter() for field in TEXT_CHARTS.values()}
    text_labels = {field: {'': 'Unspecified'} for field in TEXT_CHARTS.values()}
    statuses = Counter()
    arrangements = Counter()
    employment_types = Counter()
    total = archived = 0

    groups = queryset.values(
        'status', 'work_arrangement', 'employment_type', *TEXT_CHARTS.values(),
    ).annotate(
        count=Count('pk'),
        archived_count=Count('pk', filter=Q(archived_at__isnull=False)),
    )
    for row in groups.iterator():
        count = row['count']
        total += count
        archived += row['archived_count']
        statuses[row['status']] += count
        arrangements[row['work_arrangement'].strip().casefold()] += count
        employment_types[row['employment_type'].strip().casefold()] += count
        for field in TEXT_CHARTS.values():
            label = ' '.join(row[field].split())
            key = label.casefold()
            text_counts[field][key] += count
            if key:
                # Choose a stable spelling regardless of SQL row order.
                labels = text_labels[field]
                labels[key] = min(label, labels.get(key, label))

    summary = {'total_tracked': total, 'active': total - archived, 'archived': archived}
    charts = {
        'status_distribution': choice_distribution(Application.Status.choices, statuses),
        'work_arrangement_distribution': choice_distribution(
            Application.WorkArrangement.choices, arrangements, include_unspecified=True,
        ),
        'employment_type_distribution': choice_distribution(
            Application.EmploymentType.choices, employment_types, include_unspecified=True,
        ),
    }
    for chart, field in TEXT_CHARTS.items():
        charts[chart] = text_distribution(text_counts[field], text_labels[field])
    return summary, charts


def bucket_start(day, granularity):
    if granularity == 'weekly':
        return day - timedelta(days=day.weekday())
    if granularity == 'monthly':
        return day.replace(day=1)
    if granularity == 'yearly':
        return day.replace(month=1, day=1)
    if granularity == 'centennial':
        return day.replace(year=((day.year - 1) // 100) * 100 + 1, month=1, day=1)
    return day


def next_bucket(day, granularity):
    if granularity == 'monthly':
        # From the first of a month, 31 days always reaches the next month.
        return (day + timedelta(days=31)).replace(day=1)
    if granularity == 'yearly':
        return day.replace(year=day.year + 1)
    if granularity == 'centennial':
        return day.replace(year=day.year + 100)
    return day + timedelta(days=7 if granularity == 'weekly' else 1)


def applications_over_time(queryset, start, end):
    dated = queryset.filter(applied_date__isnull=False)
    if start is not None:
        dated = dated.filter(applied_date__range=(start, end))
    daily_counts = dict(
        dated.values('applied_date').annotate(count=Count('pk'))
        .order_by('applied_date').values_list('applied_date', 'count')
    )
    if start is None:
        if not daily_counts:
            return [], {'start_date': None, 'end_date': None, 'granularity': None}
        start = next(iter(daily_counts))
        end = next(reversed(daily_counts))

    days = (end - start).days + 1
    if days <= 30:
        granularity = 'daily'
    elif days <= 90:
        granularity = 'weekly'
    elif days <= MAX_CUSTOM_DAYS:
        granularity = 'monthly'
    elif end.year - start.year < MAX_YEARLY_BUCKETS:
        granularity = 'yearly'
    else:
        granularity = 'centennial'
    counts = Counter()
    for day, count in daily_counts.items():
        counts[bucket_start(day, granularity)] += count

    buckets = []
    day = bucket_start(start, granularity)
    last_bucket = bucket_start(end, granularity)
    while day < last_bucket:
        buckets.append({'bucket_start': day, 'count': counts[day]})
        day = next_bucket(day, granularity)
    buckets.append({'bucket_start': last_bucket, 'count': counts[last_bucket]})
    return buckets, {'start_date': start, 'end_date': end, 'granularity': granularity}


def application_analytics(queryset, filters):
    owner_queryset = queryset
    date_range = filters['date_range']
    statuses = set(filters['status'])
    selected_statuses = [status for status in Application.Status.values if status in statuses]
    archive_state = filters['archive_state']
    queryset = queryset.order_by().filter(status__in=selected_statuses)
    if archive_state != 'all':
        queryset = queryset.filter(archived_at__isnull=archive_state == 'active')

    calendar_timezone = timezone.get_default_timezone()
    start = filters.get('start_date')
    end = filters.get('end_date')
    if date_range in PRESET_DAYS:
        end = timezone.localdate(timezone=calendar_timezone)
        start = end - timedelta(days=PRESET_DAYS[date_range] - 1)

    general_queryset = queryset
    if start is not None:
        general_queryset = queryset.filter(created_at__range=(
            datetime.combine(start, time.min, calendar_timezone),
            datetime.combine(end, time.max, calendar_timezone),
        ))
    summary, charts = general_analytics(general_queryset)
    charts['applications_over_time'], time_series = applications_over_time(queryset, start, end)
    has_applications = summary['total_tracked'] > 0
    has_filters = (
        archive_state != 'all' or start is not None
        or len(selected_statuses) != len(Application.Status.values)
    )
    if not has_applications and has_filters:
        has_applications = owner_queryset.exists()
    return {
        'summary': summary,
        'charts': charts,
        'metadata': {
            'has_applications': has_applications,
            'filters': {'status': selected_statuses, 'archive_state': archive_state},
            'date_range': {'preset': date_range, 'start_date': start, 'end_date': end},
            'date_semantics': {
                'general': 'created_at',
                'time_series': 'applied_date',
                'timezone': str(calendar_timezone),
                'inclusive': True,
                'week_starts_on': 'monday',
            },
            'time_series': time_series,
        },
    }
