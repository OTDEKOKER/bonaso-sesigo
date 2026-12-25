"""STEP 1 reproduction tests for the three approval-integrity problems.

These encode the REQUIRED post-fix behaviour and are expected to FAIL on the
current code (that is the point — they reproduce the bugs). They must not be
weakened to pass; the fix must make them pass.

A: `unflag` must only restore a *flagged* record to approved (setting the
   reviewer); it must dismiss-flags-only on an already-approved record and must
   reject (400, no change) draft/pending/reviewed/rejected.
B: a Manager must not approve data they submitted OR last changed in value;
   admins/superusers may (and it is audited as self_approved); bulk_approve skips
   the manager's own records and reports the count.
C: approving (single AND bulk) closes open/in-progress flags, and a status-only
   approval save must not let the post_save consistency check re-raise the flag.
"""
from datetime import date

from rest_framework import status
from rest_framework.test import APITestCase

import aggregates.data_quality as dq
from aggregates.models import Aggregate
from audit.models import AuditEvent
from flags.models import Flag
from indicators.models import Indicator
from organizations.models import Organization
from projects.models import Project, ProjectIndicator
from users.models import User

SELF_APPROVE_FRAGMENT = "another Manager or an admin"
Q1 = (date(2025, 1, 1), date(2025, 3, 31))
Q2 = (date(2025, 4, 1), date(2025, 6, 30))
Q3 = (date(2025, 7, 1), date(2025, 9, 30))
INCOHERENT = {"total": 100, "male": 10, "female": 10}  # leaves sum=20 != stated 100


class _Base(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name="Org", code="AI_ORG", type="cso")
        mk = lambda u, r: User.objects.create_user(
            username=u, email=f"{u}@example.com", password="TestPass123!", role=r,
            organization=cls.org,
        )
        cls.admin = mk("ai_admin", "admin")
        cls.manager1 = mk("ai_mgr1", "manager")
        cls.manager2 = mk("ai_mgr2", "manager")
        cls.officer = mk("ai_off", "officer")
        cls.project = Project.objects.create(
            name="AI Project", code="AI-1", status="active",
            start_date=date(2025, 1, 1), end_date=date(2027, 12, 31), created_by=cls.admin,
        )
        cls.project.organizations.add(cls.org)
        cls.project.assigned_users.add(cls.manager1, cls.manager2, cls.officer)
        cls.indicator = Indicator.objects.create(
            name="Reached", code="AI_IND", type="number", category="hiv_prevention",
            created_by=cls.admin,
        )
        ProjectIndicator.objects.create(project=cls.project, indicator=cls.indicator)
        # A second, unrelated org + manager for cross-org scope tests.
        cls.other_org = Organization.objects.create(name="Other", code="AI_ORG2", type="cso")
        cls.manager_other = User.objects.create_user(
            username="ai_mgr_other", email="ai_mgr_other@example.com",
            password="TestPass123!", role="manager", organization=cls.other_org,
        )

    def _agg(self, *, status_value="pending", value=None, created_by=None,
             reviewed_by=None, period=Q1):
        return Aggregate.objects.create(
            indicator=self.indicator, project=self.project, organization=self.org,
            period_start=period[0], period_end=period[1], value=value or {"total": 5},
            status=status_value, created_by=created_by or self.officer, reviewed_by=reviewed_by,
        )

    def _flag(self, agg, *, status_value="open", category=None):
        return Flag.objects.create(
            flag_type="data_quality", status=status_value, priority="high",
            title="t", description="d", content_type="aggregate", object_id=agg.id,
            organization=self.org, created_by=self.manager1,
            metadata={"category": category} if category else {},
        )

    def _open_consistency(self, agg):
        return [
            f for f in Flag.objects.filter(
                content_type="aggregate", object_id=agg.id, status__in=["open", "in_progress"])
            if (f.metadata or {}).get("category") == dq.CATEGORY_CONSISTENCY
        ]


