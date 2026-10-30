"""Bulk-import Live/Training mode guard (gap-closure item 3).

`UploadViewSet.start_import` enforces that a training-mode request may only import
into a training project and a live request may never import into a training project
(uploads/views.py, "Training/live project mismatch guard"). These API tests exercise
that 403 guard directly with mode-stamped tokens.
"""
import tempfile
from datetime import date

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import AccessToken

from organizations.models import Organization
from projects.models import Project
from uploads.models import Upload
from users.models import User


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="sesigo_import_iso_"))
class ImportModeGuardTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            username="imp_admin", email="imp@example.com", password="x",
            role="admin", is_superuser=True, is_staff=True)
        cls.org = Organization.objects.create(name="Imp Org", code="IMP-ORG", type="partner")
        cls.live_proj = Project.objects.create(
            name="Live P", code="IMP-LIVE", status="active", is_training=False,
            start_date=date(2026, 1, 1), end_date=date(2026, 12, 31), created_by=cls.admin)
        cls.train_proj = Project.objects.create(
            name="Demo P", code="IMP-TRAIN", status="active", is_training=True,
            start_date=date(2026, 1, 1), end_date=date(2026, 12, 31), created_by=cls.admin)

    def setUp(self):
        self.upload = Upload.objects.create(
            name="t.xlsx", organization=self.org, created_by=self.admin,
            file=SimpleUploadedFile("t.xlsx", b"not-a-real-workbook"))

    def _auth(self, mode):
        token = AccessToken.for_user(self.admin)
        token["mode"] = mode
        self.client.force_authenticate(self.admin, token=token)

    def _start(self, project):
        # The upload endpoint uses multipart parsing (not JSON).
        return self.client.post(
            f"/api/uploads/{self.upload.id}/start_import/",
            {"queue_aggregate_review": "true", "project_id": str(project.id)},
            format="multipart")

    def test_training_session_cannot_import_into_live_project(self):
        self._auth("training")
        resp = self._start(self.live_proj)
        self.assertEqual(resp.status_code, 403, getattr(resp, "data", None))
        self.assertIn("training", str(resp.data).lower())

    def test_live_session_cannot_import_into_training_project(self):
        self._auth("live")
        resp = self._start(self.train_proj)
        self.assertEqual(resp.status_code, 403, getattr(resp, "data", None))
