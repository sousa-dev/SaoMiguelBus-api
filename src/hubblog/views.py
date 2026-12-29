"""The ping endpoint and the public blog pages."""

from __future__ import annotations

import json
import logging
from collections import Counter
from math import ceil

from django.conf import settings
from django.core.paginator import InvalidPage, Paginator
from django.http import HttpRequest, HttpResponse, HttpResponsePermanentRedirect, JsonResponse
from django.template.loader import render_to_string
from django.utils.feedgenerator import Rss201rev2Feed
from django.utils.safestring import SafeString, mark_safe
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST, require_safe

from consent.services import CONSENT_POLICY_VERSION
from hubblog.locales import LOCALES, PORTUGUESE, SITE_NAME, BlogLocale, absolute, other_locale
from hubblog.markdown import render_markdown
from hubblog.models import BlogPost
from hubblog.services import SyncError, ping_is_valid, sync_posts

logger = logging.getLogger(__name__)

POSTS_PER_PAGE = 12
RSS_POSTS = 30
RELATED_POSTS = 3
WORDS_PER_MINUTE = 200
# The hub waits 60 s for the answer and nginx as well; one more post can take 15 s.
PING_TIME_LIMIT_SECONDS = 40

PUBLIC_CACHE = 'public, max-age=60'


# --- Ping ---


@csrf_exempt
@require_POST
def sync_view(request: HttpRequest) -> JsonResponse:
    if not settings.BLOG_HUB_KEY:
        return JsonResponse({'error': 'BLOG_HUB_KEY is not set'}, status=503)
    if not ping_is_valid(
        settings.BLOG_HUB_KEY,
        request.headers.get('X-Blog-Timestamp', ''),
        request.headers.get('X-Blog-Signature', ''),
        request.body,
    ):
        return JsonResponse({'error': 'invalid signature'}, status=401)
    # The pages have no server cache, so a ping that only says "a post went live" clears nothing.
    try:
        result = sync_posts(time_limit=PING_TIME_LIMIT_SECONDS)
    except SyncError as exc:
        return _sync_failed(str(exc))
    if result.errors:
        return _sync_failed('; '.join(result.errors))
    return JsonResponse({'ok': True, 'saved': result.saved, 'removed': result.removed})


def _sync_failed(reason: str) -> JsonResponse:
    logger.warning('Blog hub sync failed: %s', reason)
    return JsonResponse({'error': reason[:500]}, status=500)


# --- Pages ---


@require_safe
def list_view(request: HttpRequest, locale: BlogLocale, tag: str | None = None) -> HttpResponse:
    posts = BlogPost.objects.live().in_language(locale.code)
    tags_by_post = dict(posts.values_list('pk', 'tags'))
    if tag is not None:
        # In Python: SQLite cannot search inside a JSON list, and a blog has few posts.
        tagged = [pk for pk, tags in tags_by_post.items() if tag in tags]
        if not tagged:
            return _not_found(locale)
        posts = posts.filter(pk__in=tagged)

    try:
        page = Paginator(posts, POSTS_PER_PAGE).page(request.GET.get('page', 1))
    except InvalidPage:
        return _not_found(locale)

    texts = locale.texts
    root = locale.root if tag is None else locale.tag_path(tag)
    heading = texts['blog_heading'] if tag is None else f'{texts["tag_title"]} “{tag}”'
    title = texts['blog_title'] if tag is None else heading
    if page.number > 1:
        title = f'{title} ({texts["page"].lower()} {page.number})'
    cards = [_card(post, locale) for post in page.object_list]
    other = other_locale(locale)
    url = absolute(_page_path(root, page.number))
    context = {
        'title': title,
        'heading': heading,
        'description': texts['blog_description'],
        'canonical': url,
        'noindex': tag is not None,
        'og_type': 'website',
        'cards': cards,
        'filters': [
            {'label': name, 'count': count, 'path': locale.tag_path(name), 'active': name == tag}
            for name, count in Counter(
                name for tags in tags_by_post.values() for name in dict.fromkeys(tags)
            ).most_common()
        ],
        'tag': tag,
        'page': page,
        'newer_path': _page_path(root, page.number - 1) if page.has_previous() else None,
        'older_path': _page_path(root, page.number + 1) if page.has_next() else None,
        'other_path': other.root,
        'json_ld': _json_ld({
            '@context': 'https://schema.org',
            '@type': 'Blog',
            'name': f'{SITE_NAME} {texts["blog_heading"]}',
            'description': texts['blog_description'],
            'url': url,
            'inLanguage': locale.code,
            'publisher': _publisher(),
            'blogPost': [
                {
                    '@type': 'BlogPosting',
                    'headline': card['title'],
                    'description': card['summary'],
                    'url': absolute(card['path']),
                    'datePublished': card['published_at'].isoformat(),
                    'image': card['cover_url'] or absolute('/logo.png'),
                }
                for card in cards
            ],
        }),
    }
    if tag is None and page.number == 1:
        context['alternates'] = _alternates({each: each.root for each in LOCALES})
    return _render('hubblog/list.html', locale, context)


