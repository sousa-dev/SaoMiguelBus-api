"""The ping endpoint and the sync, against a fake hub."""

from __future__ import annotations

import hashlib
import hmac
import time
from io import StringIO
from unittest.mock import patch

import requests
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings

from hubblog.models import BlogPost
from hubblog.services import SyncError, ping_is_valid, sync_posts
from hubblog.tests.helpers import FakeHub, hub_post, make_post

KEY = 'sd_00000000_example-key'
URL = '/api/blog-hub/sync'


class SignatureTests(TestCase):
    TIMESTAMP = '1767225600'
    BODY = b'{"event": "blog.sync", "site": "example", "version": 7}'
    SIGNATURE = 'v1=7ffedc70b80850fdbee6d1b6b9e951c135566a5ca81cdee0e53ae5679116a6c6'

    def _valid(self, *, now=1767225600, key=KEY, timestamp=TIMESTAMP, signature=SIGNATURE, body=BODY):
        with patch('hubblog.services.time.time', return_value=now):
            return ping_is_valid(key, timestamp, signature, body)

    def test_the_specs_example(self):
        self.assertTrue(self._valid())

    def test_any_listed_signature_is_enough(self):
        self.assertTrue(self._valid(signature=f'v1=00, {self.SIGNATURE}'))

    def test_wrong_key_body_or_signature(self):
        self.assertFalse(self._valid(key='sd_other'))
        self.assertFalse(self._valid(body=self.BODY + b' '))
        for signature in ('', 'v1=', self.SIGNATURE.removeprefix('v1='), 'v1=é'):
            self.assertFalse(self._valid(signature=signature), signature)

    def test_time_window(self):
        self.assertTrue(self._valid(now=1767225600 + 299))
        self.assertFalse(self._valid(now=1767225600 + 301))
        self.assertFalse(self._valid(now=1767225600 - 301))
        for timestamp in ('', 'abc', '²', '-1'):
            self.assertFalse(self._valid(timestamp=timestamp), timestamp)


@override_settings(BLOG_HUB_KEY=KEY, BLOG_HUB_URL='https://api.sousadev.com')
class PingTests(TestCase):
    def _ping(self, *, age: int = 0, key: str = KEY):
        body = b'{"event": "blog.sync"}'
        timestamp = str(int(time.time()) - age)
        secret = hashlib.sha256(key.encode()).hexdigest().encode()
        signature = hmac.new(secret, timestamp.encode() + b'.' + body, hashlib.sha256).hexdigest()
        return self.client.post(
            URL,
            data=body,
            content_type='application/json',
            headers={'X-Blog-Timestamp': timestamp, 'X-Blog-Signature': f'v1={signature}'},
        )

    @override_settings(BLOG_HUB_KEY='')
    def test_503_without_a_key(self):
        self.assertEqual(self._ping().status_code, 503)

    def test_401_when_unsigned_wrong_or_old(self):
        with patch('hubblog.services.requests.get') as get:
            self.assertEqual(self.client.post(URL).status_code, 401)
            self.assertEqual(self._ping(key='sd_other').status_code, 401)
            self.assertEqual(self._ping(age=301).status_code, 401)
        get.assert_not_called()

    def test_a_ping_syncs_before_answering(self):
        with patch('hubblog.services.requests.get', FakeHub(hub_post('a'))):
            response = self._ping()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(BlogPost.objects.filter(hub_id='a').exists())

    def test_500_with_a_reason_that_never_holds_the_key(self):
        hub = FakeHub(hub_post('a'), hub_post('b'))
        hub.broken = {'a'}
        with patch('hubblog.services.requests.get', hub):
            response = self._ping()
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json(), {'error': 'slug-a: the hub did not answer (ConnectionError)'})
        self.assertTrue(BlogPost.objects.filter(hub_id='b').exists())

    def test_an_island_in_the_request_is_ignored(self):
        self.assertEqual(self.client.post(f'{URL}?island=unknown').status_code, 401)


