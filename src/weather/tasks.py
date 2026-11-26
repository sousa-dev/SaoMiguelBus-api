"""Celery tasks for parish weather cache warming."""

from __future__ import annotations

import logging

from celery import shared_task

logger = logging.getLogger(__name__)

# Forecasts are cached for an hour and refreshed hourly, so a refresh lost to a transient
# Open-Meteo error (e.g. HTTP 503 "overloaded") would leave the island with no cached
# forecast until the next run. Retry just that island a few minutes later instead.
RETRY_COUNTDOWNS = (60, 300)


@shared_task(name='weather.refresh_forecasts')
def refresh_forecasts_task(island_key: str | None = None, attempt: int = 0) -> dict:
    from tenancy.models import Island
    from tenancy.services import for_island
    from weather.open_meteo_client import OpenMeteoUnavailable
    from weather.services import refresh_all_parishes

    islands = Island.objects.filter(is_live=True)
    if island_key:
        islands = islands.filter(key=island_key)

    totals: dict[str, int] = {}
    failed: dict[str, str] = {}
    retrying: list[str] = []
    for island in islands:
        # One island's upstream failure must not cost the others their cache. Island
        # ordering is by name, so 'Madeira' is refreshed before 'São Miguel' — without this
        # guard a single Open-Meteo error on the Madeira batch left the shipped product's
        # forecasts unwarmed for the hour, and the task looked like it had simply failed.
        try:
            with for_island(island):
                count = refresh_all_parishes(island)
        except OpenMeteoUnavailable as exc:
            failed[island.key] = str(exc)
            if attempt < len(RETRY_COUNTDOWNS):
                countdown = RETRY_COUNTDOWNS[attempt]
                logger.warning(
                    'weather.refresh_forecasts upstream unavailable island=%s attempt=%s '
                    'retry_in=%ss: %s', island.key, attempt + 1, countdown, exc,
                )
                try:
                    refresh_forecasts_task.apply_async(
                        kwargs={'island_key': island.key, 'attempt': attempt + 1},
                        countdown=countdown,
                    )
                except Exception:  # noqa: BLE001 - never cost the other islands their refresh
                    logger.exception('weather.refresh_forecasts could not schedule retry island=%s',
                                     island.key)
                else:
                    retrying.append(island.key)
            else:
                logger.exception(
                    'weather.refresh_forecasts failed island=%s after %s attempts',
                    island.key, attempt + 1,
                )
            continue
        except Exception as exc:
            logger.exception('weather.refresh_forecasts failed island=%s', island.key)
            failed[island.key] = str(exc)
            continue
        totals[island.key] = count
        logger.info('weather.refresh_forecasts island=%s parishes=%s', island.key, count)

    return {
        'status': 'partial' if failed else 'ok',
        'refreshed': totals,
        'failed': failed,
        'retrying': retrying,
    }
