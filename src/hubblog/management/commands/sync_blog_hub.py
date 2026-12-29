"""Copy the posts of the SousaDev blog hub by hand (pings do it on every change)."""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from hubblog.services import SyncError, sync_posts


class Command(BaseCommand):
    help = 'Sync the blog posts from the SousaDev blog hub.'

    def handle(self, *args, **options):
        if not settings.BLOG_HUB_KEY:
            raise CommandError('BLOG_HUB_KEY is not set.')
        try:
            result = sync_posts()
        except SyncError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            f'Saved {result.saved}, unchanged {result.unchanged}, removed {result.removed}.'
        )
        if result.errors:
            raise CommandError('; '.join(result.errors))
