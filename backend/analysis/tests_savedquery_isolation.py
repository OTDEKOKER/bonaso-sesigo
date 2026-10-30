"""SavedQuery Live/Training isolation (gap-closure item 4).

SavedQuery has no project FK; it carries a direct ``mode`` field and
``SavedQueryViewSet.get_queryset`` applies ``apply_mode_field_filter`` (plus
per-user scoping). These tests prove list + retrieve are mode-isolated.
"""
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import AccessToken

from analysis.models import SavedQuery
from users.models import User


class SavedQueryModeIsolationTests(APITestCase):
    URL = "/api/analysis/saved-queries/"

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(
            username="sq_user", email="sq@example.com", password="x", role="officer")
        cls.live_q = SavedQuery.objects.create(user=cls.user, mode="live", name="Live Q", query_params={})
        cls.train_q = SavedQuery.objects.create(user=cls.user, mode="training", name="Train Q", query_params={})

    def _auth(self, mode):
        token = AccessToken.for_user(self.user)
        token["mode"] = mode
        self.client.force_authenticate(self.user, token=token)

    def _ids(self, resp):
        data = resp.data.get("results", resp.data) if isinstance(resp.data, dict) else resp.data
        return {row["id"] for row in data}

    def test_live_list_excludes_training(self):
        self._auth("live")
        resp = self.client.get(self.URL)
        self.assertEqual(resp.status_code, 200, resp.data)
        ids = self._ids(resp)
        self.assertIn(self.live_q.id, ids)
        self.assertNotIn(self.train_q.id, ids)

    def test_training_list_excludes_live(self):
        self._auth("training")
        resp = self.client.get(self.URL)
        self.assertEqual(resp.status_code, 200, resp.data)
        ids = self._ids(resp)
        self.assertIn(self.train_q.id, ids)
        self.assertNotIn(self.live_q.id, ids)

    def test_live_cannot_retrieve_training_savedquery(self):
        self._auth("live")
        self.assertEqual(self.client.get(f"{self.URL}{self.train_q.id}/").status_code, 404)

    def test_training_cannot_retrieve_live_savedquery(self):
        self._auth("training")
        self.assertEqual(self.client.get(f"{self.URL}{self.live_q.id}/").status_code, 404)
