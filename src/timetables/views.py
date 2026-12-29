"""Server-rendered timetables: one page per town pair and per line.

The web app is a single-page app, so to a search engine every search result is
the same empty shell. These pages carry the timetable in the HTML itself.
"""

from __future__ import annotations

import json
from urllib.parse import urlencode

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponsePermanentRedirect
from django.template.loader import render_to_string
from django.utils.safestring import SafeString, mark_safe
from django.views.decorators.http import require_safe

from consent.services import CONSENT_POLICY_VERSION
from hubblog.locales import SITE_NAME, absolute
from tenancy.services import for_island, get_or_create_default_island
from timetables.locales import LOCALES, PORTUGUESE, PageLocale, other_locale
from timetables.places import TOWNS, find_pair, pairs_from
from timetables.services import line_page, published, route_page

PUBLIC_CACHE = 'public, max-age=900'


def _island():
    return get_or_create_default_island(settings.DEFAULT_ISLAND_KEY)


@require_safe
def index_view(request: HttpRequest, locale: PageLocale) -> HttpResponse:
    island = _island()
    with for_island(island):
        found = published(island)
    texts = locale.texts
    groups: dict[str, list[dict]] = {}
    for start, end in found['pairs']:
        groups.setdefault(start.slug, []).append(
            {'label': end.name, 'path': locale.route_path(start, end)}
        )
    return _render('timetables/index.html', locale, {
        'title': texts['index_title'],
        'description': texts['index_text'],
        'paths': {each: each.root for each in LOCALES},
        'breadcrumbs': [],
        'groups': [
            {'start': TOWNS[slug].name, 'links': links}
            # The places with the most connections are what people look for.
            for slug, links in sorted(groups.items(), key=lambda item: -len(item[1]))
        ],
        'lines': [
            {**line, 'path': locale.line_path(line['code'])} for line in found['lines']
        ],
    })


@require_safe
def route_view(request: HttpRequest, locale: PageLocale, start: str, end: str) -> HttpResponse:
    pair = find_pair(start, end)
    if pair is None:
        return _not_found(locale)
    origin, destination = pair
    island = _island()
    with for_island(island):
        page = route_page(island, origin, destination)
        if page is None:
            return _not_found(locale)
        running = {(a.slug, b.slug) for a, b in published(island)['pairs']}

    names = {'start': origin.name, 'end': destination.name}
    texts = locale.texts
    fastest = locale.duration(page['fastest'])
    days, day_trips = [], []
    for day in page['days']:
        label = texts[day['type']]
        rows = day['departures']
        days.append(_day(locale, day, summary=_summary(texts, rows)))
        trip = day['day_trip']
        if trip:
            day_trips.append(texts['day_trip'].format(
                day=label, arrives=trip['first'].arrives, leaves=trip['last'].leaves,
                stay=locale.duration(trip['minutes']), **names,
            ))
        elif rows:
            day_trips.append(texts['day_trip_none'].format(day=label, **names))

    query = urlencode({'origin': origin.name, 'destination': destination.name})
    return _render('timetables/route.html', locale, {
        'title': texts['route_title'].format(**names),
        'heading': texts['route_heading'].format(**names),
        'description': texts['route_description'].format(
            lines=', '.join(page['lines'][:6]), fastest=fastest, **names,
        ),
        'paths': {each: each.route_path(origin, destination) for each in LOCALES},
        'breadcrumbs': [texts['route_heading'].format(**names)],
        'days': days,
        'day_trips': day_trips,
        'lines': [{'code': code, 'path': locale.line_path(code)} for code in page['lines']],
        'search_path': f'/transit?{query}',
        'check_button': texts['check_button'].format(**names),
        'return_path': (
            locale.route_path(destination, origin)
            if (destination.slug, origin.slug) in running else None
        ),
        'return_label': texts['return_trip'].format(**names),
        'other_title': texts['other_routes'].format(**names),
        'others': [
            {'label': other.name, 'path': locale.route_path(origin, other)}
            for _, other in pairs_from(origin)
            if other is not destination and (origin.slug, other.slug) in running
        ],
    })


@require_safe
def line_view(request: HttpRequest, locale: PageLocale, code: str) -> HttpResponse:
    island = _island()
    with for_island(island):
        page = line_page(island, code)
        if page is None:
            return _not_found(locale)
        running = {(a.name, b.name): (a, b) for a, b in published(island)['pairs']}

    texts = locale.texts
    names = {'code': page['code'], 'name': page['name']}
    itineraries = []
    for itinerary in page['itineraries']:
        ends = (itinerary['start'], itinerary['end'])
        itineraries.append({
            **itinerary,
            'heading': f'{ends[0]} – {ends[1]}',
            'days': [
                _day(locale, day, summary=None) for day in itinerary['days']
                if day['departures']
            ],
            'route_path': locale.route_path(*running[ends]) if ends in running else None,
            'stops_label': texts['stops'].format(count=len(itinerary['stops'])),
        })
    return _render('timetables/line.html', locale, {
        'title': texts['line_title'].format(**names),
        'heading': texts['line_heading'].format(**names),
        'description': texts['line_description'].format(**names),
        'paths': {each: each.line_path(page['code']) for each in LOCALES},
        'breadcrumbs': [texts['line_heading'].format(**names)],
        'itineraries': itineraries,
        'map_path': f'/transit/line/{page["code"]}',
        'line_button': texts['line_button'].format(**names),
    })


