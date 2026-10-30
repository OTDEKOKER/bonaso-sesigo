"""API-level Live/Training isolation for aggregates (gap-closure items 1 & 2).

Item 1 — cross-mode detail/retrieve (IDOR): a live session must get 404 for a
training aggregate id and vice-versa (the `get_queryset` training filter makes the
out-of-mode object simply not exist for that session).

Item 2 — offline-replay / cross-mode write guard: a create targeting a project of
the *other* mode is rejected at the real endpoint (never creates a row). This is
the endpoint-level counterpart to the function-level `assert_project_write_allowed`
tests in `organizations/tests_training_separation.py`.
"""
from datetime import date

from rest_framework import status
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import AccessToken

from aggregates.models import Aggregate
from indicators.models import Indicator
from organizations.models import Organization
from projects.models import Project, ProjectIndicator
from users.models import User


class AggregateModeIsolationTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            username="agg_iso_admin", email="aggiso@example.com",
            password="x", role="admin", is_superuser=True, is_staff=True,
        )
        cls.live_proj = Project.objects.create(
            name="Live P", code="AGGISO-LIVE", status="active", is_training=False,
            start_date=date(2026, 1, 1), end_date=date(2026, 12, 31), created_by=cls.admin)
        cls.train_proj = Project.objects.create(
            name="Demo P", code="AGGISO-TRAIN", status="active", is_training=True,
            start_date=date(2026, 1, 1), end_date=date(2026, 12, 31), created_by=cls.admin)
        cls.live_org = Organization.objects.create(name="Live Org", code="AGGISO-LORG", type="partner")
        cls.train_org = Organization.objects.create(name="Demo Org", code="AGGISO-TORG", type="partner")
        cls.live_proj.organizations.add(cls.live_org)
        cls.train_proj.organizations.add(cls.train_org)
        cls.live_ind = Indicator.objects.create(name="Live Ind", code="AGGISO-LIND", type="number")
        cls.train_ind = Indicator.objects.create(name="Demo Ind", code="AGGISO-TIND", type="number")
        ProjectIndicator.objects.create(project=cls.live_proj, indicator=cls.live_ind)
        ProjectIndicator.objects.create(project=cls.train_proj, indicator=cls.train_ind)
        cls.live_agg = Aggregate.objects.create(
            indicator=cls.live_ind, project=cls.live_proj, organization=cls.live_org,
            period_start=date(2026, 1, 1), period_end=date(2026, 3, 31),
            value={"total": 10}, status="approved", created_by=cls.admin)
        cls.train_agg = Aggregate.objects.create(
            indicator=cls.train_ind, project=cls.train_proj, organization=cls.train_org,
            period_start=date(2026, 1, 1), period_end=date(2026, 3, 31),
            value={"total": 5}, status="approved", created_by=cls.admin)

    def _auth(self, mode):
        token = AccessToken.for_user(self.admin)
        token["mode"] = mode
        self.client.force_authenticate(self.admin, token=token)

    # ---- Item 1: cross-mode retrieve (IDOR) --------------------------------
    def test_live_session_cannot_retrieve_training_aggregate(self):
        self._auth("live")
        self.assertEqual(self.client.get(f"/api/aggregates/{self.train_agg.id}/").status_code, 404)

    def test_training_session_cannot_retrieve_live_aggregate(self):
        self._auth("training")
        self.assertEqual(self.client.get(f"/api/aggregates/{self.live_agg.id}/").status_code, 404)

    def test_each_session_retrieves_its_own_mode(self):
        self._auth("live")
        self.assertEqual(self.client.get(f"/api/aggregates/{self.live_agg.id}/").status_code, 200)
        self._auth("training")
        self.assertEqual(self.client.get(f"/api/aggregates/{self.train_agg.id}/").status_code, 200)

    # ---- Item 2: cross-mode write guard (endpoint) -------------------------
    def _create(self, project, organization, indicator):
        return self.client.post("/api/aggregates/", {
            "indicator": indicator.id, "project": project.id, "organization": organization.id,
            "period_start": "2026-04-01", "period_end": "2026-06-30", "value": {"total": 7},
        }, format="json")

    def test_live_session_cannot_write_training_project(self):
        self._auth("live")
        before = Aggregate.objects.filter(project=self.train_proj).count()
        resp = self._create(self.train_proj, self.train_org, self.train_ind)
        self.assertNotEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(Aggregate.objects.filter(project=self.train_proj).count(), before,
                         "a live session must not create a training-project aggregate")

    def test_training_session_cannot_write_live_project(self):
        self._auth("training")
        before = Aggregate.objects.filter(project=self.live_proj).count()
        resp = self._create(self.live_proj, self.live_org, self.live_ind)
        self.assertNotEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(Aggregate.objects.filter(project=self.live_proj).count(), before,
                         "a training session must not create a live-project aggregate")

    def test_same_mode_write_allowed(self):
        # Control: a live session writing into a live project succeeds, proving the
        # rejections above are the mode guard, not a broken payload.
        self._auth("live")
        resp = self._create(self.live_proj, self.live_org, self.live_ind)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
