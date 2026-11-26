"""The Celery broker dependencies must be importable together and agree on versions.

Regression for AIssue #18005: an unpinned kombu (5.7) required redis-py >= 6.1 while
requirements pinned redis 5.2.1, so Celery beat/worker raised
``kombu.exceptions.VersionMismatch`` when connecting to the Redis broker.
"""
from types import SimpleNamespace

from kombu.transport.redis import Channel


def test_kombu_redis_transport_accepts_installed_redis_py():
    # Channel._get_client is where kombu checks the redis-py version; it only reads
    # global_keyprefix, so it can be called without a live Redis connection.
    client = Channel._get_client(SimpleNamespace(global_keyprefix=None))

    assert client is not None