@require_safe
def post_view(request: HttpRequest, locale: BlogLocale, slug: str) -> HttpResponse:
    post = BlogPost.objects.live().in_language(locale.code).filter(slug=slug).first()
    if post is None:
        return _not_found(locale)

    content = post.content(locale.code)
    url = absolute(locale.post_path(slug))
    image = post.cover_url or absolute('/logo.png')
    paths = _post_paths(post)
    other = other_locale(locale)
    author = post.author_name or SITE_NAME
    words = len(content.body_markdown.split())
    context = {
        'title': content.title,
        'description': content.summary,
        'canonical': url,
        'og_type': 'article',
        'alternates': _alternates(paths),
        'post': post,
        'content': content,
        'body': render_markdown(content.body_markdown, slug=slug),
        'author': author,
        'minutes': _reading_minutes(words),
        'published_label': locale.format_date(post.published_at),
        'updated_label': locale.format_date(post.modified_at),
        'tags': [{'label': tag, 'path': locale.tag_path(tag)} for tag in post.tags],
        'related': _related(post, locale),
        'other_path': paths.get(other, other.root),
        'json_ld': _json_ld({
            '@context': 'https://schema.org',
            '@graph': [
                {
                    '@type': 'BlogPosting',
                    'headline': content.title,
                    'description': content.summary,
                    'url': url,
                    'mainEntityOfPage': url,
                    'image': image,
                    'datePublished': post.published_at.isoformat(),
                    'dateModified': post.modified_at.isoformat(),
                    'inLanguage': locale.code,
                    'keywords': post.tags,
                    'wordCount': words,
                    'author': {'@type': 'Person', 'name': author} if post.author_name else _publisher(),
                    'publisher': _publisher(),
                },
                {
                    '@type': 'BreadcrumbList',
                    'itemListElement': [
                        {'@type': 'ListItem', 'position': 1, 'name': SITE_NAME, 'item': absolute('/')},
                        {
                            '@type': 'ListItem',
                            'position': 2,
                            'name': locale.texts['blog_heading'],
                            'item': absolute(locale.root),
                        },
                        {'@type': 'ListItem', 'position': 3, 'name': content.title, 'item': url},
                    ],
                },
            ],
        }),
    }
    if post.cover_url:
        context |= {'og_image': post.cover_url, 'og_image_alt': content.cover_alt}
    return _render('hubblog/post.html', locale, context)


@require_safe
def not_found_view(request: HttpRequest, locale: BlogLocale, rest: str) -> HttpResponse:
    """Everything else under the blog, so that its 404 is never cached either."""
    return _not_found(locale)


@require_safe
def root_slash_view(request: HttpRequest, locale: BlogLocale) -> HttpResponse:
    return HttpResponsePermanentRedirect(locale.root)


@require_safe
def rss_view(request: HttpRequest, locale: BlogLocale) -> HttpResponse:
    feed = Rss201rev2Feed(
        title=f'{SITE_NAME} {locale.texts["blog_heading"]}',
        link=absolute(locale.root),
        description=locale.texts['blog_description'],
        language=locale.code,
        feed_url=absolute(locale.rss_path),
    )
    for post in BlogPost.objects.live().in_language(locale.code)[:RSS_POSTS]:
        content = post.content(locale.code)
        url = absolute(locale.post_path(post.slug))
        feed.add_item(
            title=content.title,
            link=url,
            description=content.summary,
            pubdate=post.published_at,
            updateddate=post.modified_at,
            unique_id=url,
            categories=post.tags,
        )
    return _public(HttpResponse(feed.writeString('utf-8'), content_type=feed.content_type))


