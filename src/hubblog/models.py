"""Local copy of the blog posts written in the SousaDev blog hub."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from django.db import models
from django.db.models import Q
from django.utils import timezone


@dataclass(frozen=True)
class PostContent:
    """The parts of a post that differ per language."""

    title: str
    summary: str
    body_markdown: str
    cover_alt: str


class BlogPostQuerySet(models.QuerySet):
    def live(self) -> BlogPostQuerySet:
        """Posts whose publish time has come. Every public read must start here."""
        return self.filter(published_at__lte=timezone.now())

    def in_language(self, language: str) -> BlogPostQuerySet:
        return self.filter(Q(language=language) | Q(translations__has_key=language))


class BlogPost(models.Model):
    """One post in all its languages. The hub owns every field: local edits are overwritten."""

    hub_id = models.CharField(max_length=64, unique=True)
    hub_revision = models.PositiveIntegerField()
    slug = models.SlugField(max_length=200, unique=True)
    language = models.CharField(max_length=16)
    title = models.CharField(max_length=255)
    summary = models.TextField(blank=True)
    body_markdown = models.TextField(blank=True)
    tags = models.JSONField(default=list, blank=True)
    author_name = models.CharField(max_length=255, blank=True)
    cover_url = models.URLField(max_length=500, blank=True)
    cover_alt = models.CharField(max_length=500, blank=True)
    # {"en": {"title", "summary", "body_markdown", "cover_alt"}}, without the main language.
    translations = models.JSONField(default=dict, blank=True)
    published_at = models.DateTimeField(db_index=True, help_text='May be in the future.')
    updated_at = models.DateTimeField(help_text='Last change in the hub.')

    objects = BlogPostQuerySet.as_manager()

    class Meta:
        ordering = ['-published_at', '-id']
        verbose_name = 'blog post'
        verbose_name_plural = 'blog posts (read-only, edited in the hub)'

    def __str__(self) -> str:
        return self.title

    @property
    def languages(self) -> list[str]:
        return [self.language, *(code for code in self.translations if code != self.language)]

    @property
    def modified_at(self) -> datetime:
        """A post edited before it went live was last changed, for readers, when it went live."""
        return max(self.updated_at, self.published_at)

    def content(self, language: str) -> PostContent | None:
        """The post in ``language``, or None: never another language in its place."""
        if language == self.language:
            return PostContent(self.title, self.summary, self.body_markdown, self.cover_alt)
        data = self.translations.get(language)
        if data is None:
            return None
        return PostContent(
            data['title'], data['summary'], data['body_markdown'], data['cover_alt'] or self.cover_alt
        )
