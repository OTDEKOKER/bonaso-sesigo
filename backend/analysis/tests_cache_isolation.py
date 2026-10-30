"""Regression tests: analytics cache keys are isolated by (user, mode, query).

The scoped analytics cache (``analysis.cache.build_scoped_cache_key``) and the
message-analytics key (``analysis.views._build_message_analytics_cache_key``) must
make a Live request and a Training request produce DIFFERENT keys, so a live
response can never be served from a training-cached entry (or vice versa), and
users/queries never collide. These are pure key-builder tests (no DB, no cache
backend) — they verify the leak-safety contract directly and do not depend on the
test-runner's cache-skip behaviour.
"""
from types import SimpleNamespace

from django.test import SimpleTestCase

from analysis.cache import build_scoped_cache_key
from analysis.views import _build_message_analytics_cache_key


class _FakeQuery:
    """Minimal stand-in for DRF ``request.query_params`` (QueryDict)."""
    def __init__(self, d):
        self._d = {k: (v if isinstance(v, list) else [v]) for k, v in (d or {}).items()}

    def get(self, key, default=None):
        vals = self._d.get(key)
        return vals[0] if vals else default

    def lists(self):
        return list(self._d.items())


def _req(mode, user_id=1, admin=False, query=None):
    """A request object exposing only what the key builders read."""
    return SimpleNamespace(
        _auth=({"mode": mode} if mode else None),   # token_mode() reads request._auth
        user=SimpleNamespace(id=user_id, pk=user_id, is_superuser=admin,
                             role=("admin" if admin else "officer")),
        query_params=_FakeQuery(query),
    )


class ScopedCacheKeyIsolationTests(SimpleTestCase):
    TAG = "coordinator_rollup"

    def test_live_and_training_keys_differ(self):
        live = build_scoped_cache_key(_req("live", query={"project": "1"}), self.TAG)
        training = build_scoped_cache_key(_req("training", query={"project": "1"}), self.TAG)
        self.assertNotEqual(live, training,
                            "a training request must not share a live cache entry")

    def test_different_users_differ(self):
        a = build_scoped_cache_key(_req("live", user_id=1, query={"project": "1"}), self.TAG)
        b = build_scoped_cache_key(_req("live", user_id=2, query={"project": "1"}), self.TAG)
        self.assertNotEqual(a, b)

    def test_different_queries_differ(self):
        a = build_scoped_cache_key(_req("live", query={"project": "1"}), self.TAG)
        b = build_scoped_cache_key(_req("live", query={"project": "2"}), self.TAG)
        self.assertNotEqual(a, b)

    def test_identical_inputs_match(self):
        a = build_scoped_cache_key(_req("live", query={"project": "1"}), self.TAG)
        b = build_scoped_cache_key(_req("live", query={"project": "1"}), self.TAG)
        self.assertEqual(a, b, "deterministic for identical (user, mode, query)")

    def test_admin_include_training_differs_from_plain_live(self):
        # admin include_training=true resolves to mode 'all' → a distinct key from
        # a plain live view, so the admin "see both" view can't collide with live.
        plain = build_scoped_cache_key(_req("live", admin=True, query={"project": "1"}), self.TAG)
        allm = build_scoped_cache_key(
            _req("live", admin=True, query={"project": "1", "include_training": "true"}), self.TAG)
        self.assertNotEqual(plain, allm)


class MessageAnalyticsKeyModeTests(SimpleTestCase):
    BASE = dict(user_id=1, project_id=1, coordinator_id=0, organization_id=0,
                date_from=None, date_to=None, effective_org_ids=[1, 2])

    def test_mode_changes_key(self):
        self.assertNotEqual(
            _build_message_analytics_cache_key(**self.BASE, mode="live"),
            _build_message_analytics_cache_key(**self.BASE, mode="training"),
        )

    def test_user_changes_key(self):
        other = dict(self.BASE, user_id=2)
        self.assertNotEqual(
            _build_message_analytics_cache_key(**self.BASE, mode="live"),
            _build_message_analytics_cache_key(**other, mode="live"),
        )

    def test_identical_inputs_match(self):
        self.assertEqual(
            _build_message_analytics_cache_key(**self.BASE, mode="live"),
            _build_message_analytics_cache_key(**self.BASE, mode="live"),
        )
