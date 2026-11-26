"""AIssue error monitoring (https://aissue.dev) for processes outside the Django request cycle.

The web process is covered by ``aissue.middleware.AIssueMiddleware`` (see ``MIDDLEWARE`` in
settings), which starts the client itself. Celery (``src/celery.py``) and the MCP server
(``mcp_server/asgi.py``) never load Django middleware, so they call :func:`init_aissue` instead.
Configuration lives in the ``AISSUE_*`` settings.
"""

from __future__ import annotations


def init_aissue():
    """Start the process-wide AIssue client from settings. Never raises; a no-op without a DSN."""
    import aissue
    from django.conf import settings

    dsn = getattr(settings, 'AISSUE_DSN', '') or None
    enabled = (
        bool(dsn)
        and getattr(settings, 'AISSUE_ENABLED', True)
        and (not settings.DEBUG or getattr(settings, 'AISSUE_LOG_IN_DEBUG', False))
    )
    return aissue.init(
        dsn,
        enabled=enabled,
        environment=getattr(settings, 'AISSUE_ENVIRONMENT', ''),
        release=getattr(settings, 'AISSUE_RELEASE', None),
    )
