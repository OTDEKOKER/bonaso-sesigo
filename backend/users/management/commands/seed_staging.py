"""Seed a SYNTHETIC staging dataset for interactive acceptance testing.

Creates a small, representative, **entirely synthetic** world:
  • Organisations: BONASO HQ, a Funder, one Coordinator, one Sub-grantee.
  • A global org tree (parent links) AND a per-project hierarchy (POH).
  • One active project (FY26/27-shaped) with two indicators + per-org targets.
  • Five accounts, one per real role: admin, manager, officer, collector, client.

It does **not** create respondents, interactions, or aggregate submissions — those
are entered through the UI as part of the interactive acceptance checklist (that is
the behaviour under test). Nothing here uses or resembles real participant data.

SAFETY (this command must never touch production):
  • Refuses if ``BONASO_ENVIRONMENT=LIVE``.
  • Refuses unless the context is clearly staging: ``DEBUG=True``, the test harness,
    or an explicit ``SESIGO_STAGING=1``. On a non-sqlite DB it additionally requires
    ``SESIGO_STAGING=1`` so a stray ``DEBUG`` can't be enough.
  • Writes only with ``--confirm``; ``--check`` is a no-write dry run.
  • Idempotent: re-running updates the same synthetic rows (keyed on ``STG-*`` codes
    and ``*@staging.sesigo.test`` usernames), never duplicating.

Run on staging only, e.g.:
    SESIGO_STAGING=1 python manage.py seed_staging --confirm
Dry run (safe anywhere):
    python manage.py seed_staging --check
"""
from __future__ import annotations

import os
from datetime import date

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

EMAIL_DOMAIN = "staging.sesigo.test"
DEFAULT_PASSWORD = os.environ.get("SESIGO_STAGING_PASSWORD", "StagingOnly!2026")

# org_key -> (code, name, type)
ORGS = {
    "bonaso_hq": ("STG-HQ", "STG BONASO (Headquarters)", "headquarters"),
    "funder": ("STG-FUND", "STG Funder (read-only client)", "funder"),
    "coord_a": ("STG-COORD-A", "STG Coordinator A", "ngo"),
    "sub_a1": ("STG-SUB-A1", "STG Sub-grantee A1", "partner"),
}

# username, role, org_key (None = no org), human label
ACCOUNTS = [
    ("stg_admin", "admin", None, "Platform administrator (sees everything)"),
    ("stg_manager", "manager", "bonaso_hq", "M&E Manager — reviews + approves"),
    ("stg_officer", "officer", "coord_a", "M&E Officer — reviews, cannot approve"),
    ("stg_collector", "collector", "sub_a1", "Data Collector — submits only"),
    ("stg_client", "client", "funder", "Client/Funder — read-only, no PII, no writes"),
]

INDICATORS = [
    ("STG-IND-HIV", "STG HIV tests conducted", "number"),
    ("STG-IND-COND", "STG Condoms distributed", "number"),
]


