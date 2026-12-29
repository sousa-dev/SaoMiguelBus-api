"""The public timetable pages: what they claim, and where they do not exist."""

from __future__ import annotations

import json
import re
from datetime import date, time
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase

from tenancy.services import get_or_create_default_island
from timetables.places import PAIRS, TOWNS, find_pair
from transit.models import (
    DATASET_AZORESBUS,
    Holiday,
    Line,
    Operator,
    ServiceException,
    ServicePattern,
    Stop,
    StopTime,
    Trip,
)
from transit.services.legacy_import import clean_string

SITE = 'https://saomiguelbus.com'
MONDAY = date(2026, 11, 9)


class TimetableTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        for target in ('timetables.services.today_in_azores', 'transit.services.search.today_in_azores'):
            patcher = patch(target, return_value=MONDAY)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch('timetables.services.resolve_dataset', return_value=DATASET_AZORESBUS)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.island = get_or_create_default_island()
        self.operator, _ = Operator.objects.get_or_create(
            island=self.island, name='AzoresBus', defaults={'contact': {}},
        )
        self.weekdays = self.service('weekdays', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday')
        self.saturday = self.service('saturday', 'saturday')
        self.pdl = self.stop('Ponta Delgada (Alfândega)')
        self.lagoa = self.stop('Lagoa (Alminhas)')
        self.furnas = self.stop('Furnas (Terminal)')
        self.line = self.make_line('110', 'PONTA DELGADA - FURNAS')
        self.trip(self.line, self.weekdays, (self.pdl, '07:15'), (self.lagoa, '07:35'), (self.furnas, '08:45'))
        self.trip(self.line, self.weekdays, (self.pdl, '15:15'), (self.lagoa, '15:35'), (self.furnas, '16:45'))
        self.trip(self.line, self.weekdays, (self.furnas, '17:10'), (self.lagoa, '18:20'), (self.pdl, '18:40'))
        self.trip(self.line, self.saturday, (self.pdl, '09:00'), (self.lagoa, '09:20'), (self.furnas, '10:30'))

    def service(self, key, *days):
        return ServicePattern.objects.create(
            island=self.island, dataset=DATASET_AZORESBUS, key=key, **{day: True for day in days},
        )

    def stop(self, name):
        return Stop.objects.create(
            island=self.island, dataset=DATASET_AZORESBUS, name=name,
            cleaned_name=clean_string(name), latitude=37.7, longitude=-25.6,
        )

    def make_line(self, code, name):
        return Line.objects.create(
            island=self.island, dataset=DATASET_AZORESBUS, code=code,
            display_name=name, operator=self.operator,
        )

    def trip(self, line, service, *calls):
        trip = Trip.objects.create(
            island=self.island, dataset=DATASET_AZORESBUS, line=line, service=service,
            source=Trip.SOURCE_OPERATOR,
        )
        for sequence, (stop, hhmm) in enumerate(calls, start=1):
            StopTime.objects.create(
                island=self.island, trip=trip, stop=stop, sequence=sequence,
                departure_time=time.fromisoformat(hhmm),
            )
        return trip

    def get(self, path, status=200):
        response = self.client.get(path)
        self.assertEqual(response.status_code, status, path)
        self.assertEqual(
            response['Cache-Control'], 'no-store' if status == 404 else 'public, max-age=900', path,
        )
        return response.content.decode()


class RoutePageTests(TimetableTestCase):
    def test_the_timetable_is_in_the_html(self):
        html = self.get('/en/bus/ponta-delgada/furnas')
        for expected in ('07:15', '08:45', '15:15', '1 h 30 min', 'Furnas (Terminal)',
                         'Monday 9 November', 'Saturday 14 November', 'There is no direct bus.'):
            self.assertIn(expected, html)
        self.assertIn('2 direct buses, the first at 07:15 and the last at 15:15.', html)

    def test_it_shows_the_same_ride_as_the_live_search(self):
        """First stop of one village to the last stop of the other."""
        hospital, hot_springs = self.stop('Ponta Delgada (Hospital)'), self.stop('Furnas (Águas Quentes)')
        line = self.make_line('318', 'PONTA DELGADA - FURNAS')
        self.trip(line, self.weekdays, (self.pdl, '09:00'), (hospital, '09:05'),
                  (self.furnas, '10:20'), (hot_springs, '10:33'))
        live = self.client.get('/api/v3/transit/journeys', {
            'origin': 'Ponta Delgada', 'destination': 'Furnas', 'day': '2026-11-09',
            'start': '08h30', 'dataset': DATASET_AZORESBUS,
        }, HTTP_X_ISLAND=self.island.key).json()['journeys'][0]
        self.assertEqual((live['start'], live['end']), ('09h00', '10h33'))
        self.assertIn(
            '<td class="time">09:00</td><td class="time">10:33</td>',
            self.get('/en/bus/ponta-delgada/furnas'),
        )

    def test_day_trip_uses_the_first_arrival_and_the_last_way_back(self):
        html = self.get('/en/bus/ponta-delgada/furnas')
        self.assertIn('reaches Furnas at 08:45 and the last one back leaves at 17:10', html)
        self.assertIn('up to 8 h 25 min in Furnas', html)
        self.assertIn('Saturdays: no, direct buses do not leave you an hour in Furnas.', html)

    def test_the_button_opens_the_live_search_for_the_same_trip(self):
        self.assertIn(
            'href="/transit?origin=Ponta+Delgada&amp;destination=Furnas"',
            self.get('/horarios/ponta-delgada/furnas'),
        )

    def test_languages_and_canonical_point_at_the_website(self):
        portuguese, english = '/horarios/ponta-delgada/furnas', '/en/bus/ponta-delgada/furnas'
        for path, language in ((portuguese, 'pt-PT'), (english, 'en')):
            html = self.get(path)
            self.assertIn(f'<html lang="{language}">', html)
            self.assertIn(f'<link rel="canonical" href="{SITE}{path}" />', html)
            for code, target in (('pt-PT', portuguese), ('en', english), ('x-default', portuguese)):
                self.assertIn(f'hreflang="{code}" href="{SITE}{target}"', html)

    def test_structured_data_is_valid_json(self):
        html = self.get('/horarios/ponta-delgada/furnas')
        data = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)[1])
        self.assertEqual([node['@type'] for node in data['@graph']], ['WebPage', 'BreadcrumbList'])

    def test_no_page_without_buses_or_outside_the_list(self):
        for path in ('/horarios/ponta-delgada/mosteiros', '/horarios/furnas/mosteiros',
                     '/horarios/ponta-delgada/atlantida', '/en/bus/a/b/c'):
            self.assertIn('noindex', self.get(path, 404))

    def test_a_stop_named_like_its_village_does_not_hide_the_others(self):
        """`Ponta Garça` is one stop among the village's many."""
        self.stop('Ponta Garça')
        church = self.stop('Ponta Garça (Igreja)')
        line = self.make_line('111', 'PONTA DELGADA - PONTA GARÇA')
        self.trip(line, self.weekdays, (self.pdl, '10:00'), (church, '11:00'))
        self.assertIn('Ponta Garça (Igreja)', self.get('/horarios/ponta-delgada/ponta-garca'))

    def test_days_with_their_own_timetable_are_not_the_example(self):
        Holiday.objects.create(island=self.island, date=MONDAY, name='Feriado')
        ServiceException.objects.create(
            island=self.island, service=self.weekdays, date=date(2026, 11, 10),
            exception_type=ServiceException.REMOVED,
        )
        html = self.get('/en/bus/ponta-delgada/furnas')
        self.assertIn('Wednesday 11 November', html)
        self.assertNotIn('9 November', html)


