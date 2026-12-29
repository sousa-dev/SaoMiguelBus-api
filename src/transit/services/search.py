"""Route search ported from legacy get_trip_v1_logic / get_trip_v2."""

from __future__ import annotations

from datetime import datetime, time, timedelta

from django.db.models import Exists, OuterRef, Q

from azoresbus.services_stops import build_azoresbus_area_index
from tenancy.services import get_active_island
from transit.models import (
    DATASET_AZORESBUS,
    Calendar,
    Holiday,
    ServiceException,
    ServicePattern,
    Stop,
    StopAlias,
    Trip,
)
from transit.services.legacy_import import clean_string
from transit.services.matcher import select_pair
from transit.services.name_match import build_places, equivalent_ids, suggest_places
from transit.services.schedule_phase import resolve_dataset, today_in_azores


def get_type_of_day(day: datetime, is_holiday: bool) -> str:
    if is_holiday:
        return Calendar.SUNDAY
    weekday = day.weekday()
    if weekday == 5:
        return Calendar.SATURDAY
    if weekday == 6:
        return Calendar.SUNDAY
    return Calendar.WEEKDAY


DAY_TYPE_TO_WEEKDAYS = {
    Calendar.WEEKDAY: (0, 1, 2, 3, 4),
    Calendar.SATURDAY: (5,),
    Calendar.SUNDAY: (6,),
}


def eligible_trips(queryset, *, day_type: str | None, on_date=None):
    """Filter trips to those whose ServicePattern actually runs.

    Two request shapes, because every shipped client sends the second:

      on_date   an ISO date -> exact per-weekday and seasonal resolution.
      day_type  weekday|saturday|sunday, with NO date. `weekday` requires all
                five of Mon-Fri, so a partial-week journey (112 is Tue/Thu only)
                is omitted rather than offered on a day it does not run.
                Under-inclusive is the right failure for transit: showing a bus
                that is not coming strands someone at a stop. The season and
                any cancellation are read on the next date of that type.

    With both, `day_type` decides the weekday, so a holiday (SUNDAY on a
    Tuesday) starts from the Sunday set and then takes that date's exceptions:
    on 1 January the operator runs nothing at all.
    """
    if on_date is not None:
        weekday = 6 if day_type == Calendar.SUNDAY else on_date.weekday()
        regular = Q(**{f'service__{ServicePattern.WEEKDAY_FIELDS[weekday]}': True})
        return queryset.filter(
            (regular & _in_season(on_date) & ~_has_exception(
                on_date, ServiceException.REMOVED))
            | _has_exception(on_date, ServiceException.ADDED)
        )

    weekdays = DAY_TYPE_TO_WEEKDAYS.get(day_type, ())
    if not weekdays:
        return queryset
    for weekday in weekdays:
        queryset = queryset.filter(
            **{f'service__{ServicePattern.WEEKDAY_FIELDS[weekday]}': True}
        )
    reference = next_date_of_type(day_type)
    return queryset.filter(
        _in_season(reference)
        & ~_has_exception(reference, ServiceException.REMOVED)
    )


def _in_season(day) -> Q:
    return (
        (Q(service__start_date__isnull=True) | Q(service__start_date__lte=day))
        & (Q(service__end_date__isnull=True) | Q(service__end_date__gte=day))
    )


def _has_exception(day, kind: int) -> Exists:
    """One row matching BOTH date and type, which a joined exclude() is not."""
    return Exists(ServiceException.objects.filter(
        service=OuterRef('service'), date=day, exception_type=kind,
    ))


def next_date_of_type(day_type: str):
    """The date a client that only says `sunday` most likely means.

    Clients compute the type from a date and a holiday list, so on a holiday
    `sunday` means today. On any other day it means the next real Sunday.
    """
    today = today_in_azores()
    if (
        day_type == Calendar.SUNDAY
        and Holiday.objects.filter(date=today).exists()
    ):
        return today
    horizon = [today + timedelta(days=n) for n in range(15)]
    holidays = set(
        Holiday.objects.filter(date__in=horizon).values_list('date', flat=True)
    )
    matching = [
        day for day in horizon
        if day.weekday() in DAY_TYPE_TO_WEEKDAYS[day_type]
    ]
    return next((day for day in matching if day not in holidays), matching[0])


