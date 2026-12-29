"""The public pages, feed and sitemap."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings

from hubblog.locales import ENGLISH, PORTUGUESE
from hubblog.markdown import render_markdown
from hubblog.tests.helpers import make_post

SITE = 'https://saomiguelbus.com'


class PageTestCase(TestCase):
    def get(self, path: str, status: int = 200, **kwargs) -> str:
        response = self.client.get(path, **kwargs)
        self.assertEqual(response.status_code, status, path)
        self.assertEqual(
            response['Cache-Control'], 'no-store' if status == 404 else 'public, max-age=60', path
        )
        return response.content.decode()

    def json_ld(self, html: str) -> dict:
        return json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)[1])


class FuturePostTests(PageTestCase):
    def test_hidden_everywhere_until_its_time(self):
        make_post('atual')
        future = make_post('futuro', in_minutes=10, tags=['horarios', 'segredo'])
        pages = [
            '/blog', '/en/blog', '/blog/atual', '/en/blog/atual', '/blog/tag/horarios',
            '/en/blog/tag/horarios', '/blog/rss.xml', '/en/blog/rss.xml', '/blog/sitemap.xml',
        ]
        for path in pages:
            html = self.get(path)
            self.assertNotIn('futuro', html, path)
            self.assertNotIn('segredo', html, path)
        self.assertIn('horarios <small>1</small>', self.get('/blog'))
        hidden = ['/blog/futuro', '/en/blog/futuro', '/blog/tag/segredo', '/en/blog/tag/segredo']
        for path in hidden:
            self.get(path, 404)

        with patch('django.utils.timezone.now', return_value=future.published_at + timedelta(seconds=1)):
            for path in hidden:
                self.get(path)
            for path in pages:
                self.assertIn('futuro', self.get(path), path)


class LanguageTests(PageTestCase):
    def test_each_language_at_its_own_address(self):
        make_post('artigo')
        portuguese, english = self.get('/blog/artigo'), self.get('/en/blog/artigo')
        self.assertIn('<html lang="pt-PT">', portuguese)
        self.assertIn('Texto em português.', portuguese)
        self.assertIn('<html lang="en">', english)
        self.assertIn('Text in English.', english)
        for html in (portuguese, english):
            self.assertIn(f'hreflang="pt-PT" href="{SITE}/blog/artigo"', html)
            self.assertIn(f'hreflang="en" href="{SITE}/en/blog/artigo"', html)
            self.assertIn(f'hreflang="x-default" href="{SITE}/blog/artigo"', html)

    def test_a_post_without_english_is_not_in_english(self):
        make_post('so-portugues', translations={})
        for path in ('/en/blog', '/en/blog/rss.xml'):
            self.assertNotIn('so-portugues', self.get(path))
        self.get('/en/blog/so-portugues', 404)
        self.get('/en/blog/tag/horarios', 404)
        self.assertNotIn('/en/blog/so-portugues', self.get('/blog/sitemap.xml'))
        html = self.get('/blog/so-portugues')
        self.assertNotIn('hreflang="en" href="https', html)
        self.assertIn('<a href="/en/blog" hreflang="en"', html)

    def test_a_post_written_in_english_only(self):
        make_post('only-english', language='en', title='Hello', translations={})
        self.get('/blog/only-english', 404)
        self.assertNotIn('x-default', self.get('/en/blog/only-english'))

    def test_dates_are_the_azores_day_in_the_pages_language(self):
        early = datetime(2026, 3, 2, 0, 30, tzinfo=timezone.utc)  # still 1 March in the Azores
        self.assertEqual(PORTUGUESE.format_date(early), '1 de março de 2026')
        self.assertEqual(ENGLISH.format_date(early), '1 March 2026')


class PostPageTests(PageTestCase):
    def test_head(self):
        make_post('artigo', cover_url='https://api.sousadev.com/blog-media/c.png', cover_alt='Capa')
        html = self.get('/blog/artigo')
        self.assertEqual(html.count('<h1'), 1)
        self.assertIn('<h1>Título artigo</h1>', html)
        self.assertIn('<meta name="description" content="Resumo artigo" />', html)
        self.assertIn('property="og:image" content="https://api.sousadev.com/blog-media/c.png"', html)
        self.assertIn('property="og:image:alt" content="Capa"', html)
        posting = self.json_ld(html)['@graph'][0]
        self.assertEqual(posting['@type'], 'BlogPosting')
        self.assertEqual(posting['inLanguage'], 'pt-PT')
        self.assertEqual(posting['image'], 'https://api.sousadev.com/blog-media/c.png')
        self.assertEqual(posting['author']['name'], 'São Miguel Bus')
        self.assertIn('datePublished', posting)
        self.assertIn('dateModified', posting)

    def test_logo_without_a_cover(self):
        make_post('artigo')
        self.assertIn(f'property="og:image" content="{SITE}/logo.png"', self.get('/blog/artigo'))

    def test_a_title_cannot_leave_its_place(self):
        make_post('artigo', title='</script><script>alert(1)</script>')
        html = self.get('/blog/artigo')
        self.assertNotIn('<script>alert', html)
        self.assertEqual(
            self.json_ld(html)['@graph'][0]['headline'], '</script><script>alert(1)</script>'
        )

    @override_settings(DEBUG=False, USE_X_FORWARDED_HOST=True, ALLOWED_HOSTS=['api.saomiguelhub.com'])
    def test_public_urls_never_use_the_api_host(self):
        make_post('artigo')
        headers = {'host': 'api.saomiguelhub.com', 'x-forwarded-host': 'api.saomiguelhub.com'}
        for path in ('/blog', '/blog/artigo', '/en/blog', '/en/blog/artigo'):
            html = self.get(path, headers=headers)
            self.assertIn(f'<link rel="canonical" href="{SITE}{path}" />', html)
            self.assertEqual(html.count('api.saomiguelhub.com'), 1)  # the consent API of the tracking
        for path in ('/blog/rss.xml', '/blog/sitemap.xml'):
            self.assertNotIn('api.saomiguelhub.com', self.get(path, headers=headers))

    def test_an_unknown_island_does_not_matter(self):
        make_post('artigo')
        for path in ('/blog', '/blog/artigo', '/en/blog', '/blog/rss.xml'):
            self.get(f'{path}?island=unknown')
            self.get(path, headers={'X-Island': 'madeira'})

    def test_related_prefers_shared_tags(self):
        make_post('artigo', tags=['a'])
        for number in range(3):
            make_post(f'novo-{number}', in_minutes=-number - 1, tags=[])
        make_post('parecido', in_minutes=-9000, tags=['a'])
        related = re.findall(
            r'blog-post-open" data-umami-event-post="([^"]+)', self.get('/blog/artigo')
        )
        self.assertEqual(related, ['parecido', 'novo-0', 'novo-1'])


class ListPageTests(PageTestCase):
    def test_cards_show_cover_title_and_summary(self):
        make_post('artigo', cover_url='https://api.sousadev.com/blog-media/c.png')
        html = self.get('/blog')
        for part in ('Título artigo', 'Resumo artigo', 'src="https://api.sousadev.com/blog-media/c.png"'):
            self.assertIn(part, html)

    def test_empty_blog(self):
        self.assertIn('Ainda não há artigos', self.get('/blog'))
        self.assertIn('No posts yet', self.get('/en/blog'))
        self.get('/blog/rss.xml')
        self.assertIn(f'<loc>{SITE}/en/blog</loc>', self.get('/blog/sitemap.xml'))

    def test_pages(self):
        for number in range(13):
            make_post(f'artigo-{number}', in_minutes=-number - 1)
        first, second = self.get('/blog'), self.get('/blog?page=2')
        self.assertIn('rel="next" href="/blog?page=2"', first)
        self.assertNotIn('artigo-12', first)
        self.assertIn('artigo-12', second)
        self.assertIn(f'rel="canonical" href="{SITE}/blog?page=2"', second)
        self.assertIn('rel="prev" href="/blog"', second)
        for page in ('0', '3', 'x'):
            self.get(f'/blog?page={page}', 404)

    def test_tag_filter(self):
        make_post('um', tags=['mini bus/A'])
        make_post('dois', tags=['tarifas'])
        self.assertIn('href="/blog/tag/mini%20bus%2FA"', self.get('/blog'))
        html = self.get('/blog/tag/mini%20bus%2FA')
        self.assertIn('Título um', html)
        self.assertNotIn('Título dois', html)
        self.assertIn('content="noindex, follow"', html)

    def test_unknown_addresses(self):
        for path in ('/blog/nada', '/blog/a/b', '/blog/nada.html', '/en/blog/nada', '/en/blog/sitemap.xml'):
            self.get(path, 404)
        self.assertRedirects(self.client.get('/blog/'), '/blog', status_code=301)

    def test_read_only(self):
        self.assertEqual(self.client.post('/blog').status_code, 405)


class TrackingTests(PageTestCase):
    def test_every_link_of_a_page_is_an_umami_event(self):
        make_post('artigo', body_markdown='[um](/transit) e [dois](https://example.com/x?token=1)')
        make_post('outro')
        for path in ('/blog', '/blog/artigo', '/blog/nada'):
            html = self.client.get(path).content.decode()
            links = re.findall(r'<a [^>]*>', html)
            untracked = [a for a in links if 'data-umami-event=' not in a and '"/settings"' not in a]
            self.assertEqual(untracked, [], path)
        self.assertIn('data-umami-event-target="example.com/x"', self.get('/blog/artigo'))

    @override_settings(UMAMI_WEBSITE_ID='')
    def test_can_be_switched_off(self):
        self.assertNotIn('umami.sousadev.com', self.get('/blog'))


class MarkdownTests(SimpleTestCase):
    def render(self, source: str) -> str:
        return render_markdown(source, slug='x')

    def test_html_is_never_passed_through(self):
        html = self.render('<script>alert(1)</script>\n\n<img src=x onerror=alert(1)> <iframe src="//x"></iframe>')
        self.assertNotRegex(html, r'<(script|img|iframe)')

    def test_only_safe_links(self):
        for url in (
            'javascript:alert(1)', 'JaVaScRiPt:alert(1)', '&#106;avascript:alert(1)',
            'data:text/html,x', 'vbscript:x', 'file:///etc/passwd', '<java script:alert(1)>',
        ):
            self.assertNotIn('<a ', self.render(f'[x]({url})'), url)
            self.assertNotIn('<img', self.render(f'![x]({url})'), url)
        for url in ('https://a.pt/x:y', 'http://a.pt', 'mailto:a@b.pt', '/transit?a=b:c', '#topo', 'outro'):
            self.assertIn(f'href="{url}"', self.render(f'[x]({url})'))

    def test_a_malformed_link_does_not_break_the_page(self):
        for url in ('http://[x', 'http://[x]', 'http://a\u2100b/', 'http://a:b'):
            self.assertIn('x', self.render(f'[x]({url})'), url)

    def test_tables_images_and_headings(self):
        self.assertIn('<table>', self.render('|a|b|\n|-|-|\n|1|2|'))
        self.assertIn('loading="lazy"', self.render('![alt](https://a.pt/x.png)'))
        self.assertEqual(self.render('# Um').strip(), '<h2>Um</h2>')
