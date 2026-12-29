"""A date we fetched must answer exactly what the operator answered.

The bugs this pins, all live in production in December 2026: Sunday buses shown
on 1 January, when nothing runs; journeys the operator had withdrawn shown for
ever, because the retirement decision was recorded and never applied; and a full
sync killed by the global 25-minute Celery limit.
"""

from __future__ import annotations

from datetime import date, time, timedelta
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from azoresbus.client import AzoresbusNotFound
from azoresbus.models import ExternalJourney, SyncRun
from azoresbus.services_calendar import derive_patterns
from azoresbus.services_import import import_schedules, retire_unseen_journeys
from azoresbus.services_sync import _fetch_all
from azoresbus.tasks import (
    SYNC_LOCK_TTL,
    SYNC_TIME_LIMIT,
    sync_schedules_task,
)
from tenancy.services import for_island, get_or_create_default_island
from transit.models import (
    DATASET_AZORESBUS,
    RETIRED_SERVICE_KEY,
    Holiday,
    ServicePattern,
    Trip,
)
from transit.services.offline_bundle import build_offline_bundle
from transit.services.offline_bundle_v2 import build_offline_bundle_v2
from transit.services.search import eligible_trips, search_routes

NEW_YEAR = date(2027, 1, 1)
WEEK = [date(2027, 1, 4) + timedelta(days=n) for n in range(7)]
BREAK = [date(2026, 12, 29), date(2026, 12, 30), date(2026, 12, 31)]
JULY = [date(2027, 7, 5) + timedelta(days=n) for n in range(7)]
SAMPLED = BREAK + [NEW_YEAR] + WEEK + JULY
RULE_DATES = [NEW_YEAR] + WEEK + JULY

SCHEDULE = {
    'term': WEEK[:5],
    'daily': BREAK + WEEK[:5] + JULY[:5],
    'sunday': [WEEK[6], JULY[6]],
    'break_only': BREAK[1:],
    'summer': JULY[:5],
}
STOPS = [
    {'id': n, 'nameShort': f'P{n}', 'name': name,
     'position': {'lat': 37.7 + n / 100, 'lon': -25.6}}
    for n, name in ((1, 'ALFA'), (2, 'BRAVO'))
]


def payloads(schedule=None):
    schedule = SCHEDULE if schedule is None else schedule
    return {
        'stops': STOPS,
        'routes': [{'id': 1, 'nameShort': '110', 'name': 'Alfa Bravo'}],
        'journeys': {
            ('1', day): [
                {'id': jid, 'name': '', 'start': 'a', 'end': 'b'}
                for jid, days in schedule.items() if day in days
            ]
            for day in SAMPLED
        },
        'details': {
            jid: {'direction': 0, 'shape': '', 'circulations': [
                {'sequence': 1, 'departureTime': 28800 + n * 600, 'stage': {'id': 1}},
                {'sequence': 2, 'departureTime': 30600 + n * 600, 'stage': {'id': 2}},
            ]}
            for n, jid in enumerate(schedule)
        },
    }


class DeriveTests(SimpleTestCase):
    def _rules(self, matrix, **kwargs):
        return derive_patterns(
            {k: set(v) for k, v in matrix.items()}, holidays={NEW_YEAR},
            sampled_dates=kwargs.pop('sampled_dates', RULE_DATES),
            exact_dates=SAMPLED, **kwargs,
        )

    def test_every_sampled_date_reproduces_the_operator(self):
        for journey, rule in self._rules(SCHEDULE).items():
            for day in SAMPLED:
                runs = day in rule.added_dates or (
                    rule.covers(day, is_holiday=day == NEW_YEAR)
                    and day not in rule.removed_dates
                )
                self.assertEqual(runs, day in SCHEDULE[journey], (journey, day))

    def test_a_break_only_journey_gets_dates_and_no_weekday(self):
        rule = self._rules(SCHEDULE)['break_only']
        self.assertEqual(rule.weekdays, set())
        self.assertEqual(rule.added_dates, set(BREAK[1:]))

    def test_an_empty_ordinary_day_is_an_outage_not_a_cancellation(self):
        schedule = {'daily': [d for d in SCHEDULE['daily'] if d != BREAK[0]]}
        self.assertEqual(self._rules(schedule)['daily'].removed_dates, set())

    def test_an_unlisted_holiday_does_not_end_a_journey(self):
        """A strike or local holiday must not read as the end of the season."""
        tuesdays = [date(2027, 1, 5), date(2027, 1, 26), date(2027, 2, 9)]
        network = {f'j{n}': tuesdays[:2] for n in range(300)}
        network['sundayish'] = tuesdays
        rule = derive_patterns(
            {k: set(v) for k, v in network.items()},
            sampled_dates=tuesdays, holidays=set(),
        )['j0']
        self.assertFalse(rule.end_unknown)
        self.assertIsNone(rule.end_date)