def regular_trips(queryset):
    """Trips a client with no calendar at all may be given (v1 payloads).

    Those payloads reduce a trip to weekday/saturday/sunday. A retired or
    out-of-season journey has no true bucket there, so it is left out.
    """
    runs = Q()
    for name in ServicePattern.WEEKDAY_FIELDS:
        runs |= Q(**{f'service__{name}': True})
    return queryset.filter(
        Q(service__isnull=True) | (runs & _in_season(today_in_azores()))
    )


def normalize_origin(origin: str) -> str:
    if origin in ['Povoacão', 'Lomba do Loucão', 'Ponta Garca']:
        return origin.replace('c', 'ç')
    return origin


def parse_time_parts(raw: str) -> tuple[int, int]:
    if not raw:
        return 0, 0
    normalized = raw.replace('h', ':')
    hour, minute = map(int, normalized.split(':'))
    return hour, minute


def _trip_likes_percent(trip: Trip) -> int:
    total = trip.likes + trip.dislikes
    return int(trip.likes / total * 100) if total > 0 else 0


def _trip_dislikes_percent(trip: Trip) -> int:
    total = trip.likes + trip.dislikes
    return int(trip.dislikes / total * 100) if total > 0 else 0


def trip_vote_percents(trip: Trip) -> tuple[int, int]:
    """Return (likes_percent, dislikes_percent) for a trip."""
    return _trip_likes_percent(trip), _trip_dislikes_percent(trip)


def build_legacy_stops_string(trip: Trip) -> str:
    stop_times = trip.stop_times.select_related('stop').order_by('sequence')
    parts = []
    for st in stop_times:
        time_str = st.departure_time.strftime('%Hh%M')
        parts.append(f"'{st.stop.name}': '{time_str}'")
    return '{' + ', '.join(parts) + '}'


def _trip_cleaned_stops_blob(trip: Trip) -> str:
    stop_times = trip.stop_times.select_related('stop').order_by('sequence')
    return clean_string(build_legacy_stops_string(trip))


def resolve_stop_by_name(dataset: str, name: str) -> Stop | None:
    """One stop, by its current name or by any name it used to have.

    The alias step is what keeps a favourite starred before the AzoresBus
    rename, a deep link in a shared message, and a hand-typed abbreviation all
    pointing at the right stop.
    """
    cleaned = clean_string(name)
    exact = Stop.objects.filter(dataset=dataset, cleaned_name=cleaned).first()
    if exact:
        return exact
    alias = (
        StopAlias.objects.filter(dataset=dataset, cleaned_alias=cleaned)
        .select_related('stop').first()
    )
    return alias.stop if alias else None