@require_safe
def sitemap_view(request: HttpRequest) -> HttpResponse:
    island = _island()
    with for_island(island):
        found = published(island)
    pages = [{each: each.root for each in LOCALES}]
    pages += [
        {each: each.route_path(start, end) for each in LOCALES} for start, end in found['pairs']
    ]
    pages += [{each: each.line_path(line['code']) for each in LOCALES} for line in found['lines']]
    xml = render_to_string('hubblog/sitemap.xml', {'entries': [
        {'loc': absolute(path), 'alternates': _alternates(paths)}
        for paths in pages for path in paths.values()
    ]})
    return _public(HttpResponse(xml, content_type='application/xml; charset=utf-8'))


@require_safe
def root_slash_view(request: HttpRequest, locale: PageLocale) -> HttpResponse:
    return HttpResponsePermanentRedirect(locale.root)


@require_safe
def not_found_view(request: HttpRequest, locale: PageLocale, rest: str) -> HttpResponse:
    return _not_found(locale)


# --- Helpers ---


def _summary(texts: dict, rows: list) -> str:
    if not rows:
        return texts['no_direct']
    if len(rows) == 1:
        return f'{texts["buses_one"]}.'
    count = texts['buses_many'].format(count=len(rows))
    ends = texts['first_last'].format(first=rows[0].leaves, last=rows[-1].leaves)
    return f'{count}, {ends}.'


def _day(locale: PageLocale, day: dict, *, summary: str | None) -> dict:
    texts = locale.texts
    return {
        'label': texts[day['type']],
        'note': texts['example'].format(date=locale.format_date(day['date'])),
        'summary': summary,
        'rows': [
            {
                'departure': row,
                'duration': locale.duration(row.minutes),
                'line_path': locale.line_path(row.line),
            }
            for row in day['departures']
        ],
    }


def _render(template: str, locale: PageLocale, context: dict, status: int = 200) -> HttpResponse:
    texts = locale.texts
    paths = context.pop('paths', None)
    crumbs = context.pop('breadcrumbs', None)
    if paths:
        context['canonical'] = absolute(paths[locale])
        context['alternates'] = _alternates(paths)
        trail = [(SITE_NAME, absolute('/')), (texts['timetables'], absolute(locale.root))]
        trail += [(name, context['canonical']) for name in crumbs]
        context['json_ld'] = _json_ld({
            '@context': 'https://schema.org',
            '@graph': [
                {
                    '@type': 'WebPage',
                    'name': context['title'],
                    'description': context['description'],
                    'url': context['canonical'],
                    'inLanguage': locale.code,
                    'isPartOf': {'@type': 'WebSite', 'name': SITE_NAME, 'url': absolute('/')},
                },
                {
                    '@type': 'BreadcrumbList',
                    'itemListElement': [
                        {'@type': 'ListItem', 'position': n, 'name': name, 'item': url}
                        for n, (name, url) in enumerate(trail, start=1)
                    ],
                },
            ],
        })
    # Rendered without the request: the project's context processors are for the other apps.
    html = render_to_string(template, {
        'site_name': SITE_NAME,
        'locale': locale,
        'other': other_locale(locale),
        'other_path': (paths or {}).get(other_locale(locale), other_locale(locale).root),
        'texts': texts,
        'og_image': absolute('/logo.png'),
        'umami_website_id': settings.UMAMI_WEBSITE_ID,
        'umami_domains': settings.UMAMI_DOMAINS,
        'api_url': settings.MCP_PUBLIC_API_URL,
        'island_key': settings.DEFAULT_ISLAND_KEY,
        'consent_policy_version': CONSENT_POLICY_VERSION,
        **context,
    })
    return _public(HttpResponse(html, status=status))


def _public(response: HttpResponse) -> HttpResponse:
    response['Cache-Control'] = PUBLIC_CACHE
    return response


def _not_found(locale: PageLocale) -> HttpResponse:
    texts = locale.texts
    response = _render('timetables/not_found.html', locale, {
        'title': texts['not_found_title'],
        'description': texts['not_found_text'],
        'noindex': True,
    }, status=404)
    # A line can come back with the next timetable.
    response['Cache-Control'] = 'no-store'
    return response


def _alternates(paths: dict[PageLocale, str]) -> list[dict[str, str]]:
    links = [{'hreflang': each.code, 'href': absolute(path)} for each, path in paths.items()]
    links.append({'hreflang': 'x-default', 'href': absolute(paths[PORTUGUESE])})
    return links


def _json_ld(data: dict) -> SafeString:
    # "<" would let a name close the script element.
    return mark_safe(json.dumps(data, ensure_ascii=False).replace('<', '\\u003c'))