@override_settings(BLOG_HUB_KEY=KEY, BLOG_HUB_URL='https://api.sousadev.com')
class SyncTests(TestCase):
    def _sync(self, hub: FakeHub, **kwargs):
        with patch('hubblog.services.requests.get', hub):
            return sync_posts(**kwargs)

    def test_stores_every_field(self):
        self._sync(FakeHub(hub_post('a', author_name='Ana')))
        post = BlogPost.objects.get()
        self.assertEqual((post.hub_id, post.hub_revision, post.slug), ('a', 1, 'slug-a'))
        self.assertEqual((post.title, post.author_name, post.tags), ('Título a', 'Ana', ['horarios']))
        self.assertEqual(post.published_at.isoformat(), '2026-01-15T10:00:00+00:00')
        self.assertEqual(post.updated_at.isoformat(), '2026-01-10T09:12:44+00:00')
        self.assertEqual(post.cover_url, 'https://api.sousadev.com/blog-media/c.png')
        self.assertEqual(post.languages, ['pt-PT', 'en'])
        self.assertEqual(post.content('en').cover_alt, 'Capa')

    def test_no_cover(self):
        self._sync(FakeHub(hub_post('a', cover=None)))
        self.assertEqual(BlogPost.objects.get().cover_url, '')

    def test_the_same_feed_twice_changes_nothing(self):
        hub = FakeHub(hub_post('a'))
        self._sync(hub)
        before = BlogPost.objects.values().get()
        result = self._sync(hub)
        self.assertEqual((result.saved, result.unchanged), (0, 1))
        self.assertEqual(hub.fetched, ['a'])
        self.assertEqual(BlogPost.objects.values().get(), before)

    def test_a_changed_post_is_updated_with_its_translations_replaced(self):
        self._sync(FakeHub(hub_post('a')))
        self._sync(FakeHub(hub_post('a', revision=2, slug='novo', title='Novo', translations={})))
        post = BlogPost.objects.get()
        self.assertEqual((post.slug, post.title, post.languages), ('novo', 'Novo', ['pt-PT']))

    def test_removed_goes_first_and_may_list_unknown_posts(self):
        self._sync(FakeHub(hub_post('a', slug='mesmo')))
        result = self._sync(FakeHub(hub_post('b', slug='mesmo'), removed=('a', 'never-seen')))
        self.assertEqual((result.removed, result.errors), (1, []))
        self.assertEqual(BlogPost.objects.get().hub_id, 'b')

    def test_a_post_missing_from_the_feed_stays(self):
        self._sync(FakeHub(hub_post('a')))
        self._sync(FakeHub())
        self.assertEqual(BlogPost.objects.count(), 1)

    def test_a_taken_slug_is_an_error_not_an_overwrite(self):
        make_post('ocupado')
        result = self._sync(FakeHub(hub_post('a', slug='ocupado'), hub_post('b')))
        self.assertEqual(result.errors, ['ocupado: another post already has this slug'])
        self.assertEqual(BlogPost.objects.get(slug='ocupado').title, 'Título ocupado')
        self.assertTrue(BlogPost.objects.filter(hub_id='b').exists())

    def test_one_bad_post_does_not_stop_the_others(self):
        bad = [
            hub_post('no-date', publish_at=None),
            hub_post('naive-date', publish_at='2026-01-15T10:00:00'),
            hub_post('bad-slug', slug='a/b'),
            hub_post('no-title', title=''),
            hub_post('bad-translation', translations={'en': {}}),
        ]
        result = self._sync(FakeHub(*bad, hub_post('good')))
        self.assertEqual(len(result.errors), len(bad), result.errors)
        self.assertEqual(BlogPost.objects.get().hub_id, 'good')

    def test_a_post_removed_between_the_two_requests_is_skipped(self):
        hub = FakeHub(hub_post('a'))
        gone = requests.Response()
        gone.status_code = 404
        with patch(
            'hubblog.services.requests.get', lambda url, **kw: gone if url.endswith('a/') else hub(url, **kw)
        ):
            result = sync_posts()
        self.assertEqual((result.saved, result.errors), (0, []))

    def test_out_of_time_is_reported_and_continued_next_time(self):
        hub = FakeHub(hub_post('a'))
        result = self._sync(hub, time_limit=-1)
        self.assertEqual(len(result.errors), 1)
        self.assertEqual(self._sync(hub).saved, 1)

    def test_a_refused_or_strange_feed_raises(self):
        refused = requests.Response()
        refused.status_code = 401
        for answer in (refused, FakeHub._json({'posts': None}), FakeHub._json([])):
            with patch('hubblog.services.requests.get', return_value=answer), self.assertRaises(SyncError):
                sync_posts()

    def test_command(self):
        out = StringIO()
        with patch('hubblog.services.requests.get', FakeHub(hub_post('a'))):
            call_command('sync_blog_hub', stdout=out)
        self.assertIn('Saved 1', out.getvalue())
        with override_settings(BLOG_HUB_KEY=''), self.assertRaises(CommandError):
            call_command('sync_blog_hub')
