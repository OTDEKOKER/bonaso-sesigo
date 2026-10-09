"""Tests for the flagging/resolution improvements:

  * the review flag persists its structured reason/severity (metadata) and the
    reason reaches the submitter's notification;
  * ``affirm_correct`` lets the submitter clear a stuck-flagged record by
    asserting the value is correct (note required, value unchanged) — the record
    re-enters review as ``pending`` and the flag goes ``in_progress`` with the
    explanation attached as a comment;
  * approving a record resolves any flag still open on it;
  * ``bulk_reject`` / ``bulk_unflag`` act on many rows at once.
"""
from datetime import date

from rest_framework import status
from rest_framework.test import APITestCase

from aggregates.models import Aggregate
from flags.models import Flag, FlagComment
from indicators.models import Indicator
from messaging.models import Notification
from organizations.models import Organization
from projects.models import Project, ProjectIndicator
from users.models import User


class FlagResolutionImprovementTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name="Org", code="FRI_ORG", type="cso")
        cls.reviewer = User.objects.create_user(
            username="fri_admin", email="fri_admin@example.com",
            password="TestPass123!", role="admin", organization=cls.org,
        )
        # A distinct submitter so the status notification is actually sent
        # (the notifier skips the case where actor == submitter).
        cls.submitter = User.objects.create_user(
            username="fri_officer", email="fri_officer@example.com",
            password="TestPass123!", role="officer", organization=cls.org,
        )
        cls.project = Project.objects.create(
            name="FRI Project", code="FRI-1", status="active",
            start_date=date(2026, 1, 1), end_date=date(2026, 12, 31),
            created_by=cls.reviewer,
        )
        cls.project.organizations.add(cls.org)
        cls.indicator = Indicator.objects.create(
            name="Reached", code="FRI_IND", type="number",
            category="hiv_prevention", created_by=cls.reviewer,
        )
        ProjectIndicator.objects.create(project=cls.project, indicator=cls.indicator)
        cls.period_start = date(2026, 1, 1)
        cls.period_end = date(2026, 3, 31)

    def _make_aggregate(self, *, status_value="approved", value=None,
                        period_start=None, period_end=None):
        return Aggregate.objects.create(
            indicator=self.indicator, project=self.project, organization=self.org,
            period_start=period_start or self.period_start,
            period_end=period_end or self.period_end,
            value=value or {"total": 5}, status=status_value, created_by=self.submitter,
        )

    def _flag(self, agg, **payload):
        self.client.force_authenticate(self.reviewer)
        body = {"reason": "incorrect_data", "description": "Looks wrong", "severity": "high"}
        body.update(payload)
        resp = self.client.post(f"/api/aggregates/{agg.id}/flag/", body, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        agg.refresh_from_db()
        return resp

    def _open_or_inprogress(self, agg):
        return Flag.objects.filter(
            content_type="aggregate", object_id=agg.id,
            status__in=["open", "in_progress"],
        )

    # ---- feature 1: reason persisted + surfaced -------------------------------

    def test_flag_persists_structured_reason_and_notifies_submitter(self):
        agg = self._make_aggregate()
        self._flag(agg, reason="duplicate", description="Same as Q1", severity="medium")
        flag = Flag.objects.get(content_type="aggregate", object_id=agg.id)
        self.assertEqual((flag.metadata or {}).get("review", {}).get("reason"), "duplicate")
        self.assertEqual((flag.metadata or {}).get("review", {}).get("severity"), "medium")
        note = Notification.objects.filter(user=self.submitter, title="Aggregate flagged").first()
        self.assertIsNotNone(note)
        self.assertIn("Same as Q1", note.content)  # description carried into notice

    # ---- feature 2: submitter affirm-correct ----------------------------------

    def test_affirm_correct_requires_note(self):
        agg = self._make_aggregate()
        self._flag(agg)
        self.client.force_authenticate(self.submitter)
        resp = self.client.post(f"/api/aggregates/{agg.id}/affirm_correct/", {}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.data)
        agg.refresh_from_db()
        self.assertEqual(agg.status, "flagged")  # unchanged

    def test_affirm_correct_only_on_flagged(self):
        agg = self._make_aggregate(status_value="pending")
        self.client.force_authenticate(self.submitter)
        resp = self.client.post(
            f"/api/aggregates/{agg.id}/affirm_correct/", {"note": "ok"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.data)

    def test_affirm_correct_moves_to_pending_without_changing_value(self):
        agg = self._make_aggregate(value={"total": 7})
        self._flag(agg)
        self.client.force_authenticate(self.submitter)
        resp = self.client.post(
            f"/api/aggregates/{agg.id}/affirm_correct/",
            {"note": "Verified against the register."}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        agg.refresh_from_db()
        self.assertEqual(agg.status, "pending")          # back in review queue
        self.assertEqual(agg.value, {"total": 7})        # value untouched
        flags = self._open_or_inprogress(agg)
        self.assertTrue(flags.filter(status="in_progress").exists())
        # the justification is attached as a comment on the flag
        self.assertTrue(
            FlagComment.objects.filter(
                flag__object_id=agg.id, content__icontains="Verified against the register"
            ).exists()
        )

    def test_approve_resolves_open_flag(self):
        agg = self._make_aggregate()
        self._flag(agg)
        # submitter affirms → flag in_progress, record pending
        self.client.force_authenticate(self.submitter)
        self.client.post(
            f"/api/aggregates/{agg.id}/affirm_correct/", {"note": "correct"}, format="json")
        # reviewer approves → flag resolved, record approved
        self.client.force_authenticate(self.reviewer)
        resp = self.client.post(f"/api/aggregates/{agg.id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        agg.refresh_from_db()
        self.assertEqual(agg.status, "approved")
        self.assertFalse(self._open_or_inprogress(agg).exists())
        self.assertTrue(
            Flag.objects.filter(content_type="aggregate", object_id=agg.id, status="resolved").exists()
        )

    # ---- feature 4: bulk resolution -------------------------------------------

    def test_bulk_reject(self):
        a = self._make_aggregate(status_value="pending")
        b = self._make_aggregate(
            status_value="reviewed",
            period_start=date(2026, 4, 1), period_end=date(2026, 6, 30),
        )
        self.client.force_authenticate(self.reviewer)
        resp = self.client.post(
            "/api/aggregates/bulk_reject/", {"ids": [a.id, b.id]}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data["rejected"], 2)
        a.refresh_from_db(); b.refresh_from_db()
        self.assertEqual(a.status, "rejected")
        self.assertEqual(b.status, "rejected")

    def test_bulk_unflag_restores_to_approved_and_dismisses_flags(self):
        agg = self._make_aggregate()
        self._flag(agg)
        self.client.force_authenticate(self.reviewer)
        resp = self.client.post(
            "/api/aggregates/bulk_unflag/",
            {"ids": [agg.id], "notes": "Spot-checked, correct."}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data["unflagged"], 1)
        agg.refresh_from_db()
        self.assertEqual(agg.status, "approved")
        self.assertTrue(agg.copy_paste_verified)
        self.assertFalse(self._open_or_inprogress(agg).exists())
        self.assertTrue(
            Flag.objects.filter(content_type="aggregate", object_id=agg.id, status="dismissed").exists()
        )
