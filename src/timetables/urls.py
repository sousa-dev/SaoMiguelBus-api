"""Public timetable pages, proxied by the webapp's nginx to saomiguelbus.com. No trailing slashes."""

from django.urls import path

from timetables import views
from timetables.locales import LOCALES

app_name = 'timetables'

urlpatterns = [path('horarios/sitemap.xml', views.sitemap_view, name='sitemap')]

for _locale in LOCALES:
    _root = _locale.root.lstrip('/')
    _kwargs = {'locale': _locale}
    urlpatterns += [
        path(_root, views.index_view, _kwargs),
        path(f'{_root}/', views.root_slash_view, _kwargs),
        path(f'{_root}/{_locale.line_segment}/<str:code>', views.line_view, _kwargs),
        path(f'{_root}/<slug:start>/<slug:end>', views.route_view, _kwargs),
        path(f'{_root}/<path:rest>', views.not_found_view, _kwargs),
    ]
