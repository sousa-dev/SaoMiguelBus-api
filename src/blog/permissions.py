"""Permissions of the boilerplate blog API.

Kept free of model imports so they can be tested while the ``blog`` app is not installed.
"""

from __future__ import annotations

from rest_framework.permissions import SAFE_METHODS, IsAdminUser


class IsAdminOrReadOnly(IsAdminUser):
    """Anyone may read; only staff may write.

    Accounts are open to everyone (``/api/v3/auth/register`` and ``register-guest``), so being
    logged in is not enough to publish: post bodies are rendered as raw HTML.
    """

    def has_permission(self, request, view) -> bool:
        return request.method in SAFE_METHODS or super().has_permission(request, view)
