"""EMSC sync service tests."""

from datetime import datetime, timedelta, timezone as dt_timezone
from unittest.mock import MagicMock, patch

import requests
from django.test import TestCase
from django.utils import timezone

from seismic.models import FeltReport, SeismicEvent
from seismic.services import (
    RETRY_DELAYS_SECONDS,
    STALE_REPORT_AFTER,
    _parse_feature,
    sync_all_events,
    serialize_event,
    submit_felt_report,
    sync_events_for_island,
)
from tenancy.services import for_island
from tenancy.services import get_or_create_default_island


SAMPLE_FEATURES = {
    'type': 'FeatureCollection',
    'features': [
        {
            'type': 'Feature',
            'id': '20260601_0000001',
            'properties': {
                'unid': '20260601_0000001',
                'mag': 3.4,
                'time': '2026-06-01T10:00:00.0Z',
                'lat': 37.8,
                'lon': -25.5,
                'depth': 12.0,
                'flynn_region': 'AZORES REGION',
            },
            'geometry': {'type': 'Point', 'coordinates': [-25.5, 37.8, 12.0]},
        },
        {
            'type': 'Feature',
            'properties': {
                'mag': 2.0,
                'time': '2026-06-01T11:00:00.0Z',
                'lat': 37.7,
                'lon': -25.4,
            },
        },
    ],
}


class SeismicServicesTestCase(TestCase):
    def setUp(self):
        self.island = get_or_create_default_island()
        self.island.feature_flags = {**self.island.feature_flags, 'seismic': True}
        self.island.save()

    def test_parse_feature_requires_unid(self):
        self.assertIsNone(_parse_feature({'properties': {'mag': 1.0, 'lat': 1, 'lon': 2}}))

    def test_parse_feature_maps_fields(self):
        row = _parse_feature(SAMPLE_FEATURES['features'][0])
        assert row is not None
        self.assertEqual(row['emsc_id'], '20260601_0000001')
        self.assertEqual(row['magnitude'], 3.4)
        self.assertEqual(row['region'], 'AZORES REGION')
        self.assertEqual(row['nearest_island_key'], 'sao-miguel')
        self.assertEqual(row['nearest_island_name'], 'São Miguel')
        self.assertIsNotNone(row['nearest_island_distance_km'])
        self.assertLess(row['nearest_island_distance_km'], 5.0)
        self.assertIn(row['nearest_island_bearing'], ('N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'))

    def test_serialize_event_includes_nearest_island(self):
        with for_island(self.island):
            event = SeismicEvent.objects.create(
                island=self.island,
                emsc_id='serialize_nearest',
                magnitude=3.4,
                latitude=37.8,
                longitude=-25.5,
                occurred_at=datetime(2026, 6, 1, 10, 0, tzinfo=dt_timezone.utc),
                region='AZORES REGION',
                nearest_island_key='sao-miguel',
                nearest_island_name='São Miguel',
                nearest_island_distance_km=2.3,
                nearest_island_bearing='NE',
            )
            payload = serialize_event(event, include_felt=False)
        self.assertEqual(payload['nearestIsland']['key'], 'sao-miguel')
        self.assertEqual(payload['nearestIsland']['name'], 'São Miguel')
        self.assertEqual(payload['nearestIsland']['distanceKm'], 2.3)
        self.assertEqual(payload['nearestIsland']['bearing'], 'NE')
        self.assertEqual(payload['region'], 'AZORES REGION')

    def test_serialize_event_nearest_island_null_without_fields(self):
        with for_island(self.island):
            event = SeismicEvent.objects.create(
                island=self.island,
                emsc_id='serialize_no_nearest',
                magnitude=2.0,
                latitude=37.7,
                longitude=-25.4,
                occurred_at=datetime(2026, 6, 1, 11, 0, tzinfo=dt_timezone.utc),
            )
            payload = serialize_event(event, include_felt=False)
        self.assertIsNone(payload['nearestIsland'])

    @patch('seismic.services.requests.get')
    def test_sync_events_upserts_without_duplicates(self, mock_get):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.content = b'{"features": []}'
        mock_response.raise_for_status = MagicMock()
        mock_response.json.return_value = SAMPLE_FEATURES
        mock_get.return_value = mock_response

        first = sync_events_for_island(self.island)
        self.assertEqual(first['created'], 1)
        self.assertEqual(first['skipped'], 0)
        self.assertEqual(SeismicEvent.objects.count(), 1)

        second = sync_events_for_island(self.island)
        self.assertEqual(second['created'], 0)
        self.assertEqual(second['updated'], 1)
        self.assertEqual(SeismicEvent.objects.count(), 1)

    @patch('seismic.services.requests.get')
    def test_sync_empty_features(self, mock_get):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.content = b'{"features": []}'
        mock_response.raise_for_status = MagicMock()
        mock_response.json.return_value = {'features': []}
        mock_get.return_value = mock_response

        counts = sync_events_for_island(self.island)
        self.assertEqual(counts['created'], 0)
        self.assertEqual(SeismicEvent.objects.count(), 0)

    @patch('seismic.services.requests.get')
    def test_sync_emsc_nodata_204(self, mock_get):
        mock_response = MagicMock()
        mock_response.status_code = 204
        mock_response.content = b''
        mock_response.raise_for_status = MagicMock()
        mock_get.return_value = mock_response

        counts = sync_events_for_island(self.island)
        self.assertEqual(counts['created'], 0)
        self.assertEqual(SeismicEvent.objects.count(), 0)


