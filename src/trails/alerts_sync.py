"""Which official Azores trails are closed today (trails.visitazores.com alerts).

One page lists every closure in the archipelago, so one request covers all nine
islands. It is read every few hours: a trail closed after a storm must not look
open here until the nightly sync.

The page only names closures. A trail missing from it is recorded as "not listed
as closed", never advertised as open or safe.
"""

from __future__ import annotations

import logging
import re

from django.utils import timezone

from trails.models import Trail
from trails.visitazores_sync import (
    REF_PATTERN,
    VISITAZORES_ISLAND_SLUGS,
    _get_html,
    _visitazores_base,
)

logger = logging.getLogger(__name__)

CLOSED_HEADING = 'following trails are temporarily closed'
MAINTENANCE_HEADING = 'trails are open, but undergoing maintenance'


class AlertsPageChanged(Exception):
    """The page no longer has the two sections. Stored statuses are kept."""


def ref_key(ref: str) -> tuple[int, str] | None:
    """`PRC09SMI`, `PRC9SMI` and `PR9SMI` are one trail: number plus island."""
    match = re.fullmatch(r'(?:PRC|PR|GR)0*(\d+)([A-Z]{3})', ref.strip().upper())
    return (int(match.group(1)), match.group(2)) if match else None


def is_long_route(ref: str) -> bool:
    return ref.strip().upper().startswith('GR')


def _keys(html: str) -> set[tuple[bool, int, str]]:
    keys = set()
    for ref in REF_PATTERN.findall(html):
        key = ref_key(ref)
        if key:
            keys.add((is_long_route(ref), *key))
    return keys


def parse_alerts(html: str) -> tuple[set, set]:
    """(closed, under maintenance). Raises rather than read a changed page as
    "nothing is closed"."""
    text = re.sub(r'\s+', ' ', html)
    closed_at = text.find(CLOSED_HEADING)
    maintenance_at = text.find(MAINTENANCE_HEADING)
    if closed_at < 0 or maintenance_at < closed_at:
        raise AlertsPageChanged('closed/maintenance headings not found')
    closed_html = text[closed_at:maintenance_at]
    closed = _keys(closed_html)
    if not closed and '/trails-azores/' in closed_html:
        raise AlertsPageChanged('closed trails are listed without readable codes')
    return closed, _keys(text[maintenance_at:]) - closed


def sync_trail_alerts() -> dict[str, int]:
    closed, maintenance = parse_alerts(_get_html(f'{_visitazores_base()}/en/alerts'))
    now = timezone.now()
    counts = {'closed': 0, 'maintenance': 0, 'not_listed': 0}

    for trail in Trail.objects.filter(
        island__key__in=VISITAZORES_ISLAND_SLUGS,
    ).only('id', 'source_ref'):
        key = ref_key(trail.source_ref)
        if key is None:
            continue
        full_key = (is_long_route(trail.source_ref), *key)
        if full_key in closed:
            status, bucket = Trail.STATUS_CLOSED, 'closed'
        elif full_key in maintenance:
            status, bucket = Trail.STATUS_MAINTENANCE, 'maintenance'
        else:
            status, bucket = Trail.STATUS_NOT_LISTED, 'not_listed'
        Trail.objects.filter(pk=trail.pk).update(status=status, status_checked_at=now)
        counts[bucket] += 1

    logger.info('trail alerts: %s', counts)
    return counts