# ─────────────────────────── Problem A: unflag ───────────────────────────────
class UnflagIntegrityTests(_Base):
    def _unflag(self, agg, actor, **body):
        self.client.force_authenticate(actor)
        return self.client.post(f"/api/aggregates/{agg.id}/unflag/", body, format="json")

    def test_unflag_on_pending_is_rejected(self):
        agg = self._agg(status_value="pending")
        resp = self._unflag(agg, self.manager1)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.data)
        agg.refresh_from_db()
        self.assertEqual(agg.status, "pending")

    def test_unflag_on_rejected_is_rejected(self):
        agg = self._agg(status_value="rejected")
        resp = self._unflag(agg, self.manager1)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.data)
        agg.refresh_from_db()
        self.assertEqual(agg.status, "rejected")

    def test_unflag_on_flagged_approves_and_sets_reviewer(self):
        agg = self._agg(status_value="flagged", created_by=self.officer)
        f = self._flag(agg)
        resp = self._unflag(agg, self.manager1, notes="verified")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        agg.refresh_from_db(); f.refresh_from_db()
        self.assertEqual(agg.status, "approved")
        self.assertEqual(agg.reviewed_by_id, self.manager1.id)   # bug: currently left empty
        self.assertIsNotNone(agg.reviewed_at)
        self.assertEqual(f.status, "dismissed")

    def test_unflag_on_approved_dismisses_flags_only(self):
        agg = self._agg(status_value="approved", created_by=self.officer, reviewed_by=self.manager2)
        f = self._flag(agg)
        resp = self._unflag(agg, self.manager1, notes="verified")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        agg.refresh_from_db(); f.refresh_from_db()
        self.assertEqual(agg.status, "approved")                 # unchanged
        self.assertEqual(agg.reviewed_by_id, self.manager2.id)   # original reviewer preserved
        self.assertEqual(f.status, "dismissed")


