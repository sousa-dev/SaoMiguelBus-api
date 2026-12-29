"""The blog's two languages: where each one lives and its interface texts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import formats, translation

SITE_NAME = 'São Miguel Bus'
AZORES = ZoneInfo('Atlantic/Azores')


@dataclass(frozen=True, eq=False)  # two constants, compared by identity
class BlogLocale:
    code: str  # the hub's language code, also used for lang, hreflang and inLanguage
    label: str
    root: str
    og_locale: str
    django_language: str
    date_format: str
    texts: dict[str, str]

    def post_path(self, slug: str) -> str:
        return f'{self.root}/{slug}'

    def tag_path(self, tag: str) -> str:
        return f'{self.root}/tag/{quote(tag, safe="")}'

    @property
    def rss_path(self) -> str:
        return f'{self.root}/rss.xml'

    def format_date(self, value: datetime) -> str:
        """The day in the Azores, where the readers' buses are."""
        with translation.override(self.django_language):
            text = formats.date_format(value.astimezone(AZORES), self.date_format)
        # Django capitalises Portuguese months, which are written in lower case.
        return text.lower() if self is PORTUGUESE else text


PORTUGUESE = BlogLocale(
    code='pt-PT',
    label='Português',
    root='/blog',
    og_locale='pt_PT',
    django_language='pt',
    date_format=r'j \d\e F \d\e Y',
    texts={
        'blog_title': 'Blog: autocarros e viagens em São Miguel, Açores',
        'blog_heading': 'Blog',
        'blog_description': (
            'Guias e novidades sobre os autocarros de São Miguel, nos Açores: horários, '
            'percursos, tarifas e dicas para viajar pela ilha sem carro.'
        ),
        'tag_title': 'Artigos sobre',
        'all_posts': 'Todos',
        'filter_label': 'Filtrar por tema',
        'no_posts': 'Ainda não há artigos. Volta em breve.',
        'page': 'Página',
        'newer': 'Mais recentes',
        'older': 'Mais antigos',
        'pages_label': 'Páginas',
        'minutes': 'min de leitura',
        'updated': 'Atualizado a',
        'related': 'Artigos relacionados',
        'cta_title': 'Vais andar de autocarro em São Miguel?',
        'cta_text': 'Vê os próximos horários e percursos em toda a ilha, grátis.',
        'cta_button': 'Procurar autocarros',
        'search_buses': 'Horários',
        'other_language': 'Read in English',
        'not_found_title': 'Página não encontrada',
        'not_found_text': 'Este artigo não existe ou ainda não foi publicado.',
        'back_to_blog': 'Ver todos os artigos',
        'terms': 'Termos e condições',
        'privacy': 'Política de privacidade',
        'consent_title': 'Privacidade e consentimento',
        'consent_text': (
            'Escolhe como podemos usar os teus dados. Análises e anúncios ficam desligados '
            'até optares por ativar.'
        ),
        'consent_accept': 'Aceitar tudo',
        'consent_reject': 'Rejeitar não essenciais',
        'consent_manage': 'Gerir consentimentos',
    },
)

ENGLISH = BlogLocale(
    code='en',
    label='English',
    root='/en/blog',
    og_locale='en_GB',
    django_language='en',
    date_format='j F Y',
    texts={
        'blog_title': 'Blog: buses and travel in São Miguel, Azores',
        'blog_heading': 'Blog',
        'blog_description': (
            'Guides and news about the buses of São Miguel, Azores: timetables, routes, '
            'fares and tips for getting around the island without a car.'
        ),
        'tag_title': 'Posts about',
        'all_posts': 'All',
        'filter_label': 'Filter by topic',
        'no_posts': 'No posts yet. Please come back soon.',
        'page': 'Page',
        'newer': 'Newer posts',
        'older': 'Older posts',
        'pages_label': 'Pages',
        'minutes': 'min read',
        'updated': 'Updated on',
        'related': 'Related posts',
        'cta_title': 'Taking the bus in São Miguel?',
        'cta_text': 'See the next departures and routes across the island, free.',
        'cta_button': 'Find a bus',
        'search_buses': 'Timetables',
        'other_language': 'Ler em português',
        'not_found_title': 'Page not found',
        'not_found_text': 'This post does not exist or has not been published yet.',
        'back_to_blog': 'See all posts',
        'terms': 'Terms and conditions',
        'privacy': 'Privacy policy',
        'consent_title': 'Privacy & consent',
        'consent_text': (
            'Choose how we may use your data. Analytics and ads stay off until you opt in.'
        ),
        'consent_accept': 'Accept all',
        'consent_reject': 'Reject non-essential',
        'consent_manage': 'Manage consent choices',
    },
)

LOCALES = (PORTUGUESE, ENGLISH)


def other_locale(locale: BlogLocale) -> BlogLocale:
    return ENGLISH if locale is PORTUGUESE else PORTUGUESE


def absolute(path: str) -> str:
    """A public URL. Never built from the request: behind the proxy its host is the API's."""
    return f'{settings.PROJECT_URL}{path}'