def resolve_stop_ids(
    dataset: str, cleaned: str, area_index: dict[str, set[int]] | None,
    *, widen: bool = False,
) -> set[int]:
    """By id, not fuzzy substring, resolving to a SET of one or more stops.

    The string matcher produced containment mis-hits: a search for LAGOA
    matched a trip that only serves LAGOA DO FOGO (02 §3.4).

    Precedence, in order:
      1. An exact `cleaned_name` match always wins. This is what keeps a
         village-shaped exact stop (e.g. a bare "Aflitos") behaving exactly as
         it did before areas existed -- `area_index` never even contains a key
         that collides with a real stop's exact name (`build_area_index`).
      2. A `StopAlias` match -- a name this stop USED to have, before
         canonicalization rewrote it. Sits above the area branch because an
         alias names exactly one stop, so resolving it to a whole village
         would widen a precise old link into something the user never asked
         for.
      3. A village area match (AzoresBus only, via `area_index`) -- every stop
         sharing that village's name prefix. Retired village spellings reach
         this via `area_index`'s own alias keys, so "p. delgada" still opens
         Ponta Delgada.
      4. The existing single-stop prefix fallback, unchanged.
      5. The same name written another way -- word order, brackets, "+" for a
         space (`name_match.equivalent_ids`). Last, so it can only answer a
         query that used to find nothing.

    `widen` is the second try after a search found nothing. Six villages also
    have a stop called just by the village's name, and rule 1 lets that one
    stop hide the rest: "Ponta Garça" is one pole out of 41. Widening adds the
    village's other stops to it, and changes nothing for any other name.

    Never returns `None`; an unresolved query is an empty set.
    """
    exact = Stop.objects.filter(dataset=dataset, cleaned_name=cleaned).first()
    if exact:
        if widen and dataset == DATASET_AZORESBUS:
            return {exact.id, *Stop.objects.filter(
                dataset=dataset, cleaned_name__startswith=f'{cleaned} (',
            ).values_list('id', flat=True)}
        return {exact.id}

    alias = StopAlias.objects.filter(
        dataset=dataset, cleaned_alias=cleaned,
    ).values_list('stop_id', flat=True).first()
    if alias is not None:
        return {alias}

    if area_index is not None and cleaned in area_index:
        return set(area_index[cleaned])

    fallback = Stop.objects.filter(
        dataset=dataset, cleaned_name__startswith=cleaned,
    ).order_by('cleaned_name').first()
    if fallback:
        return {fallback.id}
    if not cleaned:
        return set()
    return equivalent_ids(cleaned, _places(dataset, area_index))


def _places(dataset: str, area_index: dict[str, set[int]] | None):
    return build_places(
        Stop.objects.filter(dataset=dataset).only('id', 'name'), area_index,
    )


def names_can_widen(*, origin: str, destination: str, dataset: str) -> bool:
    """Whether either name is a lone stop hiding its village (see `resolve_stop_ids`)."""
    if dataset != DATASET_AZORESBUS:
        return False
    names = {clean_string(normalize_origin(origin)), clean_string(destination)}
    return any(
        Stop.objects.filter(dataset=dataset, cleaned_name=name).exists()
        and Stop.objects.filter(
            dataset=dataset, cleaned_name__startswith=f'{name} (',
        ).exists()
        for name in names if name
    )


def name_suggestions(
    *, origin: str, destination: str, dataset: str | None = None,
) -> dict[str, list[str]]:
    """"Did you mean ...?" for a search that found nothing.

    Only for a side whose name was not recognised outright. When both names are
    real places the honest answer is "no bus", and offering other places would
    blame the rider's spelling for the timetable. A bare prefix ("ribeira") does
    get suggestions: it was silently read as whichever stop sorts first.
    """
    if dataset is None:
        dataset = resolve_dataset(get_active_island())
    area_index = (
        build_azoresbus_area_index(dataset)
        if dataset == DATASET_AZORESBUS else None
    )
    places = None
    suggestions: dict[str, list[str]] = {}
    for side, typed in (('origin', normalize_origin(origin)), ('destination', destination)):
        cleaned = clean_string(typed)
        if (
            (area_index is not None and cleaned in area_index)
            or Stop.objects.filter(dataset=dataset, cleaned_name=cleaned).exists()
            or StopAlias.objects.filter(dataset=dataset, cleaned_alias=cleaned).exists()
        ):
            continue
        if places is None:
            places = _places(dataset, area_index)
        if equivalent_ids(typed, places):
            continue
        names = suggest_places(typed, places)
        if names:
            suggestions[side] = names
    return suggestions


def _type_of_day_for(trip: Trip, service_type: str | None) -> str:
    """AzoresBus trips have no Calendar, so derive rather than dereference."""
    if trip.calendar_id:
        return trip.calendar.service_type
    return service_type or Calendar.WEEKDAY


