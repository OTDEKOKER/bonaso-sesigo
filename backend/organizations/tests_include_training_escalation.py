"""Regression tests: the admin `include_training` read exception cannot escalate.

`should_include_training` / `training_view_mode` (organizations.access) gate the only
path that returns cross-mode ("all") data. These tests pin the negative cases the
audit flagged:
  • a Training-bound token can NEVER reach "all" (even for an admin);
  • an ordinary (non-admin) Live user cannot use the exception;
  • only an admin on a Live session with include_training=true gets "all";
  • the exception is read-only (asserted at the write-guard layer in
    organizations/tests_training_separation.py — not repeated here).

Pure helper-level tests (no DB): the functions read request._auth, query_params and
user only.
"""
from types import SimpleNamespace

from django.test import SimpleTestCase

from organizations.access import should_include_training, training_view_mode


class _FakeQuery:
    def __init__(self, d):
        self._d = {k: (v if isinstance(v, list) else [v]) for k, v in (d or {}).items()}

    def get(self, key, default=None):
        vals = self._d.get(key)
        return vals[0] if vals else default

    def lists(self):
        return list(self._d.items())


def _req(mode, admin=False, query=None):
    return SimpleNamespace(
        _auth=({"mode": mode} if mode else None),
        user=SimpleNamespace(id=1, pk=1, is_superuser=admin,
                             role=("admin" if admin else "officer")),
        query_params=_FakeQuery(query),
    )


class IncludeTrainingEscalationTests(SimpleTestCase):
    def test_admin_live_can_include_training(self):
        r = _req("live", admin=True, query={"include_training": "true"})
        self.assertTrue(should_include_training(r))
        self.assertEqual(training_view_mode(r), "all")

    def test_non_admin_live_cannot_include_training(self):
        r = _req("live", admin=False, query={"include_training": "true"})
        self.assertFalse(should_include_training(r))
        self.assertEqual(training_view_mode(r), "live")

    def test_training_token_cannot_escalate_even_as_admin(self):
        # The signed training claim short-circuits the exception: an admin who is
        # inside Training Mode still gets a training-only view, never "all".
        r = _req("training", admin=True, query={"include_training": "true"})
        self.assertFalse(should_include_training(r))
        self.assertEqual(training_view_mode(r), "training")

    def test_live_without_param_is_live(self):
        r = _req("live")
        self.assertFalse(should_include_training(r))
        self.assertEqual(training_view_mode(r), "live")

    def test_missing_claim_defaults_live(self):
        # No claim (legacy token) + the param cannot force training or all.
        r = _req(None, admin=True, query={"include_training": "true"})
        # admin on an unclaimed token is treated as live → may opt into 'all' read.
        self.assertEqual(training_view_mode(r), "all")
        r2 = _req(None, admin=False)
        self.assertEqual(training_view_mode(r2), "live")
