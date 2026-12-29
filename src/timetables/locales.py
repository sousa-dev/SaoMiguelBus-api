"""The pages' two languages: addresses and interface texts.

The page frame (navigation, footer, consent) reuses the blog's texts, so the
two kinds of server-rendered page cannot drift apart.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from django.utils import formats, translation

from hubblog import locales as blog
from timetables.places import Town


@dataclass(frozen=True, eq=False)
class PageLocale:
    blog: blog.BlogLocale
    root: str
    line_segment: str
    date_format: str
    own_texts: dict[str, str]

    @property
    def code(self) -> str:
        return self.blog.code

    @property
    def label(self) -> str:
        return self.blog.label

    @property
    def og_locale(self) -> str:
        return self.blog.og_locale

    @property
    def texts(self) -> dict[str, str]:
        return {**self.blog.texts, **self.own_texts}

    def route_path(self, start: Town, end: Town) -> str:
        return f'{self.root}/{start.slug}/{end.slug}'

    def line_path(self, code: str) -> str:
        return f'{self.root}/{self.line_segment}/{code}'

    def format_date(self, value: date) -> str:
        with translation.override(self.blog.django_language):
            text = formats.date_format(value, self.date_format)
        return text.lower() if self is PORTUGUESE else text

    def duration(self, minutes: int) -> str:
        hours, rest = divmod(minutes, 60)
        if not hours:
            return f'{rest} min'
        return f'{hours} h {rest:02d} min' if rest else f'{hours} h'


PORTUGUESE = PageLocale(
    blog=blog.PORTUGUESE,
    root='/horarios',
    line_segment='linha',
    date_format=r'l, j \d\e F',
    own_texts={
        'timetables': 'Horários',
        'index_title': 'Horários de autocarro em São Miguel, Açores',
        'index_text': (
            'Horários dos autocarros AzoresBus entre as localidades de São Miguel, e as '
            'paragens e partidas de cada linha.'
        ),
        'routes_from': 'A partir de',
        'all_lines': 'Todas as linhas',
        'line': 'Linha',
        'lines': 'Linhas',
        'route_title': 'Autocarro {start} – {end}: horários',
        'route_heading': 'Autocarro de {start} para {end}',
        'route_description': (
            'Horários dos autocarros diretos de {start} para {end}, em São Miguel: dias '
            'úteis, sábados e domingos. Linhas {lines}. Viagem desde {fastest}.'
        ),
        'line_title': 'Linha {code} ({name}): horários e paragens',
        'line_heading': 'Linha {code}: {name}',
        'line_description': (
            'Horários e paragens da linha {code} da AzoresBus ({name}), em São Miguel: '
            'dias úteis, sábados e domingos.'
        ),
        'WEEKDAY': 'Dias úteis',
        'SATURDAY': 'Sábados',
        'SUNDAY': 'Domingos',
        'example': 'Horário de {date}.',
        'buses_one': '1 autocarro direto',
        'buses_many': '{count} autocarros diretos',
        'first_last': 'o primeiro às {first} e o último às {last}',
        'no_direct': 'Não há autocarro direto.',
        'no_departures': 'Esta linha não faz este percurso.',
        'leaves': 'Parte',
        'arrives': 'Chega',
        'duration': 'Duração',
        'from_stop': 'Paragem de partida',
        'to_stop': 'Paragem de chegada',
        'day_trip_title': 'Dá para ir e voltar no mesmo dia?',
        'day_trip': (
            '{day}: o primeiro autocarro chega a {end} às {arrives} e o último de volta '
            'parte às {leaves}. Ficas até {stay} em {end}.'
        ),
        'day_trip_none': '{day}: não, com autocarros diretos não sobra uma hora em {end}.',
        'return_trip': 'Horários de {end} para {start}',
        'other_routes': 'Mais autocarros a partir de {start}',
        'dates_note': (
            'Há autocarros que só circulam em alguns dias da semana ou em período escolar, '
            'e os feriados têm horário próprio. Confirma sempre o dia da tua viagem.'
        ),
        'check_title': 'Que dia vais viajar?',
        'check_text': 'Vê os autocarros desse dia, com ligações e posição em tempo real.',
        'check_button': 'Ver autocarros de {start} para {end}',
        'line_button': 'Ver a linha {code} no mapa',
        'passes': 'Passa por',
        'stops': 'Todas as paragens ({count})',
        'unofficial': 'São Miguel Bus é uma app independente. Horários da AzoresBus.',
        'not_found_text': 'Não temos horários para este percurso ou linha.',
        'back_to_index': 'Ver todos os horários',
    },
)

ENGLISH = PageLocale(
    blog=blog.ENGLISH,
    root='/en/bus',
    line_segment='line',
    date_format='l j F',
    own_texts={
        'timetables': 'Timetables',
        'index_title': 'Bus timetables in São Miguel, Azores',
        'index_text': (
            'AzoresBus timetables between the towns of São Miguel, and the stops and '
            'departures of every line.'
        ),
        'routes_from': 'From',
        'all_lines': 'All lines',
        'line': 'Line',
        'lines': 'Lines',
        'route_title': 'Bus from {start} to {end}: timetable',
        'route_heading': 'Bus from {start} to {end}',
        'route_description': (
            'Direct buses from {start} to {end} in São Miguel, Azores: weekday, Saturday '
            'and Sunday times. Lines {lines}. The trip takes from {fastest}.'
        ),
        'line_title': 'Bus line {code} ({name}): timetable and stops',
        'line_heading': 'Line {code}: {name}',
        'line_description': (
            'Timetable and stops of AzoresBus line {code} ({name}) in São Miguel, Azores: '
            'weekdays, Saturdays and Sundays.'
        ),
        'WEEKDAY': 'Weekdays',
        'SATURDAY': 'Saturdays',
        'SUNDAY': 'Sundays',
        'example': 'Timetable of {date}.',
        'buses_one': '1 direct bus',
        'buses_many': '{count} direct buses',
        'first_last': 'the first at {first} and the last at {last}',
        'no_direct': 'There is no direct bus.',
        'no_departures': 'This line does not run this trip.',
        'leaves': 'Leaves',
        'arrives': 'Arrives',
        'duration': 'Duration',
        'from_stop': 'Departure stop',
        'to_stop': 'Arrival stop',
        'day_trip_title': 'Can you go and come back the same day?',
        'day_trip': (
            '{day}: the first bus reaches {end} at {arrives} and the last one back leaves '
            'at {leaves}. That gives you up to {stay} in {end}.'
        ),
        'day_trip_none': '{day}: no, direct buses do not leave you an hour in {end}.',
        'return_trip': 'Buses from {end} to {start}',
        'other_routes': 'More buses from {start}',
        'dates_note': (
            'Some buses run only on certain weekdays or in school term, and public holidays '
            'have their own timetable. Always check the day you travel.'
        ),
        'check_title': 'Which day are you travelling?',
        'check_text': 'See the buses for that day, with connections and live positions.',
        'check_button': 'See buses from {start} to {end}',
        'line_button': 'See line {code} on the map',
        'passes': 'Goes through',
        'stops': 'All stops ({count})',
        'unofficial': 'São Miguel Bus is an independent app. Timetables by AzoresBus.',
        'not_found_text': 'We have no timetable for this trip or line.',
        'back_to_index': 'See all timetables',
    },
)

LOCALES = (PORTUGUESE, ENGLISH)


def other_locale(locale: PageLocale) -> PageLocale:
    return ENGLISH if locale is PORTUGUESE else PORTUGUESE
