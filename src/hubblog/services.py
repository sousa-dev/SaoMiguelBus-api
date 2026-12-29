"""Ping signature and sync with the SousaDev blog hub.

Spec: https://api.sousadev.com/api/v1/blog/guide/ (Part 1).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import quote

import requests
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.utils.dateparse import parse_datetime

from hubblog.models import BlogPost

logger = logging.getLogger(__name__)

PING_MAX_SKEW_SECONDS = 300
HUB_TIMEOUT_SECONDS = 15
LOCK_WAIT_SECONDS = 10
_LOCK_ID = 0x68756262  # "hubb": any constant no other advisory lock uses
_CONTROL_CHARS = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f]')


class SyncError(Exception):
    """A failure with a short message that is safe to send to the hub and to log."""


@dataclass
class SyncResult:
    saved: int = 0
    unchanged: int = 0
    removed: int = 0
    errors: list[str] = field(default_factory=list)


def ping_is_valid(key: str, timestamp: str, signatures: str, body: bytes) -> bool:
    """Whether the ping was signed for ``key`` in the last few minutes."""
    if not re.fullmatch(r'[0-9]{1,12}', timestamp):
        return False
    if abs(time.time() - int(timestamp)) > PING_MAX_SKEW_SECONDS:
        return False
    secret = hashlib.sha256(key.encode()).hexdigest().encode()
    expected = hmac.new(secret, timestamp.encode() + b'.' + body, hashlib.sha256).hexdigest()
    return any(
        hmac.compare_digest(f'v1={expected}'.encode(), signature.strip().encode())
        for signature in signatures.split(',')
    )


def sync_posts(*, time_limit: float | None = None) -> SyncResult:
    """Copy the hub's feed into the database. Raises SyncError when it cannot start.

    One post that fails does not stop the others: see ``SyncResult.errors``. With ``time_limit``
    (seconds) the posts that do not fit are reported as an error, and the next run goes on from there.
    """
    deadline = None if time_limit is None else time.monotonic() + time_limit
    with _sync_lock():
        return _sync(deadline)


def _sync(deadline: float | None) -> SyncResult:
    result = SyncResult()
    feed = _get_json('')
    try:
        posts = [(str(item['id']), item['revision'], item.get('slug')) for item in feed['posts']]
        removed = [str(hub_id) for hub_id in feed['removed']]
    except (KeyError, TypeError, AttributeError) as exc:
        raise SyncError('the feed has an unexpected format') from exc

    # First: a new post may use the slug of a removed one.
    result.removed = BlogPost.objects.filter(hub_id__in=removed).delete()[0]

    revisions = dict(BlogPost.objects.values_list('hub_id', 'hub_revision'))
    for hub_id, revision, slug in posts:
        if revisions.get(hub_id) == revision:
            result.unchanged += 1
            continue
        if deadline is not None and time.monotonic() > deadline:
            result.errors.append('out of time, the next sync continues')
            break
        label = slug or hub_id
        try:
            data = _get_json(f'{quote(hub_id, safe="")}/', missing_ok=True)
            if data is not None:
                _save_post(hub_id, data)
                result.saved += 1
        except SyncError as exc:
            result.errors.append(f'{label}: {exc}')
        except Exception as exc:
            logger.exception('Blog hub: could not save post %s', label)
            result.errors.append(f'{label}: {type(exc).__name__}')
    return result


def _save_post(hub_id: str, data: dict) -> None:
    """Create or update the post with this hub id. The id is the only identity of a post."""
    try:
        cover = data.get('cover') or {}
        fields = {
            'hub_revision': data['revision'],
            'slug': data['slug'],
            'language': data['language'],
            'title': _text(data['title']),
            'summary': _text(data.get('summary')),
            'body_markdown': _text(data.get('body_markdown')),
            'tags': [_text(tag) for tag in data.get('tags') or []],
            'author_name': _text(data.get('author_name')),
            'cover_url': cover.get('url') or '',
            'cover_alt': _text(cover.get('alt')),
            'translations': {
                code: {
                    'title': _text(translation['title']),
                    'summary': _text(translation.get('summary')),
                    'body_markdown': _text(translation.get('body_markdown')),
                    'cover_alt': _text(translation.get('cover_alt')),
                }
                for code, translation in (data.get('translations') or {}).items()
            },
            'published_at': _utc_datetime(data['publish_at']),
            'updated_at': _utc_datetime(data['updated_at']),
        }
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise SyncError(f'unexpected post data ({type(exc).__name__}: {exc})') from exc

    with transaction.atomic():
        if BlogPost.objects.filter(slug=fields['slug']).exclude(hub_id=hub_id).exists():
            raise SyncError('another post already has this slug')
        post = BlogPost.objects.filter(hub_id=hub_id).first() or BlogPost(hub_id=hub_id)
        for name, value in fields.items():
            setattr(post, name, value)
        try:
            post.full_clean()
        except ValidationError as exc:
            raise SyncError(f'invalid {", ".join(sorted(exc.message_dict))}') from exc
        post.save()


def _text(value: str | None) -> str:
    """Without the control characters that would break the RSS feed and the sitemap."""
    return _CONTROL_CHARS.sub('', value or '')


def _utc_datetime(value: str) -> datetime:
    parsed = parse_datetime(value)
    if parsed is None or parsed.tzinfo is None:
        raise ValueError('not a date with a time zone')
    return parsed


def _get_json(path: str, *, missing_ok: bool = False):
    """GET a feed URL. The errors never carry the request, whose headers hold the key."""
    try:
        response = requests.get(
            f'{settings.BLOG_HUB_URL}/api/v1/blog/feed/{path}',
            headers={'Authorization': f'Bearer {settings.BLOG_HUB_KEY}'},
            timeout=HUB_TIMEOUT_SECONDS,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        raise SyncError(f'the hub did not answer ({type(exc).__name__})') from None
    if missing_ok and response.status_code == 404:
        return None
    if response.status_code != 200:
        raise SyncError(f'the hub answered {response.status_code}')
    try:
        return response.json()
    except ValueError:
        raise SyncError('the hub did not answer with JSON') from None


@contextmanager
def _sync_lock() -> Iterator[None]:
    """One sync at a time across all workers, so that an older answer never lands last."""
    if connection.vendor != 'postgresql':  # SQLite, in local development only
        yield
        return
    with connection.cursor() as cursor:
        waited_since = time.monotonic()
        while True:
            cursor.execute('SELECT pg_try_advisory_lock(%s)', [_LOCK_ID])
            if cursor.fetchone()[0]:
                break
            if time.monotonic() - waited_since > LOCK_WAIT_SECONDS:
                raise SyncError('another sync is still running')
            time.sleep(0.5)
        try:
            yield
        finally:
            cursor.execute('SELECT pg_advisory_unlock(%s)', [_LOCK_ID])
