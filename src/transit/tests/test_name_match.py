"""Names that real searches failed on, and what each should do now.

The rule under test is the split between the two answers: the SAME name written
another way is searched without asking, a DIFFERENT name is only ever offered.
"""

from __future__ import annotations

from django.test import TestCase

from azoresbus.services_stops import build_azoresbus_area_index
from tenancy.services import get_or_create_default_island
from transit.models import DATASET_AZORESBUS, Stop, StopAlias
from transit.services.legacy_import import clean_string
from transit.services.name_match import (
    build_places,
    equivalent_ids,
    query_words,
    suggest_places,
)
from transit.services.search import name_suggestions, resolve_stop_ids

NAMES = [
    'Ponta Delgada (Marina)', 'Ponta Delgada (Hospital)', 'Ponta Delgada (Alfândega)',
    'Vila do Nordeste (Hospital)', 'Vila do Nordeste (Terminal)',
    'Lagoa (Alminhas)', 'Lagoa (Cabo da Vila)', 'Lagoa (Santa Cruz)',
    'Vila Franca do Campo (Terminal)', 'Vila Franca do Campo (Praça)',
    'Água de Pau (Igreja)', 'Água de Pau (Praça)',
    'Capelas (Igreja)', 'Capelas (Rossio)',
    'Arrifes (Igreja dos Milagres)', 'Arrifes (Escola dos Milagres)',
    'Livramento (Pico do Fogo)', 'Livramento (Pico do Fogo de Baixo 1)',
    'Maia (Chá Gorreana)', 'Maia (Escola)',
    'Atafona (Largo)', 'Achadinha',
]


class NameFixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.island = get_or_create_default_island()
        cls.stops = {
            name: Stop.objects.create(
                island=cls.island, dataset=DATASET_AZORESBUS, name=name,
                cleaned_name=clean_string(name), latitude=37.7, longitude=-25.6,
            )
            for name in NAMES
        }

    def setUp(self):
        self.index = build_azoresbus_area_index(DATASET_AZORESBUS)
        self.places = build_places(self.stops.values(), self.index)

    def resolve(self, typed):
        ids = resolve_stop_ids(DATASET_AZORESBUS, clean_string(typed), self.index)
        return {name for name, stop in self.stops.items() if stop.id in ids}

    def suggest(self, origin, destination='Lagoa'):
        return name_suggestions(
            origin=origin, destination=destination, dataset=DATASET_AZORESBUS,
        )


class SameNameWrittenAnotherWayTests(NameFixture):
    def test_brackets_word_order_and_connectors_do_not_matter(self):
        for typed, expected in {
            'ponta delgada hospital ': 'Ponta Delgada (Hospital)',
            'Hospital Ponta Delgada': 'Ponta Delgada (Hospital)',
            'ponta delgada ( hospital)': 'Ponta Delgada (Hospital)',
            'lagoa(cabo da vila)': 'Lagoa (Cabo da Vila)',
            'santa cruz lagoa': 'Lagoa (Santa Cruz)',
            'cha gorreana': 'Maia (Chá Gorreana)',
            'pico do fogo': 'Livramento (Pico do Fogo)',
            'pico de fogo': 'Livramento (Pico do Fogo)',
            'hospital divino espirito santo ponta delgada': 'Ponta Delgada (Hospital)',
        }.items():
            with self.subTest(typed=typed):
                self.assertEqual(self.resolve(typed), {expected})

    def test_a_village_written_another_way_opens_the_whole_village(self):
        for typed in ('Ponta+Delgada', 'PDL', 'ponta  delgada'):
            with self.subTest(typed=typed):
                self.assertEqual(len(self.resolve(typed)), 3)
        self.assertEqual(len(self.resolve('agua do pau')), 2)

    def test_a_name_two_places_share_is_not_guessed(self):
        self.assertEqual(self.resolve('hospital'), set())
        self.assertEqual(self.resolve('terminal'), set())

    def test_one_generic_word_does_not_pick_a_stop(self):
        """`Atafona (Largo)` is the only stop whose landmark is just "Largo"."""
        self.assertEqual(self.resolve('largo'), set())

    def test_a_misspelling_is_never_searched_on_the_riders_behalf(self):
        for typed in ('lagoal', 'po ta delgada', 'vila nova do campo', 'milagres'):
            with self.subTest(typed=typed):
                self.assertEqual(self.resolve(typed), set())

    def test_empty_and_absurd_input_resolves_to_nothing(self):
        for typed in ('', ' ', '()', '+', 'n', 'x' * 500):
            with self.subTest(typed=typed[:10]):
                self.assertEqual(equivalent_ids(typed, self.places), set())
                self.assertEqual(suggest_places(typed, self.places), [])

    def test_synonyms_do_not_touch_ordinary_names(self):
        self.assertEqual(query_words('Espírito Santo'), ['espirito', 'santo'])


