"""What the timetable pages say, read from the same trips and rules as search.

Direct buses only. A page is a printed timetable, and "change at a rural stop,
wait 40 minutes" needs the live search the page links to.

Each day type is shown for ONE real date, named on the page. "Weekdays" is not
a fact this network has: some journeys run on Tuesdays only and school terms
change others, so a date is the only thing that can be stated without a guess.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta

from django.core.cache import cache

from azoresbus.models import SyncRun
from azoresbus.services_names import split_name, titlecase
from transit.models import (
    Calendar,
    Holiday,
    Line,
    ServiceException,
    Stop,
    StopTime,
    Trip,
)
from transit.services.matcher import absolute_minutes, elapsed_minutes, valid_pairs
from transit.services.schedule_phase import resolve_dataset, today_in_azores
from transit.services.search import DAY_TYPE_TO_WEEKDAYS, eligible_trips
from timetables.places import PAIRS, Town

# A timetable import changes the key; the limit is for what an import cannot
# see, such as a trip corrected by hand in the admin.
CACHE_SECONDS = 3 * 60 * 60

DAY_TYPES = (Calendar.WEEKDAY, Calendar.SATURDAY, Calendar.SUNDAY)


@dataclass(frozen=True)
class Departure:
    line: str
    leaves: str
    arrives: str
    minutes: int
    start_stop: str
    end_stop: str
    leaves_at: int      # minutes from midnight, for sorting and day trips
    arrives_at: int


def _cached(island, dataset: str, name: str, build):
    imported = (
        SyncRun.objects.filter(kind=SyncRun.KIND_SCHEDULES)
        .order_by('-id').values_list('id', 'status').first()
    )
    key = ':'.join(map(str, (
        'timetables', 2, island.key, dataset, today_in_azores(), *(imported or ()), name,
    )))
    found = cache.get(key)
    if found is None:
        found = build()
        cache.set(key, found, CACHE_SECONDS)
    return found


def ordinary_dates(dataset: str) -> dict[str, list[date]]:
    """The coming dates of each type, the ordinary ones only.

    Holidays and days with their own exceptions are skipped when possible:
    New Year's Eve has a timetable of its own, and printing it under
    "Weekdays" would be true for one day and wrong for the rest of the year.
    """
    horizon = [today_in_azores() + timedelta(days=n) for n in range(21)]
    holidays = set(
        Holiday.objects.filter(date__in=horizon).values_list('date', flat=True)
    )
    special = set(
        ServiceException.objects.filter(service__dataset=dataset, date__in=horizon)
        .values_list('date', flat=True)
    )
    dates = {}
    for day_type in DAY_TYPES:
        matching = [d for d in horizon if d.weekday() in DAY_TYPE_TO_WEEKDAYS[day_type]]
        dates[day_type] = (
            [d for d in matching if d not in holidays and d not in special]
            or [d for d in matching if d not in holidays]
            or matching
        )
    return dates


def example_dates(dataset: str) -> dict[str, date]:
    """The one date each day type is shown for."""
    return {day_type: dates[0] for day_type, dates in ordinary_dates(dataset).items()}


def _line_dates(dataset: str, trips) -> dict[str, date]:
    """The same dates, unless this line does not run on them.

    Line 112 runs on Tuesdays and Thursdays in school term. Its page names the
    next day it does run instead of claiming there are no buses.
    """
    chosen = {}
    for day_type, dates in ordinary_dates(dataset).items():
        chosen[day_type] = next(
            (
                day for day in dates
                if eligible_trips(trips, day_type=day_type, on_date=day).exists()
            ),
            dates[0],
        )
    return chosen


def _operator_trips(dataset: str):
    return Trip.objects.filter(
        dataset=dataset, source=Trip.SOURCE_OPERATOR, line__disabled=False,
    )


def _town_stop_ids(dataset: str) -> dict[str, set[int]]:
    """Every stop of each village, a stop named just like the village included."""
    towns: dict[str, set[int]] = {}
    for stop_id, name in Stop.objects.filter(dataset=dataset).values_list('id', 'name'):
        towns.setdefault(split_name(name)[0], set()).add(stop_id)
    return towns


def _direct(dataset, day_type, on_date, start_ids, end_ids) -> list[Departure]:
    trips = (
        eligible_trips(_operator_trips(dataset), day_type=day_type, on_date=on_date)
        .filter(pk__in=StopTime.objects.filter(stop__in=start_ids).values('trip'))
        .filter(pk__in=StopTime.objects.filter(stop__in=end_ids).values('trip'))
        .select_related('line').prefetch_related('stop_times__stop')
    )
    found: dict[tuple, Departure] = {}
    for trip in trips:
        # The matcher sorts a queryset; hand it the prefetched rows instead.
        trip._matcher_stop_times = sorted(trip.stop_times.all(), key=lambda st: st.sequence)
        pairs = valid_pairs(trip, start_ids, end_ids)
        if not pairs:
            continue
        # First stop in one village to last stop in the other, the ride the live
        # search shows (`journeys._span_rank`). A page must not promise a
        # different arrival time than the app.
        board, alight = min(pairs, key=lambda p: (p[0].sequence, -p[1].sequence))
        departure = Departure(
            line=trip.line.code,
            leaves=f'{board.departure_time:%H:%M}',
            arrives=f'{alight.departure_time:%H:%M}',
            minutes=elapsed_minutes(board, alight),
            start_stop=board.stop.name,
            end_stop=alight.stop.name,
            leaves_at=absolute_minutes(board),
            arrives_at=absolute_minutes(alight),
        )
        found.setdefault((departure.line, departure.leaves, departure.arrives), departure)
    return sorted(found.values(), key=lambda d: (d.leaves_at, d.arrives_at, d.line))


def _day_trip(out: list[Departure], back: list[Departure]) -> dict | None:
    """First bus there and last bus back, when they leave time in between."""
    if not out or not back:
        return None
    first = min(out, key=lambda d: d.arrives_at)
    last = max(back, key=lambda d: d.leaves_at)
    minutes = last.leaves_at - first.arrives_at
    if minutes < 60:
        return None
    return {'first': first, 'last': last, 'minutes': minutes}


def route_page(island, start: Town, end: Town) -> dict | None:
    """The timetable of one pair, or None when no direct bus runs."""
    dataset = resolve_dataset(island)

    def build():
        towns = _town_stop_ids(dataset)
        start_ids, end_ids = towns.get(start.name, set()), towns.get(end.name, set())
        days = []
        if start_ids and end_ids:
            for day_type, on_date in example_dates(dataset).items():
                out = _direct(dataset, day_type, on_date, start_ids, end_ids)
                back = _direct(dataset, day_type, on_date, end_ids, start_ids)
                days.append({
                    'type': day_type, 'date': on_date, 'departures': out,
                    'day_trip': _day_trip(out, back),
                })
        rows = [row for day in days for row in day['departures']]
        if not rows:
            return {}
        return {
            'days': days,
            'lines': [code for code, _ in Counter(row.line for row in rows).most_common()],
            'fastest': min(row.minutes for row in rows),
            'slowest': max(row.minutes for row in rows),
        }

    return _cached(island, dataset, f'route:{start.slug}:{end.slug}', build) or None


def line_name(line: Line) -> str:
    """`PONTA DELGADA - FURNAS` -> `Ponta Delgada - Furnas`."""
    return ' - '.join(titlecase(part) for part in line.display_name.split(' - ')).strip()


def line_page(island, code: str) -> dict | None:
    """One line: where it goes and when, a section per itinerary it runs."""
    dataset = resolve_dataset(island)

    def build():
        line = Line.objects.filter(dataset=dataset, code=code, disabled=False).first()
        if line is None:
            return {}
        itineraries: dict[tuple[str, str], dict] = {}
        dates = _line_dates(dataset, _operator_trips(dataset).filter(line=line))
        for day_type, on_date in dates.items():
            trips = eligible_trips(
                _operator_trips(dataset).filter(line=line),
                day_type=day_type, on_date=on_date,
            ).prefetch_related('stop_times__stop')
            for trip in trips:
                stops = sorted(trip.stop_times.all(), key=lambda st: st.sequence)
                if len(stops) < 2:
                    continue
                first, last = stops[0], stops[-1]
                ends = (split_name(first.stop.name)[0], split_name(last.stop.name)[0])
                itinerary = itineraries.setdefault(ends, {
                    'start': ends[0], 'end': ends[1], 'stops': [],
                    'departures': {each: {} for each in DAY_TYPES},
                })
                if len(stops) > len(itinerary['stops']):
                    itinerary['stops'] = [st.stop.name for st in stops]
                departure = Departure(
                    line=code,
                    leaves=f'{first.departure_time:%H:%M}',
                    arrives=f'{last.departure_time:%H:%M}',
                    minutes=elapsed_minutes(first, last),
                    start_stop=first.stop.name,
                    end_stop=last.stop.name,
                    leaves_at=absolute_minutes(first),
                    arrives_at=absolute_minutes(last),
                )
                itinerary['departures'][day_type][(departure.leaves, departure.arrives)] = departure
        if not itineraries:
            return {}
        for itinerary in itineraries.values():
            itinerary['towns'] = list(dict.fromkeys(
                split_name(name)[0] for name in itinerary['stops']
            ))
            itinerary['days'] = [
                {
                    'type': day_type, 'date': dates[day_type],
                    'departures': sorted(rows.values(), key=lambda d: d.leaves_at),
                }
                for day_type, rows in itinerary.pop('departures').items()
            ]
        ordered = sorted(
            itineraries.values(),
            key=lambda it: -sum(len(day['departures']) for day in it['days']),
        )
        return {
            'code': code,
            'name': line_name(line) or f'{ordered[0]["start"]} - {ordered[0]["end"]}',
            'itineraries': ordered,
        }

    return _cached(island, dataset, f'line:{code}', build) or None


def published(island) -> dict:
    """The pairs and lines that have buses: the index page and the sitemap.

    One pass over the stop times instead of building every page.
    """
    dataset = resolve_dataset(island)

    def build():
        operator_trips = _operator_trips(dataset)
        # The dates the pages show, so nothing listed here can be a 404 there.
        shown = set()
        for day_type, day in example_dates(dataset).items():
            shown.update(
                eligible_trips(operator_trips, day_type=day_type, on_date=day)
                .values_list('id', flat=True)
            )
        running_lines = set()
        for day_type, dates in ordinary_dates(dataset).items():
            for day in dates:
                running_lines.update(
                    eligible_trips(operator_trips, day_type=day_type, on_date=day)
                    .values_list('line_id', flat=True).distinct()
                )
        towns = {
            stop_id: name for name, ids in _town_stop_ids(dataset).items() for stop_id in ids
        }
        rows = (
            StopTime.objects.filter(trip__in=operator_trips)
            .order_by('trip_id', 'sequence').values_list('trip_id', 'stop_id')
        )
        visited: dict[int, list[str]] = {}
        for trip_id, stop_id in rows.iterator(chunk_size=5000):
            if trip_id not in shown:
                continue
            route = visited.setdefault(trip_id, [])
            if not route or route[-1] != towns[stop_id]:
                route.append(towns[stop_id])
        linked: set[tuple[str, str]] = set()
        for route in set(map(tuple, visited.values())):
            for position, name in enumerate(route):
                linked.update((name, later) for later in route[position + 1:])
        lines = Line.objects.filter(pk__in=running_lines).order_by('code')
        return {
            'pairs': [
                pair for pair in PAIRS if (pair[0].name, pair[1].name) in linked
            ],
            'lines': [{'code': line.code, 'name': line_name(line)} for line in lines],
        }

    return _cached(island, dataset, 'published', build)