def _attach_boarding(row: dict, board, alight) -> None:
    """02 §7.1b: additive and optional.

    `sequence` is load-bearing, not decorative -- the app must slice on these
    indices instead of re-matching names, or it discards the pair the server
    just chose (98 B7). Legacy rows have no ExternalStop and omit the keys
    entirely rather than emitting nulls.
    """
    for key, stop_time in (('boarding', board), ('alighting', alight)):
        external = stop_time.external_stop
        if external is None:
            continue
        row[key] = {
            'code': external.code,
            'lat': external.latitude,
            'lon': external.longitude,
            'sequence': stop_time.sequence,
            'dayOffset': stop_time.day_offset,
        }


def search_routes(
    *,
    origin: str,
    destination: str,
    day: str,
    start_time: str,
    full: bool = False,
    prefix: bool = False,
    dataset: str | None = None,
    widen: bool = False,
) -> list[dict] | None:
    origin = normalize_origin(origin)
    if not origin or not destination:
        return None

    origin_cleaned = clean_string(origin)
    destination_cleaned = clean_string(destination)

    service_type = day.upper()
    on_date = None
    if day and '-' in day:
        try:
            parsed = datetime.strptime(day, '%Y-%m-%d')
            on_date = parsed.date()
            is_holiday = Holiday.objects.filter(date=on_date).exists()
            # SUNDAY on a holiday; the date is kept so that day's own
            # exceptions still apply (see eligible_trips).
            service_type = get_type_of_day(parsed, is_holiday)
        except ValueError:
            service_type = day.upper()

    start_hour, start_minute = parse_time_parts(start_time.replace('h', ':'))

    if dataset is None:
        dataset = resolve_dataset(get_active_island(), on_date=on_date)

    # AzoresBus only (explicit gate, not just incidental data shape) -- legacy
    # names never carry the "VILLAGE (LANDMARK)" convention this groups on, and
    # this way legacy search pays zero extra cost for a lookup it never uses.
    area_index = (
        build_azoresbus_area_index(dataset)
        if dataset == DATASET_AZORESBUS else None
    )

    origin_ids = resolve_stop_ids(dataset, origin_cleaned, area_index, widen=widen)
    destination_ids = resolve_stop_ids(
        dataset, destination_cleaned, area_index, widen=widen,
    )
    if not origin_ids or not destination_ids:
        return []

    trips = eligible_trips(
        Trip.objects.filter(
            source=Trip.SOURCE_OPERATOR, line__disabled=False, dataset=dataset,
        ),
        day_type=service_type,
        on_date=on_date,
    ).select_related('line', 'calendar', 'service').prefetch_related(
        'stop_times__stop', 'stop_times__external_stop',
    )

    earliest = time(start_hour, start_minute) if (start_hour or start_minute) else None

    return_routes: list[dict] = []
    for trip in trips:
        pair = select_pair(
            trip, origin_ids, destination_ids, earliest=earliest,
        )
        if pair is None:
            continue
        board, alight = pair

        stop_times = list(trip.stop_times.all())
        if not stop_times:
            continue
        stop_times.sort(key=lambda st: st.sequence)

        likes_percent = _trip_likes_percent(trip)
        route_code = trip.line.code
        if prefix and likes_percent < 60:
            route_code = f'C{route_code}'

        row = {
            'id': trip.id,
            'route': route_code,
            'origin': origin,
            'destination': destination,
            'start': board.departure_time.strftime('%Hh%M'),
            'end': alight.departure_time.strftime('%Hh%M'),
            'stops': build_legacy_stops_string(trip),
            'type_of_day': _type_of_day_for(trip, service_type),
            'information': trip.information if trip.information else {},
            'likes_percent': likes_percent,
            'dislikes_percent': _trip_dislikes_percent(trip),
        }
        _attach_boarding(row, board, alight)
        return_routes.append(row)

    if not full:
        pass  # legacy TODO: trim stops outside scope

    return return_routes