class LinePageTests(TimetableTestCase):
    def test_both_directions_with_their_stops(self):
        html = self.get('/en/bus/line/110')
        self.assertIn('Line 110: Ponta Delgada - Furnas', html)
        self.assertIn('href="/en/bus/ponta-delgada/furnas"', html)
        self.assertIn('href="/en/bus/furnas/ponta-delgada"', html)
        self.assertIn('Goes through: Ponta Delgada, Lagoa, Furnas.', html)

    def test_a_line_that_skips_the_example_day_names_the_day_it_runs(self):
        line = self.make_line('112', 'LAGOA - FURNAS')
        self.trip(line, self.service('thursdays', 'thursday'), (self.lagoa, '08:00'), (self.furnas, '09:00'))
        self.assertIn('Thursday 12 November', self.get('/en/bus/line/112'))

    def test_unknown_and_disabled_lines_do_not_exist(self):
        self.get('/horarios/linha/999', 404)
        Line.objects.filter(pk=self.line.pk).update(disabled=True)
        cache.clear()
        self.get('/horarios/linha/110', 404)


class SitemapTests(TimetableTestCase):
    def test_every_address_listed_is_a_page(self):
        paths = re.findall(rf'<loc>{SITE}(.*?)</loc>', self.get('/horarios/sitemap.xml'))
        self.assertIn('/horarios/ponta-delgada/furnas', paths)
        self.assertIn('/en/bus/line/110', paths)
        self.assertNotIn('/horarios/ponta-delgada/mosteiros', paths)
        self.assertEqual(len(paths), len(set(paths)))
        for path in paths:
            self.get(path)

    def test_the_index_links_pages_that_exist(self):
        links = set(re.findall(r'href="(/horarios/[^"]+)"', self.get('/horarios')))
        self.assertIn('/horarios/linha/110', links)
        for path in links:
            self.get(path)

    def test_an_island_without_a_timetable_still_answers(self):
        Trip.objects.all().delete()
        self.get('/horarios')
        self.get('/horarios/sitemap.xml')

    def test_root_slash_redirects(self):
        response = self.client.get('/en/bus/')
        self.assertEqual((response.status_code, response['Location']), (301, '/en/bus'))


class PlacesTests(TestCase):
    def test_pairs_are_unique_and_run_both_ways(self):
        self.assertEqual(len(PAIRS), len(set(PAIRS)))
        for start, end in PAIRS:
            self.assertIsNotNone(find_pair(end.slug, start.slug))

    def test_no_town_slug_can_be_read_as_a_line(self):
        self.assertFalse({'linha', 'line'} & set(TOWNS))
