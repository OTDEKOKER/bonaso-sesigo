"""Cache isolation INTEGRATION test with the real cache backend (gap-closure item 6).

`analysis.cache.tests_cache_isolation` proves the key builder separates by
(user, mode, query). This test goes further: it exercises the actual caching path
(`cached_analytics_response`) against a REAL LocMem backend, with the test-runner
cache-skip disabled (`TESTING=False`), to prove a live-cached payload is never
served to a training request. It uses an isolated in-process LocMem cache only —
never a production/Redis backend.
"""
from types import SimpleNamespace

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from analysis.cache import cached_analytics_response

LOCMEM = {"default": {
    "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    "LOCATION": "sesigo-cache-isolation-test",
}}


class _FakeQuery:
    def __init__(self, d):
        self._d = {k: (v if isinstance(v, list) else [v]) for k, v in (d or {}).items()}

    def get(self, key, default=None):
        vals = self._d.get(key)
        return vals[0] if vals else default

    def lists(self):
        return list(self._d.items())


def _req(mode, user_id=1, query=None):
    return SimpleNamespace(
        _auth={"mode": mode},
        user=SimpleNamespace(id=user_id, pk=user_id, is_superuser=False, role="officer"),
        query_params=_FakeQuery(query),
        path="/api/analysis/x/",
        META={},
    )


@override_settings(TESTING=False, CACHES=LOCMEM)
class CacheIntegrationIsolationTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_training_request_not_served_live_cached_payload(self):
        live_req = _req("live", query={"project": "1"})
        train_req = _req("training", query={"project": "1"})
        # Prime the live entry, then the training request for the SAME scope must
        # compute its own payload — not receive the cached live one.
        r_live = cached_analytics_response(live_req, "iso", lambda: {"v": "LIVE"})
        self.assertEqual(r_live.data, {"v": "LIVE"})
        r_train = cached_analytics_response(train_req, "iso", lambda: {"v": "TRAIN"})
        self.assertEqual(r_train.data, {"v": "TRAIN"},
                         "a training request must never receive the live-cached payload")

    def test_identical_request_is_served_from_cache(self):
        calls = {"n": 0}

        def produce():
            calls["n"] += 1
            return {"n": calls["n"]}

        req = _req("live", query={"project": "9"})
        first = cached_analytics_response(req, "iso2", produce)
        second = cached_analytics_response(req, "iso2", produce)
        self.assertEqual(first.data, second.data)
        self.assertEqual(calls["n"], 1, "second identical request should be served from cache")

    def test_different_user_not_shared(self):
        a = cached_analytics_response(_req("live", user_id=1, query={"p": "1"}), "iso3", lambda: {"u": 1})
        b = cached_analytics_response(_req("live", user_id=2, query={"p": "1"}), "iso3", lambda: {"u": 2})
        self.assertEqual(a.data, {"u": 1})
        self.assertEqual(b.data, {"u": 2}, "a different user must not receive another user's cached payload")

    def test_cross_mode_entries_are_independent(self):
        # Priming/overwriting one mode's entry must never surface in the other —
        # the invalidation-isolation guarantee.
        live = _req("live", query={"project": "5"})
        train = _req("training", query={"project": "5"})
        self.assertEqual(cached_analytics_response(live, "iso4", lambda: {"m": "LIVE"}).data, {"m": "LIVE"})
        self.assertEqual(cached_analytics_response(train, "iso4", lambda: {"m": "TRAIN"}).data, {"m": "TRAIN"})
        # Each mode keeps its own cached value; the other's priming did not overwrite it.
        self.assertEqual(
            cached_analytics_response(live, "iso4", lambda: {"m": "RECOMPUTE"}).data, {"m": "LIVE"})
        self.assertEqual(
            cached_analytics_response(train, "iso4", lambda: {"m": "RECOMPUTE"}).data, {"m": "TRAIN"})
