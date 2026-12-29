"""Public blog pages, proxied by the webapp's nginx to saomiguelbus.com. No trailing slashes."""

from django.urls import path

from hubblog import views
from hubblog.locales import LOCALES

app_name = 'hubblog'

urlpatterns = [
    path('api/blog-hub/sync', views.sync_view, name='sync'),
    path('blog/sitemap.xml', views.sitemap_view, name='sitemap'),
]

for _locale in LOCALES:
    _root = _locale.root.lstrip('/')
    _kwargs = {'locale': _locale}
    urlpatterns += [
        path(_root, views.list_view, _kwargs),
        path(f'{_root}/', views.root_slash_view, _kwargs),
        path(f'{_root}/rss.xml', views.rss_view, _kwargs),
        path(f'{_root}/tag/<path:tag>', views.list_view, _kwargs),
        path(f'{_root}/<slug:slug>', views.post_view, _kwargs),
        path(f'{_root}/<path:rest>', views.not_found_view, _kwargs),
    ]
