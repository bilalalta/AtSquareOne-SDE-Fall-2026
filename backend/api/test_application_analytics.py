from datetime import date, datetime, time, timedelta, timezone
from unittest.mock import patch

from django.contrib.auth.models import User
from django.urls import reverse
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import AccessToken

from .application_analytics import MAX_CUSTOM_DAYS
from .models import Application, Job


class ApplicationAnalyticsTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(username='analytics_owner')
        cls.other_owner = User.objects.create_user(username='analytics_other_owner')

    def setUp(self):
        self.url = reverse('application-analytics')
        self.client.force_authenticate(user=self.owner)

    def create_application(self, *, created_at=None, **overrides):
        application = Application.objects.create(**{
            'owner': self.owner,
            'source': Application.Source.MANUAL,
            'job_title': 'Platform Engineer',
            'company': 'Example Studio',
            **overrides,
        })
        if created_at is not None:
            Application.objects.filter(pk=application.pk).update(created_at=created_at)
        return application

    def analytics(self, **filters):
        response = self.client.get(self.url, filters)
        self.assertEqual(response.status_code, 200, response.data)
        return response.json()

    def assert_summary(self, data, *, active, archived):
        self.assertEqual(data['summary'], {
            'total_tracked': active + archived, 'active': active, 'archived': archived,
        })

    def test_custom_range_accepts_limit_and_rejects_extra_day_before_aggregation(self):
        start = date(2016, 1, 1)
        end = start + timedelta(days=MAX_CUSTOM_DAYS - 1)
        data = self.analytics(date_range='custom', start_date=start, end_date=end)
        self.assertLessEqual(len(data['charts']['applications_over_time']), 122)
        with self.assertNumQueries(0):
            response = self.client.get(self.url, {
                'date_range': 'custom', 'start_date': start, 'end_date': end + timedelta(days=1),
            })
        self.assertEqual(response.status_code, 400)
        self.assertIn('3,660 days', str(response.data['end_date']))

    def test_all_time_keeps_extreme_dates_without_generating_empty_months(self):
        self.create_application(applied_date=date.min)
        self.create_application(applied_date=date.max)
        data = self.analytics()
        self.assert_summary(data, active=2, archived=0)
        self.assertEqual(data['metadata']['time_series']['granularity'], 'centennial')
        buckets = data['charts']['applications_over_time']
        self.assertEqual(len(buckets), 100)
        self.assertEqual(sum(item['count'] for item in buckets), 2)
        self.assertEqual(buckets[0], {'bucket_start': '0001-01-01', 'count': 1})
        self.assertEqual(buckets[-1], {'bucket_start': '9901-01-01', 'count': 1})

    def test_jwt_authentication_and_owner_isolation_include_both_sources(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(self.url).status_code, 401)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {AccessToken.for_user(self.owner)}')

        self.create_application(applied_date=date(2026, 11, 9))
        self.create_application(
            owner=self.other_owner, job_title='Private Role', company='Private Co',
            location='Private City', applied_date=date(2026, 11, 10),
        )
        job = Job.objects.create(
            title='Product Designer', company='SquareOne Employer', location='Pittsburgh',
            description='Design accessible tools.',
        )
        response = self.client.post(
            reverse('application-list'), {'job': job.pk, 'status': 'applied'}, format='json',
        )
        self.assertEqual(response.status_code, 201, response.data)
        Job.objects.filter(pk=job.pk).update(
            deleted_at=datetime(2026, 11, 10, tzinfo=timezone.utc), title='Changed listing',
        )

        for unavailable in ('soft-deleted', 'removed'):
            with self.subTest(unavailable=unavailable):
                data = self.analytics()
                self.assert_summary(data, active=2, archived=0)
                self.assertEqual(
                    {item['label'] for item in data['charts']['job_title_distribution']},
                    {'Platform Engineer', 'Product Designer'},
                )
                self.assertEqual(
                    {item['label'] for item in data['charts']['company_distribution']},
                    {'Example Studio', 'SquareOne Employer'},
                )
                self.assertEqual(data['charts']['location_distribution'], [
                    {'key': 'unspecified', 'label': 'Unspecified', 'count': 2},
                ])
                self.assertEqual(data['charts']['applications_over_time'], [
                    {'bucket_start': '2026-11-09', 'count': 1},
                ])
            if unavailable == 'soft-deleted':
                job.delete()

    def test_default_filters_use_all_statuses_and_archival_states_in_two_queries(self):
        now = datetime(2026, 11, 9, tzinfo=timezone.utc)
        for index, status in enumerate(Application.Status.values):
            self.create_application(
                status=status, archived_at=now if index % 2 else None,
                applied_date=now.date(),
            )

        with self.assertNumQueries(2):
            data = self.analytics()
        self.assert_summary(data, active=4, archived=4)
        self.assertEqual(data['metadata']['filters'], {
            'status': Application.Status.values, 'archive_state': 'all',
        })
        self.assertEqual(data['metadata']['date_range'], {
            'preset': 'all_time', 'start_date': None, 'end_date': None,
        })
        self.assertEqual(data['charts']['status_distribution'], [
            {'key': value, 'label': label, 'count': 1}
            for value, label in Application.Status.choices
        ])

    def test_status_and_archive_filters_apply_to_both_analytics_queries(self):
        now = datetime(2026, 11, 9, tzinfo=timezone.utc)
        for status in ('applied', 'offered', 'rejected'):
            self.create_application(status=status, applied_date=now.date(), created_at=now)
            self.create_application(
                status=status, applied_date=now.date(), created_at=now, archived_at=now,
            )
        self.create_application(status='applied', created_at=now - timedelta(days=1))
        for archive_state, active, archived in [('active', 2, 0), ('archived', 0, 2)]:
            with self.subTest(archive_state=archive_state):
                data = self.analytics(
                    status=['offered', 'applied', 'applied'], archive_state=archive_state,
                    date_range='custom', start_date='2026-11-09', end_date='2026-11-09',
                )
                self.assert_summary(data, active=active, archived=archived)
                self.assertEqual(data['metadata']['filters']['status'], ['applied', 'offered'])
                self.assertEqual(data['charts']['applications_over_time'], [
                    {'bucket_start': '2026-11-09', 'count': active + archived},
                ])
                unbounded = self.analytics(status=['offered', 'applied'], archive_state=archive_state)
                self.assert_summary(unbounded, active=3 if active else 0, archived=archived)
                self.assertEqual(
                    [item['key'] for item in unbounded['charts']['status_distribution'] if item['count']],
                    ['applied', 'offered'],
                )

    def test_empty_account_empty_status_and_no_matching_status(self):
        self.create_application(owner=self.other_owner)
        empty_account = self.analytics()
        filtered_empty_account = self.analytics(status='')
        self.create_application(status='saved', applied_date=date(2026, 11, 9))
        no_statuses = self.analytics(status='')
        unmatched = self.analytics(status='closed')
        self.assertEqual(no_statuses['metadata']['filters']['status'], [])
        self.assertFalse(empty_account['metadata']['has_applications'])
        self.assertFalse(filtered_empty_account['metadata']['has_applications'])
        self.assertTrue(no_statuses['metadata']['has_applications'])
        self.assertTrue(unmatched['metadata']['has_applications'])
        for data in (empty_account, no_statuses, unmatched):
            self.assert_summary(data, active=0, archived=0)
            self.assertEqual(data['charts']['location_distribution'], [])
            self.assertEqual(data['charts']['applications_over_time'], [])
            self.assertEqual(data['metadata']['time_series'], {
                'start_date': None, 'end_date': None, 'granularity': None,
            })
            self.assertEqual(len(data['charts']['status_distribution']), 8)
            for distribution in data['charts'].values():
                self.assertTrue(all(item['count'] == 0 for item in distribution))

    def test_invalid_filters_return_field_errors(self):
        cases = [
            ('status=applied&status=archived', 'status'),
            ('status=&status=saved', 'status'),
            ('archive_state=hidden', 'archive_state'),
            ('archive_state=active&archive_state=archived', 'archive_state'),
            ('date_range=last_14', 'date_range'),
            ('date_range=custom&start_date=2026-02-30&end_date=2026-03-01', 'start_date'),
            ('date_range=custom&start_date=2026-02-01&end_date=tomorrow', 'end_date'),
            ('date_range=custom&start_date=2026-02-01', 'end_date'),
            ('date_range=custom&start_date=2026-03-01&end_date=2026-02-01', 'end_date'),
            ('start_date=2026-02-01', 'date_range'),
            (f'owner={self.other_owner.pk}', 'owner'),
        ]
        for query, field in cases:
            with self.subTest(query=query):
                response = self.client.get(f'{self.url}?{query}')
                self.assertEqual(response.status_code, 400, response.data)
                self.assertIn(field, response.json())

    def test_distributions_normalize_text_and_keep_missing_categories(self):
        for title, company, location in [
            ('Software Engineer', 'Example Corp', 'New York'),
            ('software engineer', 'example corp', 'new york'),
            ('  Software\t  Engineer ', ' Example   Corp ', '  New\nYork '),
        ]:
            self.create_application(
                job_title=title, company=company, location=location,
                work_arrangement='remote', employment_type='full_time',
            )
        self.create_application(job_title=' ', company='', location='\t')
        self.create_application(
            job_title='Unspecified', work_arrangement='hybrid', employment_type='part_time',
        )
        self.create_application(work_arrangement='on_site', employment_type='internship')
        self.create_application(work_arrangement='on_site', employment_type='contract')
        data = self.analytics()
        charts = data['charts']
        for chart, label in [
            ('job_title_distribution', 'Software Engineer'),
            ('company_distribution', 'Example Corp'),
            ('location_distribution', 'New York'),
        ]:
            with self.subTest(chart=chart):
                self.assertIn({'key': f'value:{label.casefold()}', 'label': label, 'count': 3}, charts[chart])
                self.assertEqual(sum(item['count'] for item in charts[chart]), 7)
        titles = {item['key']: item['count'] for item in charts['job_title_distribution']}
        self.assertEqual(titles['unspecified'], 1)
        self.assertEqual(titles['value:unspecified'], 1)
        self.assertEqual(
            [(item['key'], item['count']) for item in charts['work_arrangement_distribution']],
            [('remote', 3), ('hybrid', 1), ('on_site', 2), ('unspecified', 1)],
        )
        self.assertEqual(
            [(item['key'], item['count']) for item in charts['employment_type_distribution']],
            [('full_time', 3), ('part_time', 1), ('internship', 1), ('contract', 1), ('unspecified', 1)],
        )
        self.assertTrue(Application.objects.filter(job_title='  Software\t  Engineer ').exists())

    def test_top_ten_uses_count_then_normalized_key_and_preserves_other(self):
        for label in ['Other', ' other ', *(f'Category {n:02}' for n in reversed(range(12)))]:
            self.create_application(job_title=label, company=label, location=label)
        data = self.analytics()
        for chart in ('job_title_distribution', 'company_distribution', 'location_distribution'):
            with self.subTest(chart=chart):
                categories = data['charts'][chart]
                self.assertEqual(categories[0], {'key': 'value:other', 'label': 'Other', 'count': 2})
                self.assertEqual(
                    [item['key'] for item in categories[1:10]],
                    [f'value:category {n:02}' for n in range(9)],
                )
                self.assertEqual(categories[10], {'key': 'other', 'label': 'Other', 'count': 3})
                self.assertEqual(sum(item['count'] for item in categories), 14)

    def test_created_and_applied_dates_are_independent_and_inclusive(self):
        start = date(2026, 12, 30)
        end = date(2027, 1, 1)
        before = datetime(2026, 12, 29, 23, 59, 59, 999999, tzinfo=timezone.utc)
        after = datetime(2027, 1, 2, tzinfo=timezone.utc)
        self.create_application(created_at=before, applied_date=start)
        self.create_application(created_at=after, applied_date=start)
        self.create_application(
            created_at=datetime.combine(start, time.min, timezone.utc), applied_date=before.date(),
        )
        self.create_application(created_at=datetime.combine(end, time.max, timezone.utc))
        self.create_application(created_at=before, applied_date=end)
        self.create_application(created_at=before, applied_date=after.date())

        data = self.analytics(date_range='custom', start_date=start, end_date=end)
        self.assert_summary(data, active=2, archived=0)
        self.assertEqual(data['charts']['applications_over_time'], [
            {'bucket_start': '2026-12-30', 'count': 2},
            {'bucket_start': '2026-12-31', 'count': 0},
            {'bucket_start': '2027-01-01', 'count': 1},
        ])
        self.assertEqual(data['metadata']['date_semantics'], {
            'general': 'created_at', 'time_series': 'applied_date', 'timezone': 'UTC',
            'inclusive': True, 'week_starts_on': 'monday',
        })

    def test_presets_include_today_and_use_calendar_span_for_granularity(self):
        today = date(2027, 1, 2)
        for offset in [0, 6, 7, 29, 30, 89, 90, 364, 365, -1]:
            day = today - timedelta(days=offset)
            self.create_application(
                created_at=datetime.combine(day, time.min, timezone.utc), applied_date=day,
            )
        with patch('api.application_analytics.timezone.now', return_value=datetime(
            2027, 1, 2, 0, 0, tzinfo=timezone.utc,
        )):
            for days, granularity, count in [
                (7, 'daily', 2), (30, 'daily', 4), (90, 'weekly', 6), (365, 'monthly', 8),
            ]:
                with self.subTest(days=days):
                    data = self.analytics(date_range=f'last_{days}')
                    self.assert_summary(data, active=count, archived=0)
                    series = data['metadata']['time_series']
                    self.assertEqual(series['start_date'], (today - timedelta(days=days - 1)).isoformat())
                    self.assertEqual(series['end_date'], today.isoformat())
                    self.assertEqual(series['granularity'], granularity)
                    self.assertEqual(sum(item['count'] for item in data['charts']['applications_over_time']), count)

    def test_all_time_buckets_follow_observed_span_and_calendar_boundaries(self):
        self.create_application(applied_date=date(2026, 12, 27))
        self.create_application(applied_date=date(2027, 1, 26))
        weekly = self.analytics()
        self.assertEqual(weekly['metadata']['time_series']['granularity'], 'weekly')
        self.assertEqual(weekly['charts']['applications_over_time'], [
            {'bucket_start': '2026-12-21', 'count': 1},
            {'bucket_start': '2026-12-28', 'count': 0},
            {'bucket_start': '2027-01-04', 'count': 0},
            {'bucket_start': '2027-01-11', 'count': 0},
            {'bucket_start': '2027-01-18', 'count': 0},
            {'bucket_start': '2027-01-25', 'count': 1},
        ])
        self.create_application(applied_date=date(2027, 3, 27))
        monthly = self.analytics()
        self.assertEqual(monthly['metadata']['time_series']['granularity'], 'monthly')
        self.assertEqual(monthly['charts']['applications_over_time'], [
            {'bucket_start': '2026-12-01', 'count': 1},
            {'bucket_start': '2027-01-01', 'count': 1},
            {'bucket_start': '2027-02-01', 'count': 0},
            {'bucket_start': '2027-03-01', 'count': 1},
        ])

    def test_single_day_filter_with_no_dates_still_returns_a_zero_bucket(self):
        data = self.analytics(date_range='custom', start_date='2026-11-09', end_date='2026-11-09')
        self.assert_summary(data, active=0, archived=0)
        self.assertEqual(data['metadata']['time_series']['granularity'], 'daily')
        self.assertEqual(data['charts']['applications_over_time'], [
            {'bucket_start': '2026-11-09', 'count': 0},
        ])