@require_safe
def sitemap_view(request: HttpRequest) -> HttpResponse:
    """Every live post in every language, and the two lists, so that it is never empty."""
    entries = [
        {'loc': absolute(locale.root), 'alternates': _alternates({each: each.root for each in LOCALES})}
        for locale in LOCALES
    ]
    for post in BlogPost.objects.live():
        paths = _post_paths(post)
        entries += [
            {
                'loc': absolute(path),
                'lastmod': post.modified_at.isoformat(),
                'alternates': _alternates(paths),
            }
            for path in paths.values()
        ]
    xml = render_to_string('hubblog/sitemap.xml', {'entries': entries})
    return _public(HttpResponse(xml, content_type='application/xml; charset=utf-8'))


# --- Helpers ---


def _render(template: str, locale: BlogLocale, context: dict, status: int = 200) -> HttpResponse:
    # Rendered without the request: the project's context processors are for the other apps.
    html = render_to_string(template, {
        'site_name': SITE_NAME,
        'locale': locale,
        'other': other_locale(locale),
        'texts': locale.texts,
        'og_image': absolute('/logo.png'),
        'rss_url': absolute(locale.rss_path),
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


def _not_found(locale: BlogLocale) -> HttpResponse:
    texts = locale.texts
    response = _render('hubblog/not_found.html', locale, {
        'title': texts['not_found_title'],
        'description': texts['not_found_text'],
        'noindex': True,
        'og_type': 'website',
        'other_path': other_locale(locale).root,
    }, status=404)
    # A cached 404 would hide a post after its publish time.
    response['Cache-Control'] = 'no-store'
    return response


def _page_path(root: str, number: int) -> str:
    return root if number == 1 else f'{root}?page={number}'


def _post_paths(post: BlogPost) -> dict[BlogLocale, str]:
    """The post's page in each blog language it was written in."""
    return {locale: locale.post_path(post.slug) for locale in LOCALES if locale.code in post.languages}


def _alternates(paths: dict[BlogLocale, str]) -> list[dict[str, str]]:
    links = [{'hreflang': locale.code, 'href': absolute(path)} for locale, path in paths.items()]
    if PORTUGUESE in paths:
        links.append({'hreflang': 'x-default', 'href': absolute(paths[PORTUGUESE])})
    return links


def _reading_minutes(words: int) -> int:
    return max(1, ceil(words / WORDS_PER_MINUTE))


def _card(post: BlogPost, locale: BlogLocale) -> dict:
    content = post.content(locale.code)
    return {
        'title': content.title,
        'summary': content.summary,
        'path': locale.post_path(post.slug),
        'slug': post.slug,
        'cover_url': post.cover_url,
        'published_at': post.published_at,
        'published_label': locale.format_date(post.published_at),
        'minutes': _reading_minutes(len(content.body_markdown.split())),
    }


def _related(post: BlogPost, locale: BlogLocale) -> list[dict]:
    """The posts with the most tags in common, then the newest."""
    others = BlogPost.objects.live().in_language(locale.code).exclude(pk=post.pk)
    tags = set(post.tags)
    ranked = sorted(
        others.values_list('pk', 'tags'), key=lambda row: len(tags.intersection(row[1])), reverse=True
    )
    chosen = [pk for pk, _ in ranked[:RELATED_POSTS]]
    by_pk = others.in_bulk(chosen)
    return [_card(by_pk[pk], locale) for pk in chosen if pk in by_pk]


def _publisher() -> dict:
    return {
        '@type': 'Organization',
        'name': SITE_NAME,
        'url': absolute('/'),
        'logo': {'@type': 'ImageObject', 'url': absolute('/logo.png')},
    }


def _json_ld(data: dict) -> SafeString:
    # "<" would let a title close the script element.
    return mark_safe(json.dumps(data, ensure_ascii=False).replace('<', '\\u003c'))
