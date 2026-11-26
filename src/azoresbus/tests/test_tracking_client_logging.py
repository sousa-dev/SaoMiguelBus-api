"""AIssue #18011: an upstream timeout is an outage the caller already handles
(stale snapshot or 502), so it must not be logged with a traceback -- the AIssue
log handler reports exactly those records as errors."""

from __future__ import annotations

from unittest.mock import patch

import requests
from django.test import SimpleTestCase

from azoresbus.tracking_client import AzoresbusTrackingError, fetch_fleet_locations


class TrackingClientLoggingTests(SimpleTestCase):
    @patch('azoresbus.tracking_client.requests.get')
    def test_timeout_is_logged_without_traceback(self, mock_get):
        mock_get.side_effect = requests.ReadTimeout('Read timed out. (read timeout=10)')

        with self.assertLogs('azoresbus.tracking_client', level='WARNING') as logs:
            with self.assertRaises(AzoresbusTrackingError):
                fetch_fleet_locations()

        self.assertEqual([r.levelname for r in logs.records], ['WARNING'])
        self.assertIsNone(logs.records[0].exc_info)

    @patch('azoresbus.tracking_client.requests.get')
    def test_connection_error_is_logged_without_traceback(self, mock_get):
        mock_get.side_effect = requests.ConnectionError('connection refused')

        with self.assertLogs('azoresbus.tracking_client', level='WARNING') as logs:
            with self.assertRaises(AzoresbusTrackingError):
                fetch_fleet_locations()

        self.assertIsNone(logs.records[0].exc_info)

    @patch('azoresbus.tracking_client.requests.get')
    def test_other_request_errors_are_still_reported(self, mock_get):
        mock_get.side_effect = requests.exceptions.InvalidURL('bad url')

        with self.assertLogs('azoresbus.tracking_client', level='ERROR') as logs:
            with self.assertRaises(AzoresbusTrackingError):
                fetch_fleet_locations()

        self.assertIsNotNone(logs.records[0].exc_info)
