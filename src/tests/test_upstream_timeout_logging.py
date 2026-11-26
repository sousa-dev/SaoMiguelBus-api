"""Upstream timeouts are outages, not bugs: log them without a traceback.

The AIssue log handler reports every ERROR record that carries exc_info. These
callers already degrade gracefully (fallback payload, a recorded failure, or a
domain error the view maps), so a slow upstream logged with ``logger.exception``
was reported to AIssue as a new error on every blip -- the pattern behind AIssue
#18009, #18010 and #18011, applied here to the remaining upstream clients.
"""
from __future__ import annotations

from unittest.mock import patch

import requests
from django.test import TestCase, override_settings

from tenancy.services import for_island, get_or_create_default_island

MAPS_KEY = 'AIzaFAKEKEYFORTESTS000000000000000000'


class _NoTracebackMixin:
    def assert_warning_without_traceback(self, logs):
        self.assertTrue(logs.records)
        for record in logs.records:
            self.assertEqual(record.levelname, 'WARNING')
            self.assertIsNone(record.exc_info)


class TariffsTimeoutTests(_NoTracebackMixin, TestCase):
    @patch('azoresbus.services_tariffs.requests.get')
    def test_timeout_raises_tariffs_error_without_traceback(self, mock_get):
        from azoresbus.services_tariffs import TariffsError, sync_tariffs

        mock_get.side_effect = requests.ReadTimeout('read timed out')
        island = get_or_create_default_island()
        with for_island(island), self.assertLogs('azoresbus.services_tariffs', 'WARNING') as logs:
            with self.assertRaises(TariffsError):
                sync_tariffs(island)
        self.assert_warning_without_traceback(logs)


class ViatorTimeoutTests(_NoTracebackMixin, TestCase):
    @patch('events.viator_client.VIATOR_API_KEY', 'test-key')
    @patch('events.viator_client.requests.request')
    def test_timeout_raises_viator_error_without_traceback(self, mock_request):
        from events.viator_client import ViatorError, _request

        mock_request.side_effect = requests.ConnectionError('connection refused')
        with self.assertLogs('events.viator_client', 'WARNING') as logs:
            with self.assertRaises(ViatorError):
                _request('GET', '/destinations')
        self.assert_warning_without_traceback(logs)

    @patch('events.viator_client.VIATOR_API_KEY', 'test-key')
    @patch('events.viator_client.requests.request')
    def test_other_request_errors_are_still_reported(self, mock_request):
        from events.viator_client import ViatorError, _request

        mock_request.side_effect = requests.exceptions.InvalidURL('bad url')
        with self.assertLogs('events.viator_client', 'ERROR') as logs:
            with self.assertRaises(ViatorError):
                _request('GET', '/destinations')
        self.assertIsNotNone(logs.records[0].exc_info)


@override_settings(GOOGLE_MAPS_API_KEY=MAPS_KEY, AUTH_KEY='auth')
class GMapsTimeoutTests(_NoTracebackMixin, TestCase):
    def setUp(self):
        self.island = get_or_create_default_island()
        self.island.feature_flags = {**(self.island.feature_flags or {}), 'maps': True}
        self.island.save(update_fields=['feature_flags'])
        # A ConnectionError's text carries the request URL, and the URL carries the key.
        self.error = requests.ConnectionError(
            f"Max retries exceeded with url: /maps/api/directions/json?key={MAPS_KEY}",
        )

    def assert_no_key_in_logs(self, logs):
        for record in logs.records:
            self.assertNotIn(MAPS_KEY, record.getMessage())

    @patch('transit.services.directions_v3.requests.get')
    def test_directions_v3_timeout(self, mock_get):
        from transit.services.directions_v3 import fetch_gmaps_directions

        mock_get.side_effect = self.error
        with for_island(self.island), \
                self.assertLogs('transit.services.directions_v3', 'WARNING') as logs:
            payload, status_code = fetch_gmaps_directions(
                island=self.island, origin='Ponta Delgada', destination='Ribeira Grande',
            )
        self.assertEqual((payload, status_code), ({'warning': 'NA'}, 500))
        self.assert_warning_without_traceback(logs)
        self.assert_no_key_in_logs(logs)

    @patch('transit.services.gmaps.requests.get')
    def test_legacy_gmaps_proxy_timeout(self, mock_get):
        from transit.services.gmaps import fetch_directions

        mock_get.side_effect = self.error
        with for_island(self.island), \
                self.assertLogs('transit.services.gmaps', 'WARNING') as logs:
            payload, status_code = fetch_directions(
                island=self.island, origin='Ponta Delgada', destination='Ribeira Grande',
                auth_key='auth', version='5',
            )
        self.assertEqual((payload, status_code), ({'warning': 'NA'}, 500))
        self.assert_warning_without_traceback(logs)
        self.assert_no_key_in_logs(logs)
