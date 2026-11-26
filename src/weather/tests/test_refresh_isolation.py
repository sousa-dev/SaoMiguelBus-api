"""One island's upstream failure must not cost the others their forecast cache.

Adding the Madeira tenants made this reachable: Island.Meta.ordering is by name, so
'Madeira' (53 parishes) is refreshed *before* 'São Miguel'. With no per-island guard, one
Open-Meteo error on the Madeira batch aborted the beat task and São Miguel's cache — the
shipped product's — silently went unwarmed for the hour.
"""
from unittest.mock import patch

from django.test import TestCase

from tenancy.models import Island
from weather.tasks import refresh_forecasts_task


class RefreshForecastsIsolationTests(TestCase):
    def setUp(self):
        self.calls = []
        for key, name in (('madeira', 'Madeira'), ('sao-miguel', 'São Miguel')):
            Island.objects.update_or_create(
                key=key, defaults={**Island.default_sao_miguel(), 'key': key,
                                   'name': name, 'is_live': True})
        self.assertLess('Madeira', 'São Miguel', 'ordering assumption')

    def _refresh(self, island):
        self.calls.append(island.key)
        if island.key == 'madeira':
            raise RuntimeError('open-meteo is down')
        return 7

    def test_a_failing_island_does_not_stop_the_rest(self):
        with patch('weather.services.refresh_all_parishes', side_effect=self._refresh):
            result = refresh_forecasts_task()
        self.assertIn('sao-miguel', self.calls)
        self.assertEqual(result['refreshed'].get('sao-miguel'), 7)
        self.assertIn('madeira', result.get('failed', {}))


class RefreshForecastsTransientRetryTests(TestCase):
    """AIssue #18010: Open-Meteo answered HTTP 503 ("overloaded") for the Madeira batch and the
    refresh was simply lost. The cache TTL equals the refresh interval, so that island then had
    no cached forecast until the next hourly run. A transient failure now re-queues that island."""

    def setUp(self):
        for key, name in (('madeira', 'Madeira'), ('sao-miguel', 'São Miguel')):
            Island.objects.update_or_create(
                key=key, defaults={**Island.default_sao_miguel(), 'key': key,
                                   'name': name, 'is_live': True})

    @staticmethod
    def _madeira_unavailable(island):
        from weather.open_meteo_client import OpenMeteoUnavailable
        if island.key == 'madeira':
            raise OpenMeteoUnavailable('Open-Meteo HTTP 503')
        return 7

    def test_transient_failure_requeues_only_that_island(self):
        with patch('weather.services.refresh_all_parishes', side_effect=self._madeira_unavailable), \
                patch.object(refresh_forecasts_task, 'apply_async') as apply_async, \
                self.assertNoLogs('weather.tasks', level='ERROR'):
            result = refresh_forecasts_task()

        self.assertEqual(result['refreshed'].get('sao-miguel'), 7)
        self.assertNotIn('madeira', result['refreshed'])
        self.assertEqual(result['retrying'], ['madeira'])
        apply_async.assert_called_once_with(
            kwargs={'island_key': 'madeira', 'attempt': 1}, countdown=60,
        )

    def test_gives_up_and_reports_after_last_retry(self):
        from weather.tasks import RETRY_COUNTDOWNS

        with patch('weather.services.refresh_all_parishes', side_effect=self._madeira_unavailable), \
                patch.object(refresh_forecasts_task, 'apply_async') as apply_async, \
                self.assertLogs('weather.tasks', level='ERROR'):
            result = refresh_forecasts_task('madeira', attempt=len(RETRY_COUNTDOWNS))

        apply_async.assert_not_called()
        self.assertEqual(result['retrying'], [])
        self.assertIn('madeira', result['failed'])

    def test_failing_to_schedule_a_retry_does_not_stop_the_rest(self):
        with patch('weather.services.refresh_all_parishes', side_effect=self._madeira_unavailable), \
                patch.object(refresh_forecasts_task, 'apply_async', side_effect=OSError('broker down')):
            result = refresh_forecasts_task()

        self.assertEqual(result['refreshed'].get('sao-miguel'), 7)
        self.assertNotIn('madeira', result['refreshed'])
        self.assertEqual(result['retrying'], [])
