"""Write access of the dormant boilerplate ``blog`` API.

The app is not installed, so its views cannot be imported: the permission class is tested
directly, and the views are checked in the source.
"""

from __future__ import annotations

import ast
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import AnonymousUser, User
from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

from blog.permissions import IsAdminOrReadOnly

READS = ('GET', 'HEAD', 'OPTIONS')
WRITES = ('POST', 'PUT', 'PATCH', 'DELETE')


class BlogPermissionTests(SimpleTestCase):
    def _allowed(self, method: str, user) -> bool:
        request = APIRequestFactory().generic(method, '/blog/api/posts/')
        request.user = user
        return IsAdminOrReadOnly().has_permission(request, None)

    def test_reads_are_open(self):
        for method in READS:
            self.assertTrue(self._allowed(method, AnonymousUser()), method)

    def test_writes_refused_for_anonymous_and_ordinary_users(self):
        for method in WRITES:
            self.assertFalse(self._allowed(method, AnonymousUser()), method)
            self.assertFalse(self._allowed(method, User(username='guest')), method)

    def test_writes_accepted_for_staff(self):
        for method in WRITES:
            self.assertTrue(self._allowed(method, User(username='staff', is_staff=True)), method)

    def test_every_view_uses_it(self):
        tree = ast.parse((Path(settings.BASE_DIR) / 'blog' / 'api.py').read_text())
        views = [node for node in tree.body if isinstance(node, ast.ClassDef)]
        self.assertEqual(len(views), 4)
        for view in views:
            assigned = [
                ast.unparse(node.value)
                for node in view.body
                if isinstance(node, ast.Assign) and node.targets[0].id == 'permission_classes'
            ]
            self.assertEqual(assigned, ['[IsAdminOrReadOnly]'], view.name)
