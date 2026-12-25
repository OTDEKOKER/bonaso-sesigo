"""Admin include_training observability (gap-closure item 7).

When an admin uses the ``include_training`` read exception to see BOTH environments,
`should_include_training` records one ``environment_override`` audit event per
request (deduped), non-fatally, with no beneficiary PII. These tests verify the
event is written for an admin, deduped within a request, and NOT written for a
non-admin or when the exception is not invoked.
"""
from unittest.mock import patch

from rest_framework.test import APIRequestFactory
from rest_framework.request import Request
from django.test import TestCase

from audit.models import AuditEvent
from organizations.access import should_include_training
from users.models import User


class IncludeTrainingAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            username="aud_admin", email="aud@example.com", password="x",
            role="admin", is_superuser=True)
        cls.officer = User.objects.create_user(
            username="aud_off", email="audo@example.com", password="x", role="officer")

    def _req(self, user, mode="live", include=True):
        path = "/api/x/?include_training=true" if include else "/api/x/"
        r = Request(APIRequestFactory().get(path))
        r.user = user
        r._auth = {"mode": mode}
        return r

    def _override_events(self):
        return AuditEvent.objects.filter(action="environment_override")

    def test_admin_include_training_audited_once_per_request(self):
        r = self._req(self.admin)
        self.assertTrue(should_include_training(r))
        should_include_training(r)   # called again within the SAME request
        should_include_training(r)
        events = self._override_events()
        self.assertEqual(events.count(), 1, "must dedupe to one entry per request")
        ev = events.first()
        self.assertEqual(ev.actor_id, self.admin.id)
        self.assertNotIn("total", (ev.description or "").lower())  # no beneficiary data

    def test_non_admin_not_audited(self):
        r = self._req(self.officer)
        self.assertFalse(should_include_training(r))
        self.assertEqual(self._override_events().count(), 0)

    def test_no_param_not_audited(self):
        r = self._req(self.admin, include=False)
        self.assertFalse(should_include_training(r))
        self.assertEqual(self._override_events().count(), 0)

    def test_training_token_not_audited(self):
        # A training-bound token can't invoke the exception, so nothing is logged.
        r = self._req(self.admin, mode="training")
        self.assertFalse(should_include_training(r))
        self.assertEqual(self._override_events().count(), 0)