class FeltReportServicesTestCase(TestCase):
    def setUp(self):
        self.island = get_or_create_default_island()
        self.event = SeismicEvent.objects.create(
            island=self.island,
            emsc_id='felt_test_event',
            magnitude=4.0,
            latitude=37.78,
            longitude=-25.50,
            occurred_at=datetime(2026, 6, 1, 12, 0, tzinfo=dt_timezone.utc),
        )

    def test_felt_true_with_intensity(self):
        with for_island(self.island):
            payload, created = submit_felt_report(
                event_id=self.event.id,
                session_hash='hash-a',
                felt=True,
                intensity=6,
            )
        self.assertTrue(created)
        self.assertEqual(payload['feltYesCount'], 1)
        self.assertEqual(payload['feltNoCount'], 0)
        report = FeltReport.objects.get()
        self.assertTrue(report.felt)
        self.assertEqual(report.intensity, 6)

    def test_felt_false_clears_intensity(self):
        with for_island(self.island):
            submit_felt_report(
                event_id=self.event.id,
                session_hash='hash-a',
                felt=True,
                intensity=5,
            )
            payload, created = submit_felt_report(
                event_id=self.event.id,
                session_hash='hash-a',
                felt=False,
                intensity=9,
            )
        self.assertFalse(created)
        self.assertEqual(payload['feltYesCount'], 0)
        self.assertEqual(payload['feltNoCount'], 1)
        report = FeltReport.objects.get()
        self.assertFalse(report.felt)
        self.assertIsNone(report.intensity)

    def test_upsert_flips_yes_to_no(self):
        with for_island(self.island):
            submit_felt_report(
                event_id=self.event.id,
                session_hash='hash-b',
                felt=True,
                intensity=3,
            )
            payload, _ = submit_felt_report(
                event_id=self.event.id,
                session_hash='hash-b',
                felt=False,
            )
        self.assertEqual(payload['feltYesCount'], 0)
        self.assertEqual(payload['feltNoCount'], 1)


def _response(status_code, payload=None):
    response = MagicMock()
    response.status_code = status_code
    response.content = b'{"features": []}' if payload is not None else b''
    response.json.return_value = payload
    if status_code >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(f'{status_code} Error')
    return response


@patch('seismic.services.time.sleep')
class EmscTransientFailureTests(TestCase):
    """AIssue #18020/#18021: EMSC answered HTTP 502 (about half of all requests) and sometimes
    timed out, and every hourly run reported a new error. Transient failures are now retried in
    the run, logged as warnings, and reported only once the island has been failing for hours."""

    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.island = get_or_create_default_island()
        self.island.feature_flags = {**self.island.feature_flags, 'seismic': True}
        self.island.save()

    @patch('seismic.services.requests.get')
    def test_retries_a_502_then_syncs(self, mock_get, mock_sleep):
        mock_get.side_effect = [_response(502), _response(502), _response(200, SAMPLE_FEATURES)]

        counts = sync_events_for_island(self.island)

        self.assertEqual(counts['created'], 1)
        self.assertEqual(mock_get.call_count, 3)
        self.assertEqual([c.args[0] for c in mock_sleep.call_args_list], [2, 5])

    @patch('seismic.services.requests.get')
    def test_retries_a_timeout(self, mock_get, mock_sleep):
        mock_get.side_effect = [requests.ReadTimeout('read timed out'), _response(200, SAMPLE_FEATURES)]

        self.assertEqual(sync_events_for_island(self.island)['created'], 1)

    @patch('seismic.services.requests.get')
    def test_outage_is_a_warning_not_an_error(self, mock_get, mock_sleep):
        mock_get.return_value = _response(502)

        with self.assertNoLogs('seismic.services', level='ERROR'), \
                self.assertLogs('seismic.services', level='WARNING') as logs:
            totals = sync_all_events()

        self.assertEqual(mock_get.call_count, len(RETRY_DELAYS_SECONDS) + 1)
        self.assertEqual(totals['unavailable'], [self.island.key])
        self.assertEqual(totals['created'], 0)
        self.assertIn('EMSC unavailable', logs.output[-1])

    @patch('seismic.services.requests.get')
    def test_reports_once_the_outage_is_stale(self, mock_get, mock_sleep):
        from django.core.cache import cache

        mock_get.return_value = _response(503)
        since = timezone.now() - STALE_REPORT_AFTER - timedelta(minutes=1)
        cache.set(f'seismic:failing_since:{self.island.key}', since.isoformat())

        with self.assertLogs('seismic.services', level='ERROR'):
            sync_all_events()

    @patch('seismic.services.requests.get')
    def test_success_clears_the_outage(self, mock_get, mock_sleep):
        from django.core.cache import cache

        key = f'seismic:failing_since:{self.island.key}'
        cache.set(key, (timezone.now() - timedelta(days=1)).isoformat())
        mock_get.return_value = _response(200, SAMPLE_FEATURES)

        sync_all_events()

        self.assertIsNone(cache.get(key))

    @patch('seismic.services.requests.get')
    def test_other_http_errors_are_still_reported(self, mock_get, mock_sleep):
        mock_get.return_value = _response(400)

        with self.assertLogs('seismic.services', level='ERROR'), self.assertRaises(requests.HTTPError):
            sync_events_for_island(self.island)
        self.assertEqual(mock_get.call_count, 1)
        mock_sleep.assert_not_called()
