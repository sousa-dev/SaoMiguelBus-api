"""Post bodies: Markdown to HTML that is safe to print unescaped."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from django.utils.safestring import SafeString, mark_safe
from markdown_it import MarkdownIt

_ALLOWED_SCHEMES = {'http', 'https', 'mailto'}


def _is_safe_link(url: str) -> bool:
    """Only http, https, mailto and relative links. Markdown-it has decoded entities already."""
    try:
        urlsplit(url)
    except ValueError:  # such as "http://[x"
        return False
    compact = re.sub(r'[\x00-\x20]', '', url)
    before_path = re.split(r'[/?#]', compact, maxsplit=1)[0]
    scheme, colon, _ = before_path.partition(':')
    return not colon or scheme.lower() in _ALLOWED_SCHEMES


def _render_link_open(self, tokens, idx, options, env):
    """Count clicks in Umami: only the target's host and path, which are public."""
    token = tokens[idx]
    target = urlsplit(token.attrGet('href') or '')
    token.attrSet('data-umami-event', 'blog-link-click')
    token.attrSet('data-umami-event-target', f'{target.netloc}{target.path}'[:200] or '#')
    token.attrSet('data-umami-event-post', env['slug'])
    token.attrSet('data-umami-event-location', 'body')
    return self.renderToken(tokens, idx, options, env)


def _render_image(self, tokens, idx, options, env):
    tokens[idx].attrSet('loading', 'lazy')
    return self.image(tokens, idx, options, env)


def _build() -> MarkdownIt:
    md = MarkdownIt('commonmark', {'html': False}).enable('table')
    md.validateLink = _is_safe_link
    md.add_render_rule('link_open', _render_link_open)
    md.add_render_rule('image', _render_image)
    return md


_md = _build()


def render_markdown(source: str, *, slug: str) -> SafeString:
    env = {'slug': slug}
    tokens = _md.parse(source, env)
    for token in tokens:
        if token.tag == 'h1':  # the title is the page's only h1
            token.tag = 'h2'
    return mark_safe(_md.renderer.render(tokens, _md.options, env))