class DidYouMeanTests(NameFixture):
    def test_the_likely_place_comes_first(self):
        for typed, expected in {
            'lagoal ': 'Lagoa',
            'po ta delgada': 'Ponta Delgada',
            'ponta delgado': 'Ponta Delgada',
            'pontadelgada': 'Ponta Delgada',
            'Vila nova do campo': 'Vila Franca do Campo',
            'capelas navio': 'Capelas',
            'terminal ponta delgada': 'Ponta Delgada',
            'alfan': 'Ponta Delgada (Alfândega)',
        }.items():
            with self.subTest(typed=typed):
                self.assertEqual(self.suggest(typed)['origin'][0], expected)

    def test_an_ambiguous_name_offers_each_candidate(self):
        self.assertEqual(
            set(self.suggest('hospital')['origin']),
            {'Ponta Delgada (Hospital)', 'Vila do Nordeste (Hospital)'},
        )
        self.assertEqual(
            set(self.suggest('milagres')['origin']),
            {'Arrifes (Igreja dos Milagres)', 'Arrifes (Escola dos Milagres)'},
        )

    def test_every_suggestion_is_a_name_search_accepts(self):
        for typed in ('lagoal', 'milagres', 'hospital', 'po ta delgada', 'capelas navio'):
            for name in self.suggest(typed)['origin']:
                with self.subTest(typed=typed, name=name):
                    self.assertTrue(self.resolve(name))

    def test_nothing_is_offered_for_nonsense_or_a_pasted_link(self):
        self.assertEqual(self.suggest('xqzw'), {})
        self.assertEqual(self.suggest(
            'https://www.google.com/maps/search/Rua+do+Espirito+Santo,+1,+Ribeira+Grande'
            ',+9600-545?entry=gmail&source=g'), {})

    def test_recognised_names_are_never_second_guessed(self):
        StopAlias.objects.create(
            island=self.island, dataset=DATASET_AZORESBUS,
            cleaned_alias='p. delgada (marina)', stop=self.stops['Ponta Delgada (Marina)'],
        )
        for typed in (
            'Achadinha', 'Ponta Delgada', 'ponta delgada (marina)',
            'P. Delgada (Marina)', 'ponta delgada hospital',
        ):
            with self.subTest(typed=typed):
                self.assertEqual(self.suggest(typed), {})

    def test_each_side_is_judged_on_its_own(self):
        found = self.suggest('lagoal', 'po ta delgada')
        self.assertEqual(found['origin'][0], 'Lagoa')
        self.assertEqual(found['destination'][0], 'Ponta Delgada')


class EndpointTests(NameFixture):
    def get(self, path, **params):
        return self.client.get(
            f'/api/v3/transit/{path}',
            {'day': 'weekday', 'dataset': DATASET_AZORESBUS, **params},
            HTTP_X_ISLAND=self.island.key,
        )

    def test_both_endpoints_carry_suggestions_only_when_there_are_some(self):
        for path, key in (('search', 'results'), ('journeys', 'journeys')):
            with self.subTest(path=path):
                misspelt = self.get(path, origin='lagoal', destination='Capelas').json()
                self.assertEqual(misspelt[key], [])
                self.assertEqual(misspelt['suggestions']['origin'][0], 'Lagoa')
                self.assertNotIn('destination', misspelt['suggestions'])

                spelt = self.get(path, origin='Lagoa', destination='Capelas').json()
                self.assertEqual(spelt[key], [])
                self.assertNotIn('suggestions', spelt)


class LoneVillageStopTests(TestCase):
    """`Ponta Garça` is a stop AND a village; the stop alone hid the village."""

    def setUp(self):
        from datetime import time

        from transit.models import Line, Operator, ServicePattern, StopTime, Trip

        self.island = get_or_create_default_island()
        common = {'island': self.island, 'dataset': DATASET_AZORESBUS}
        operator, _ = Operator.objects.get_or_create(
            island=self.island, name='AzoresBus', defaults={'contact': {}},
        )
        everyday = ServicePattern.objects.create(
            key='everyday', **common, **{day: True for day in ServicePattern.WEEKDAY_FIELDS},
        )
        line = Line.objects.create(code='111', operator=operator, **common)
        self.stops = {
            name: Stop.objects.create(
                name=name, cleaned_name=clean_string(name),
                latitude=lat, longitude=-25.4, **common,
            )
            for name, lat in (
                ('Ponta Garça', 37.71), ('Ponta Garça (Igreja)', 37.72),
                ('Vila Franca do Campo (Terminal)', 37.75),
            )
        }

        def trip(*calls):
            created = Trip.objects.create(
                line=line, service=everyday, source=Trip.SOURCE_OPERATOR, **common,
            )
            for sequence, (name, hour) in enumerate(calls, start=1):
                StopTime.objects.create(
                    island=self.island, trip=created, stop=self.stops[name],
                    sequence=sequence, departure_time=time(hour, 0),
                )

        trip(('Vila Franca do Campo (Terminal)', 8), ('Ponta Garça', 9))
        trip(('Vila Franca do Campo (Terminal)', 14), ('Ponta Garça (Igreja)', 15))

    def journeys(self, start):
        return [j['start'] for j in self.client.get('/api/v3/transit/journeys', {
            'origin': 'Vila Franca do Campo (Terminal)', 'destination': 'Ponta Garça',
            'day': 'weekday', 'start': start, 'dataset': DATASET_AZORESBUS,
        }, HTTP_X_ISLAND=self.island.key).json()['journeys']]

    def test_the_village_is_searched_when_the_lone_stop_has_no_bus(self):
        self.assertEqual(self.journeys('12h00'), ['14h00'])

    def test_the_lone_stop_still_answers_when_it_can(self):
        self.assertEqual(self.journeys('00h00'), ['08h00'])

    def test_the_direct_endpoint_widens_too(self):
        rows = self.client.get('/api/v3/transit/search', {
            'origin': 'Vila Franca do Campo (Terminal)', 'destination': 'Ponta Garça',
            'day': 'weekday', 'start': '12h00', 'dataset': DATASET_AZORESBUS,
        }, HTTP_X_ISLAND=self.island.key).json()['results']
        self.assertEqual([row['start'] for row in rows], ['14h00'])
