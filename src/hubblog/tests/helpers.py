"""A fake hub and post factory for the hubblog tests."""

from __future__ import annotations

from datetime import timedelta

import requests
from django.utils import timezone

from hubblog.models import BlogPost


def make_post(slug: str = 'primeiro-artigo', *, in_minutes: int = -60, **fields) -> BlogPost:
    """A post in both languages that went live an hour ago, unless told otherwise."""
    published_at = timezone.now() + timedelta(minutes=in_minutes)
    return BlogPost.objects.create(**{
        'hub_id': f'id-{slug}',
        'hub_revision': 1,
        'slug': slug,
        'language': 'pt-PT',
        'title': f'Título {slug}',
        'summary': f'Resumo {slug}',
        'body_markdown': 'Texto em português.',
        'tags': ['horarios'],
        'translations': {'en': {
            'title': f'Title {slug}',
            'summary': f'Summary {slug}',
            'body_markdown': 'Text in English.',
            'cover_alt': '',
        }},
        'published_at': published_at,
        'updated_at': published_at,
        **fields,
    })


def hub_post(hub_id: str, **fields) -> dict:
    """A post as the hub's feed describes it."""
    return {
        'id': hub_id,
        'slug': f'slug-{hub_id}',
        'revision': 1,
        'publish_at': '2026-01-15T10:00:00Z',
        'updated_at': '2026-01-10T09:12:44Z',
        'language': 'pt-PT',
        'languages': ['pt-PT', 'en'],
        'title': f'Título {hub_id}',
        'summary': 'Uma frase.',
        'tags': ['horarios'],
        'author_name': '',
        'body_markdown': 'Introdução\n',
        'cover': {'url': 'https://api.sousadev.com/blog-media/c.png', 'alt': 'Capa'},
        'images': [],
        'translations': {'en': {
            'title': f'Title {hub_id}', 'summary': 'A sentence.', 'body_markdown': 'Intro\n',
            'cover_alt': '', 'images': [],
        }},
        **fields,
    }


class FakeHub:
    """Stands in for ``requests.get``: serves ``posts`` and ``removed``, and records the calls."""

    def __init__(self, *posts: dict, removed: tuple[str, ...] = ()):
        self.posts = {post['id']: post for post in posts}
        self.removed = list(removed)
        self.broken: set[str] = set()
        self.fetched: list[str] = []

    def __call__(self, url: str, **kwargs) -> requests.Response:
        assert kwargs['timeout'] == 15
        assert kwargs['headers']['Authorization'].startswith('Bearer ')
        prefix = 'https://api.sousadev.com/api/v1/blog/feed/'
        assert url.startswith(prefix)
        hub_id = url.removeprefix(prefix).rstrip('/')
        if not hub_id:
            return self._json({
                'site': 'saomiguelbus',
                'version': 1,
                'posts': [
                    {key: post[key] for key in ('id', 'slug', 'revision', 'publish_at', 'languages')}
                    for post in self.posts.values()
                ],
                'removed': self.removed,
            })
        self.fetched.append(hub_id)
        if hub_id in self.broken:
            raise requests.ConnectionError('Bearer secret-key')
        return self._json(self.posts[hub_id])

    @staticmethod
    def _json(data: dict) -> requests.Response:
        response = requests.Response()
        response.status_code = 200
        response.json = lambda: data
        return response