class Command(BaseCommand):
    help = "Seed a synthetic staging dataset (orgs, hierarchy, project, indicators, targets, 5 role accounts). Refuses on production."

    def add_arguments(self, parser):
        parser.add_argument("--confirm", action="store_true",
                            help="Actually write. Without this, the command refuses (use --check to preview).")
        parser.add_argument("--check", action="store_true",
                            help="Dry run: validate the guard and print the plan; write nothing.")

    # ------------------------------------------------------------------ guard
    def _guard(self) -> str:
        db = settings.DATABASES.get("default", {})
        engine = str(db.get("ENGINE", ""))
        name = str(db.get("NAME", ""))
        # The isolated test harness runs on an in-memory sqlite DB that can never
        # reach production (see core/settings_test.py). The DB *is* the protection,
        # so allow it regardless of the LIVE env marker on the host.
        if getattr(settings, "TESTING", False):
            return name
        # Real runs: hard-refuse anything that smells of production.
        env = os.environ.get("BONASO_ENVIRONMENT", "").upper()
        if env == "LIVE":
            raise CommandError("Refusing: BONASO_ENVIRONMENT=LIVE — this command never runs against live.")
        is_staging = os.environ.get("SESIGO_STAGING") == "1"
        is_debug = bool(getattr(settings, "DEBUG", False))
        if not (is_staging or is_debug):
            raise CommandError(
                "Refusing: not a staging context. Run on an isolated staging DB with "
                "SESIGO_STAGING=1 (or DEBUG=True). This protects production."
            )
        if not engine.endswith("sqlite3") and not is_staging:
            raise CommandError(
                "Refusing: non-sqlite database without SESIGO_STAGING=1. Set it explicitly "
                "on the staging host so this can never fire against a production Postgres."
            )
        return name

    # ------------------------------------------------------------------- plan
    def _print_plan(self, db_name: str):
        self.stdout.write(self.style.WARNING("DRY RUN — no changes written.\n"))
        self.stdout.write(f"Target DB: {db_name}\n")
        self.stdout.write("Would create/update (idempotent):")
        for code, name, typ in (ORGS.values()):
            self.stdout.write(f"  org    {code:12} {name} [{typ}]")
        self.stdout.write("  hierarchy: COORD-A → SUB-A1 (global parent + per-project POH)")
        self.stdout.write("  project STG-PROJ-2627 'STG Demo Project FY26/27' (active)")
        for code, name, typ in INDICATORS:
            self.stdout.write(f"  indicator {code:12} {name}")
        self.stdout.write("  per-org targets for COORD-A and SUB-A1 on each indicator")
        for username, role, org_key, label in ACCOUNTS:
            org = ORGS[org_key][0] if org_key else "(none)"
            self.stdout.write(f"  user   {username:14} role={role:9} org={org:12} — {label}")
        self.stdout.write("\nPasswords come from SESIGO_STAGING_PASSWORD (default documented in the setup plan).")

    # ------------------------------------------------------------------- seed
    @transaction.atomic
    def _seed(self):
        from django.contrib.auth import get_user_model
        from organizations.models import Organization
        from indicators.models import Indicator
        from projects.models import (
            Project, ProjectIndicator, ProjectIndicatorOrganizationTarget,
            ProjectOrganization, ProjectOrganizationHierarchy, ProjectIndicatorAssignment,
        )
        User = get_user_model()

        # 1) Organisations (+ global parent tree)
        orgs = {}
        for key, (code, name, typ) in ORGS.items():
            orgs[key], _ = Organization.objects.get_or_create(
                code=code, defaults={"name": name, "type": typ, "is_active": True},
            )
        # global tree: HQ -> Coordinator -> Sub-grantee
        orgs["coord_a"].parent = orgs["bonaso_hq"]; orgs["coord_a"].save(update_fields=["parent"])
        orgs["sub_a1"].parent = orgs["coord_a"]; orgs["sub_a1"].save(update_fields=["parent"])

        # 2) Accounts (one per role)
        users = {}
        for username, role, org_key, _label in ACCOUNTS:
            u, _ = User.objects.get_or_create(
                username=username,
                defaults={"email": f"{username}@{EMAIL_DOMAIN}"},
            )
            u.email = f"{username}@{EMAIL_DOMAIN}"
            u.role = role
            u.environment_access = "both"
            u.is_active = True
            u.organization = orgs[org_key] if org_key else None
            if role == "admin":
                u.is_staff = True  # Django-admin login convenience; app-admin comes from role, not is_staff
            u.set_password(DEFAULT_PASSWORD)
            u.save()
            users[role] = u

        # 3) Project (created_by admin), FY26/27-shaped, active, live (not training)
        project, _ = Project.objects.get_or_create(
            code="STG-PROJ-2627",
            defaults={
                "name": "STG Demo Project FY26/27",
                "status": "active",
                "funder": "STG Funder",
                "start_date": date(2026, 4, 1),
                "end_date": date(2027, 3, 31),
                "is_training": False,
                "created_by": users["admin"],
            },
        )
        # scope: non-admin users must be assigned to see the project
        project.organizations.add(orgs["bonaso_hq"], orgs["coord_a"], orgs["sub_a1"], orgs["funder"])
        project.assigned_users.add(users["manager"], users["officer"], users["collector"], users["client"])

        # 4) Per-project membership + hierarchy (POH)
        po_coord, _ = ProjectOrganization.objects.get_or_create(
            project=project, organization=orgs["coord_a"],
            defaults={"role": "coordinator", "is_coordinator": True, "is_implementer": False, "is_active": True},
        )
        ProjectOrganization.objects.get_or_create(
            project=project, organization=orgs["sub_a1"],
            defaults={"role": "sub_grantee", "is_sub_grantee": True, "is_implementer": True,
                      "is_active": True, "parent_assignment": po_coord},
        )
        ProjectOrganizationHierarchy.objects.get_or_create(
            project=project, parent_organization=orgs["coord_a"], child_organization=orgs["sub_a1"],
            defaults={"is_active": True},
        )

        # 5) Indicators + per-project config + per-org targets + assignments
        for code, name, typ in INDICATORS:
            ind, _ = Indicator.objects.get_or_create(
                code=code, defaults={"name": name, "type": typ, "is_active": True},
            )
            pi, _ = ProjectIndicator.objects.get_or_create(
                project=project, indicator=ind,
                defaults={"q1_target": 100, "q2_target": 100, "q3_target": 100, "q4_target": 100,
                          "target_value": 400},
            )
            for org, q in ((orgs["coord_a"], 60), (orgs["sub_a1"], 40)):
                ProjectIndicatorOrganizationTarget.objects.get_or_create(
                    project_indicator=pi, organization=org,
                    defaults={"q1_target": q, "q2_target": q, "q3_target": q, "q4_target": q,
                              "target_value": q * 4},
                )
                ProjectIndicatorAssignment.objects.get_or_create(
                    project_indicator=pi, organization=org,
                    defaults={"is_active": True},
                )

        return {
            "orgs": {k: v.code for k, v in orgs.items()},
            "project": project.code,
            "indicators": [c for c, _n, _t in INDICATORS],
            "accounts": [(u.username, u.role, (u.organization.code if u.organization else None)) for u in users.values()],
            "password_source": "SESIGO_STAGING_PASSWORD",
        }

    # ----------------------------------------------------------------- report
    def _report(self, summary):
        self.stdout.write(self.style.SUCCESS("\nStaging seed complete (synthetic data only).\n"))
        self.stdout.write(f"Project: {summary['project']}  Indicators: {', '.join(summary['indicators'])}")
        self.stdout.write("Accounts (password = $SESIGO_STAGING_PASSWORD):")
        for username, role, org in summary["accounts"]:
            self.stdout.write(f"  {username:14} role={role:9} org={org}")
        self.stdout.write(self.style.WARNING(
            "\nReminder: verify EACH account's real permissions (backend API + frontend) — "
            "account existence is not proof. See role-acceptance-checklist.md."
        ))

    # ---------------------------------------------------------------- handle
    def handle(self, *args, **opts):
        db_name = self._guard()
        if opts["check"]:
            self._print_plan(db_name)
            return
        if not opts["confirm"]:
            raise CommandError("Add --confirm to write, or --check for a dry run.")
        summary = self._seed()
        self._report(summary)
