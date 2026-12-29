from django.contrib import admin

from hubblog.models import BlogPost


@admin.register(BlogPost)
class BlogPostAdmin(admin.ModelAdmin):
    """Read-only: the hub is where posts are written, and each sync overwrites this copy."""

    list_display = ('title', 'slug', 'language', 'published_at', 'updated_at', 'hub_revision')
    search_fields = ('title', 'slug')
    date_hierarchy = 'published_at'
    fieldsets = (
        (
            None,
            {
                'description': (
                    'Read-only copy. Edit, schedule and delete posts in the SousaDev blog hub '
                    '(https://api.sousadev.com): it overwrites whatever is stored here.'
                ),
                'fields': (
                    'title', 'slug', 'summary', 'language', 'tags', 'author_name',
                    'published_at', 'updated_at', 'cover_url', 'cover_alt',
                    'body_markdown', 'translations', 'hub_id', 'hub_revision',
                ),
            },
        ),
    )

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False