class SearchOnDateTests(TestCase):
    def setUp(self):
        self.island = get_or_create_default_island()
        Holiday.objects.get_or_create(
            island=self.island, date=NEW_YEAR, defaults={'name': 'Ano Novo'},
        )
        self._import(SCHEDULE)

    def _import(self, schedule):
        with for_island(self.island):
            run = SyncRun.objects.create(
                island=self.island, kind=SyncRun.KIND_SCHEDULES,
            )
            import_schedules(
                self.island, run=run, sampled_dates=SAMPLED,
                rule_dates=RULE_DATES, holidays={NEW_YEAR}, **payloads(schedule),
            )

    def _names(self, trips):
        ids = set(trips.values_list('id', flat=True))
        return set(ExternalJourney.objects.filter(trip_id__in=ids)
                   .values_list('external_id', flat=True))

    def _on(self, day, day_type=None):
        with for_island(self.island):
            return self._names(eligible_trips(
                Trip.objects.filter(dataset=DATASET_AZORESBUS),
                day_type=day_type, on_date=day,
            ))

    def _typed(self, day_type, today):
        with for_island(self.island), patch(
            'transit.services.search.today_in_azores', return_value=today,
        ):
            return self._names(eligible_trips(
                Trip.objects.filter(dataset=DATASET_AZORESBUS), day_type=day_type,
            ))

    def test_every_sampled_date_matches_the_operator(self):
        for day in SAMPLED:
            expected = {j for j, days in SCHEDULE.items() if day in days}
            day_type = 'SUNDAY' if day == NEW_YEAR else None
            self.assertEqual(self._on(day, day_type), expected, day)

    def test_search_finds_no_bus_on_new_years_day(self):
        with for_island(self.island):
            def search(day):
                return search_routes(
                    origin='Alfa', destination='Bravo', day=day,
                    start_time='00:00', dataset=DATASET_AZORESBUS,
                )
            self.assertEqual(search('2027-01-01'), [])
            self.assertEqual(len(search('2027-01-10')), 1)

    def test_clients_that_only_say_sunday(self):
        """Today on a holiday; otherwise the next real Sunday."""
        self.assertEqual(self._typed('SUNDAY', NEW_YEAR), set())
        self.assertEqual(self._typed('SUNDAY', date(2026, 12, 30)), {'sunday'})
        self.assertEqual(self._typed('SUNDAY', date(2027, 1, 2)), {'sunday'})

    def test_clients_that_only_say_weekday_get_the_current_season(self):
        self.assertEqual(self._typed('WEEKDAY', WEEK[1]), {'term', 'daily'})
        self.assertEqual(self._typed('WEEKDAY', JULY[1]), {'daily', 'summer'})

    def test_withdrawn_journeys_stop_and_come_back(self):
        kept = {k: v for k, v in SCHEDULE.items() if k != 'term'}
        trip = ExternalJourney.objects.get(external_id='term').trip
        votes = (trip.likes, trip.dislikes)

        with for_island(self.island):
            self._import(kept)
            self.assertIn('term', self._on(WEEK[0]), 'import alone never retires')
            self.assertEqual(retire_unseen_journeys(self.island, set(kept)), 1)
            self.assertEqual(retire_unseen_journeys(self.island, set(kept)), 0)

        self.assertNotIn('term', self._on(WEEK[0]))
        self.assertNotIn('term', self._typed('WEEKDAY', WEEK[1]))
        trip.refresh_from_db()
        self.assertEqual((trip.likes, trip.dislikes), votes)
        self.assertEqual(trip.service.key, RETIRED_SERVICE_KEY)

        self._import(SCHEDULE)
        self.assertIn('term', self._on(WEEK[0]))
        self.assertEqual(ExternalJourney.objects.get(external_id='term').trip_id, trip.id)

    def test_offline_bundles_leave_withdrawn_journeys_out(self):
        with for_island(self.island), patch(
            'transit.services.offline_bundle.resolve_dataset',
            return_value=DATASET_AZORESBUS,
        ), patch(
            'transit.services.offline_bundle_v2.resolve_dataset',
            return_value=DATASET_AZORESBUS,
        ), patch(
            'transit.services.search.today_in_azores', return_value=WEEK[1],
        ):
            self.assertEqual(len(build_offline_bundle_v2(self.island)['routes']), 5)
            # v1 has no dates: only what runs this season, on a regular day.
            self.assertEqual(len(build_offline_bundle(self.island)['routes']), 3)
            retire_unseen_journeys(self.island, set(SCHEDULE) - {'daily'})
            self.assertEqual(len(build_offline_bundle_v2(self.island)['routes']), 4)
            self.assertEqual(len(build_offline_bundle(self.island)['routes']), 2)

    def test_reimporting_does_not_pile_up_patterns(self):
        before = ServicePattern.objects.filter(dataset=DATASET_AZORESBUS).count()
        self._import(SCHEDULE)
        self.assertEqual(
            ServicePattern.objects.filter(dataset=DATASET_AZORESBUS).count(), before,
        )


class FetchTests(SimpleTestCase):
    class Client:
        request_count = 0

        def __init__(self, missing, total=100):
            self.missing, self.total = missing, total

        def get_json(self, path):
            if path == '/stops':
                return []
            if path.startswith('/routes?'):
                return [{'id': 1}]
            if '?day=' in path:
                return [{'id': n} for n in range(self.total)]
            if int(path.rsplit('/', 1)[1]) < self.missing:
                raise AzoresbusNotFound(path)
            return {}

    def test_one_republished_journey_does_not_lose_the_run(self):
        result = _fetch_all(self.Client(missing=1), [NEW_YEAR])
        self.assertEqual(len(result['details']), 99)

    def test_a_stale_listing_still_aborts(self):
        with self.assertRaises(AzoresbusNotFound):
            _fetch_all(self.Client(missing=50), [NEW_YEAR])


class TimeLimitTests(SimpleTestCase):
    def test_a_full_sync_outlives_the_global_celery_limit(self):
        self.assertEqual(sync_schedules_task.time_limit, SYNC_TIME_LIMIT)
        self.assertGreaterEqual(SYNC_TIME_LIMIT, 60 * 60)
        self.assertGreater(SYNC_LOCK_TTL, SYNC_TIME_LIMIT)
