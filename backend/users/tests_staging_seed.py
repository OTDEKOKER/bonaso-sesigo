"""Validation for the ``seed_staging`` management command.

This is the "safe static validation" for the staging prep: it runs the seed in the
isolated test database (never production) and then asserts the thing the brief insists
on — that **account creation is not treated as proof of permission**. For each seeded
role we assert the *effective* backend verdict from the real permission helpers, and we
assert the structural wiring (hierarchy, targets, assignments) and idempotency.
"""
from __future__ import annotations

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from organizations.access import (
    is_organization_admin, is_data_entry_user,
    can_submit_aggregates, can_review_aggregates, can_approve_aggregates,
)
from users.permissions import user_can_act

User = get_user_model()


class SeedStagingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_staging", "--confirm")

    def _user(self, username):
        return User.objects.get(username=username)

    # --- accounts exist with the right role/org -----------------------------
    def test_five_role_accounts_created(self):
        roles = dict(User.objects.filter(username__startswith="stg_").values_list("username", "role"))
        self.assertEqual(roles, {
            "stg_admin": "admin", "stg_manager": "manager", "stg_officer": "officer",
            "stg_collector": "collector", "stg_client": "client",
        })
        self.assertIsNone(self._user("stg_admin").organization)
        self.assertEqual(self._user("stg_collector").organization.code, "STG-SUB-A1")

    # --- account creation is NOT proof of permission (effective verdicts) ---
    def test_effective_permissions_per_role(self):
        admin, mgr, off, col, cli = (self._user(u) for u in
                                     ("stg_admin", "stg_manager", "stg_officer", "stg_collector", "stg_client"))

        # app-admin is role/superuser, never is_staff alone
        self.assertTrue(is_organization_admin(admin))
        for u in (mgr, off, col, cli):
            self.assertFalse(is_organization_admin(u), f"{u.role} must not be app-admin")

        # PII / data-entry: everyone except client
        for u in (admin, mgr, off, col):
            self.assertTrue(is_data_entry_user(u), f"{u.role} should access data")
        self.assertFalse(is_data_entry_user(cli), "client must NOT access respondent PII")

        # submit: admin/manager/officer/collector; NOT client
        for u in (admin, mgr, off, col):
            self.assertTrue(can_submit_aggregates(u))
        self.assertFalse(can_submit_aggregates(cli))

        # review: admin/manager/officer; NOT collector/client
        for u in (admin, mgr, off):
            self.assertTrue(can_review_aggregates(u))
        for u in (col, cli):
            self.assertFalse(can_review_aggregates(u))

        # approve (final sign-off): admin/manager ONLY
        for u in (admin, mgr):
            self.assertTrue(can_approve_aggregates(u))
        for u in (off, col, cli):
            self.assertFalse(can_approve_aggregates(u), f"{u.role} must not approve")

    def test_module_action_gate_sample(self):
        # HasModulePermission logic: admin bypasses; client cannot 'approve' aggregates.
        admin = self._user("stg_admin")
        cli = self._user("stg_client")
        self.assertTrue(user_can_act(admin, "aggregates", "approve"))
        # client has no explicit row -> role defaults + role gates still deny approve at the
        # viewset (can_approve_aggregates False). user_can_act alone is allow-when-no-row,
        # which is why the viewset layers the role gate on top — assert that gate here:
        self.assertFalse(can_approve_aggregates(cli))

    # --- structural wiring --------------------------------------------------
    def test_hierarchy_targets_assignments_wired(self):
        from projects.models import (
            Project, ProjectOrganizationHierarchy,
            ProjectIndicatorOrganizationTarget, ProjectIndicatorAssignment,
        )
        project = Project.objects.get(code="STG-PROJ-2627")
        self.assertEqual(project.status, "active")
        self.assertFalse(project.is_training)
        # POH coord -> sub
        self.assertTrue(ProjectOrganizationHierarchy.objects.filter(
            project=project, parent_organization__code="STG-COORD-A",
            child_organization__code="STG-SUB-A1").exists())
        # per-org targets + assignments for both orgs on both indicators (2 orgs x 2 ind)
        self.assertEqual(ProjectIndicatorOrganizationTarget.objects.filter(
            project_indicator__project=project).count(), 4)
        self.assertEqual(ProjectIndicatorAssignment.objects.filter(
            project_indicator__project=project).count(), 4)
        # non-admin users assigned so scope lets them see the project
        self.assertEqual(project.assigned_users.filter(username="stg_officer").count(), 1)

    # --- idempotency --------------------------------------------------------
    def test_idempotent_rerun(self):
        before = User.objects.filter(username__startswith="stg_").count()
        from projects.models import ProjectIndicatorOrganizationTarget, Project
        t_before = ProjectIndicatorOrganizationTarget.objects.count()
        call_command("seed_staging", "--confirm")
        self.assertEqual(User.objects.filter(username__startswith="stg_").count(), before)
        self.assertEqual(ProjectIndicatorOrganizationTarget.objects.count(), t_before)
        self.assertEqual(Project.objects.filter(code="STG-PROJ-2627").count(), 1)