# ─────────────────────── Problem B: self-approval ────────────────────────────
class SelfApprovalTests(_Base):
    def _approve(self, agg, actor):
        self.client.force_authenticate(actor)
        return self.client.post(f"/api/aggregates/{agg.id}/approve/", {}, format="json")

    def test_manager_cannot_approve_own_submission(self):
        agg = self._agg(status_value="pending", created_by=self.manager1)
        resp = self._approve(agg, self.manager1)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN, resp.data)
        self.assertIn(SELF_APPROVE_FRAGMENT, str(resp.data))
        agg.refresh_from_db()
        self.assertEqual(agg.status, "pending")

    def test_manager_cannot_approve_value_they_last_changed(self):
        # created by officer, but manager1 edits the VALUE -> last changer = manager1
        agg = self._agg(status_value="approved", created_by=self.officer, value={"total": 10})
        self.client.force_authenticate(self.manager1)
        r = self.client.patch(f"/api/aggregates/{agg.id}/", {"value": {"total": 20}}, format="json")
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        agg.refresh_from_db()
        self.assertEqual(agg.status, "pending")
        resp = self._approve(agg, self.manager1)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN, resp.data)

    def test_a_different_manager_can_approve(self):
        agg = self._agg(status_value="pending", created_by=self.manager1)
        resp = self._approve(agg, self.manager2)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        agg.refresh_from_db()
        self.assertEqual(agg.status, "approved")

    def test_admin_can_self_approve_and_is_audited(self):
        agg = self._agg(status_value="pending", created_by=self.admin)
        resp = self._approve(agg, self.admin)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        agg.refresh_from_db()
        self.assertEqual(agg.status, "approved")
        ev = (AuditEvent.objects.filter(
            object_type="aggregate", object_id=str(agg.id), action="approve")
            .order_by("-created_at").first())
        self.assertIsNotNone(ev)
        self.assertIs((ev.metadata or {}).get("self_approved"), True)

    def test_bulk_approve_skips_own_records(self):
        own = self._agg(status_value="pending", created_by=self.manager1, period=Q2)
        other = self._agg(status_value="pending", created_by=self.officer, period=Q3)
        self.client.force_authenticate(self.manager1)
        resp = self.client.post("/api/aggregates/bulk_approve/",
                                {"ids": [own.id, other.id]}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        own.refresh_from_db(); other.refresh_from_db()
        self.assertEqual(own.status, "pending")          # own skipped
        self.assertEqual(other.status, "approved")       # other approved
        self.assertEqual(resp.data.get("self_approval_skipped"), 1)
        self.assertIn("approved", resp.data)             # existing field preserved

    def test_manager_cannot_unflag_own_record(self):
        agg = self._agg(status_value="flagged", created_by=self.manager1)
        self._flag(agg)
        self.client.force_authenticate(self.manager1)
        resp = self.client.post(f"/api/aggregates/{agg.id}/unflag/", {"notes": "x"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN, resp.data)
        agg.refresh_from_db()
        self.assertEqual(agg.status, "flagged")


# ───────────────────── Problem C: flags close on approval ────────────────────
class ApprovalFlagClosureTests(_Base):
    def test_single_approve_closes_open_flag(self):
        # NOTE: may already pass on this code (single approve resolves flags);
        # kept as a regression guard per the brief.
        agg = self._agg(status_value="pending", created_by=self.officer)
        f = self._flag(agg)
        self.client.force_authenticate(self.manager1)
        resp = self.client.post(f"/api/aggregates/{agg.id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        f.refresh_from_db()
        self.assertEqual(f.status, "resolved")

    def test_bulk_approve_closes_open_and_inprogress_flags(self):
        a1 = self._agg(status_value="pending", created_by=self.officer, period=Q2)
        a2 = self._agg(status_value="reviewed", created_by=self.officer, period=Q3)
        f1 = self._flag(a1, status_value="open")
        f2 = self._flag(a2, status_value="in_progress")
        self.client.force_authenticate(self.manager1)
        resp = self.client.post("/api/aggregates/bulk_approve/",
                                {"ids": [a1.id, a2.id]}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        f1.refresh_from_db(); f2.refresh_from_db()
        self.assertEqual(f1.status, "resolved")   # bulk currently leaves it open
        self.assertEqual(f2.status, "resolved")

    def test_approval_does_not_reraise_consistency_flag(self):
        with self.captureOnCommitCallbacks(execute=True):
            agg = self._agg(status_value="flagged", created_by=self.officer, value=INCOHERENT)
        # guard: our value really is incoherent, so the signal raised a consistency flag
        self.assertTrue(self._open_consistency(agg),
                        "setup: expected an open consistency flag on the incoherent value")
        self.client.force_authenticate(self.manager1)
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post(f"/api/aggregates/{agg.id}/unflag/",
                                    {"notes": "verified correct"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        agg.refresh_from_db()
        self.assertEqual(agg.status, "approved")
        # the status-only approval save must NOT let post_save re-raise the flag
        self.assertEqual(self._open_consistency(agg), [],
                         "status-only approval must not re-raise the consistency flag")

    def test_real_incoherent_value_change_still_raises(self):
        # guard that the Problem C fix does not over-suppress: a genuine value
        # change to an incoherent figure must still raise a consistency flag.
        agg = self._agg(status_value="pending", created_by=self.officer, value={"total": 5})
        self.client.force_authenticate(self.officer)
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.patch(f"/api/aggregates/{agg.id}/", {"value": INCOHERENT}, format="json")
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertTrue(self._open_consistency(agg),
                        "a real incoherent value change must raise a consistency flag")


# ───────────────── additional required matrix coverage ──────────────────────
class MoreUnflagStatusTests(_Base):
    def test_unflag_on_draft_is_rejected(self):
        agg = self._agg(status_value="draft")
        self.client.force_authenticate(self.manager1)
        resp = self.client.post(f"/api/aggregates/{agg.id}/unflag/", {}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.data)
        agg.refresh_from_db()
        self.assertEqual(agg.status, "draft")


class CrossOrgScopeTests(_Base):
    """A reviewer in an unrelated organisation can neither approve nor unflag
    another org's record (it is outside their queryset → 404)."""

    def test_other_org_manager_cannot_approve(self):
        agg = self._agg(status_value="pending", created_by=self.officer)
        self.client.force_authenticate(self.manager_other)
        resp = self.client.post(f"/api/aggregates/{agg.id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND, resp.data)
        agg.refresh_from_db()
        self.assertEqual(agg.status, "pending")

    def test_other_org_manager_cannot_unflag(self):
        agg = self._agg(status_value="flagged", created_by=self.officer)
        self._flag(agg)
        self.client.force_authenticate(self.manager_other)
        resp = self.client.post(f"/api/aggregates/{agg.id}/unflag/", {"notes": "x"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND, resp.data)
        agg.refresh_from_db()
        self.assertEqual(agg.status, "flagged")


class BulkUnflagSelfSkipTests(_Base):
    def test_bulk_unflag_skips_own_and_restores_others(self):
        own = self._agg(status_value="flagged", created_by=self.manager1, period=Q2)
        other = self._agg(status_value="flagged", created_by=self.officer, period=Q3)
        self._flag(own); self._flag(other)
        self.client.force_authenticate(self.manager1)
        resp = self.client.post("/api/aggregates/bulk_unflag/",
                                {"ids": [own.id, other.id], "notes": "ok"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        own.refresh_from_db(); other.refresh_from_db()
        self.assertEqual(own.status, "flagged")          # own skipped
        self.assertEqual(other.status, "approved")       # other restored
        self.assertEqual(resp.data.get("self_approval_skipped"), 1)
