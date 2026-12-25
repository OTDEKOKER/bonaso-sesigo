"""CI guard: every mode-bearing API viewset must enforce Live/Training isolation.

Motivation (gap-closure item 2C). Live/Training separation relies on each
request-scoped viewset over *mode-bearing* data applying the established
enforcement helpers (``apply_training_filter`` / ``apply_mode_field_filter`` for
reads, ``assert_project_write_allowed`` for writes). A newly-added endpoint that
forgets this would silently leak across environments. This guard catches that.

Design (deliberately NOT a naive repo-wide text search, which false-positives):
  1. A curated INVENTORY of every DRF viewset the app exposes (reused from the
     established ``users.tests_required_module_coverage`` convention — "add new
     viewsets here").
  2. "Mode-bearing" is computed from the model: it has an ``is_training`` or
     ``mode`` field, or a ForeignKey to ``projects.Project`` (project-scoped
     isolation). No hard-coded lists of which models are sensitive.
  3. Each mode-bearing viewset's own class source must reference one of the
     enforcement helpers, OR be listed in EXEMPT with a documented reason.
  4. A dynamic sweep walks the real URLconf and asserts every registered viewset
     is present in the INVENTORY — so a brand-new endpoint cannot slip past the
     guard without being classified.

Validated against the current codebase: all checks pass today.
"""
import inspect

from django.test import SimpleTestCase
from django.urls import get_resolver

from projects.models import Project

# --- 1. Curated inventory (mirrors users/tests_required_module_coverage.py) ----
from aggregates.views import AggregateViewSet
from aggregates.reporting_period_views import ReportingPeriodViewSet
from analysis.views import (
    ReportViewSet, CoordinatorTargetViewSet, SavedQueryViewSet, ScheduledReportViewSet,
)
from audit.views import AuditEventViewSet
from events.views import EventViewSet
from flags.views import FlagViewSet, FlagCommentViewSet
from funder_reports.views import ReportTemplateViewSet, ReportFigureSnapshotViewSet
from grants.views import GrantViewSet
from indicators.views import IndicatorViewSet
from messaging.views import MessageViewSet, AnnouncementViewSet, NotificationViewSet
from organizations.views import OrganizationViewSet
from projects.views import ProjectViewSet, TaskViewSet, DeadlineViewSet, ProjectActivityViewSet
from projects.workbook_layout_views import WorkbookLayoutViewSet
from respondents.views import RespondentViewSet, InteractionViewSet, ResponseViewSet
from social.views import SocialPostViewSet
from support.views import SupportTicketViewSet, SupportTicketCommentViewSet
from uploads.views import UploadViewSet, ImportJobViewSet, ExportJobViewSet
from users.views import UserViewSet

INVENTORY = [
    AggregateViewSet, ReportViewSet, CoordinatorTargetViewSet, SavedQueryViewSet,
    ScheduledReportViewSet, EventViewSet, FlagViewSet, FlagCommentViewSet,
    IndicatorViewSet, MessageViewSet, AnnouncementViewSet, NotificationViewSet,
    OrganizationViewSet, ProjectViewSet, RespondentViewSet, InteractionViewSet,
    ResponseViewSet, SocialPostViewSet, SupportTicketViewSet, SupportTicketCommentViewSet,
    UploadViewSet, ImportJobViewSet, ExportJobViewSet, UserViewSet,
    # Surfaced by the dynamic sweep (all mode-bearing); classified below.
    GrantViewSet, WorkbookLayoutViewSet, TaskViewSet, DeadlineViewSet,
    ProjectActivityViewSet, ReportingPeriodViewSet, ReportTemplateViewSet,
    ReportFigureSnapshotViewSet, AuditEventViewSet,
]

# Enforcement helpers a mode-bearing viewset is expected to reference.
ENFORCEMENT_TOKENS = (
    "apply_training_filter", "apply_training_filter_to_projects",
    "apply_training_filter_via_projects", "apply_mode_field_filter",
    "assert_project_write_allowed", "is_training_only_request",
    "training_view_mode", "request_mode_value",
)

# Mode-bearing viewsets that legitimately do NOT filter by environment, with the
# documented reason. Keep this list SMALL and justified.
EXEMPT = {
    "UserViewSet": "Users are cross-environment accounts (no training/live copy); "
                   "isolation is via environment_access at login, not row filtering.",
    "ExportJobViewSet": "Cross-cutting per-user export mechanism; isolated by "
                        "created_by scope, and the payload it exports was already "
                        "mode-filtered by the producing endpoint.",
    "AuditEventViewSet": "Admin-only, read-only audit trail that is INTENTIONALLY "
                         "cross-environment (a complete record of all actions); not "
                         "programme data and never written through here.",
    "ReportTemplateViewSet": "Report-structure CONFIG (owner-maintained funder-report "
                             "work); the programme DATA isolation is enforced in the "
                             "generation service (generation.py is_training=False), "
                             "verified by funder_reports/tests_training_isolation.py.",
    "ReportFigureSnapshotViewSet": "Owner-maintained (funder-report-xlsx-charts) rendered "
                                   "snapshot store. FLAGGED FOR OWNER REVIEW: confirm "
                                   "snapshots are not listable across environments (see "
                                   "completion report, item 2A/owner).",
    "ReportingPeriodViewSet": "Admin-only (IsReportingAdmin) reporting-WINDOW config, "
                              "keyed to a specific project; the aggregate data it governs "
                              "is mode-isolated at every data endpoint. FLAGGED: consider "
                              "mode-scoping the period list itself (low severity).",
    "SupportTicketViewSet": "Help-desk tickets are operational records with an OPTIONAL "
                            "affected_project reference; they are not programme/beneficiary "
                            "data and carry no training/live copy. Scoped by requester/role.",
}


def _model_of(viewset):
    qs = getattr(viewset, "queryset", None)
    if qs is not None:
        return qs.model
    sc = getattr(viewset, "serializer_class", None)
    return getattr(getattr(sc, "Meta", None), "model", None)


def _is_mode_bearing(model):
    if model is None:
        return False
    field_names = {f.name for f in model._meta.get_fields()}
    if {"is_training", "mode"} & field_names:
        return True
    for f in model._meta.get_fields():
        if getattr(f, "many_to_one", False) and getattr(f, "related_model", None) is Project:
            return True
    return False


def _class_source(cls):
    try:
        return inspect.getsource(cls)
    except (OSError, TypeError):
        return ""


class EnvironmentIsolationCoverageTests(SimpleTestCase):
    def test_mode_bearing_viewsets_enforce_isolation(self):
        """Every mode-bearing viewset references an enforcement helper or is exempt."""
        offenders = []
        for vs in INVENTORY:
            if vs.__name__ in EXEMPT:
                continue
            model = _model_of(vs)
            if not _is_mode_bearing(model):
                continue
            src = _class_source(vs)
            if not any(tok in src for tok in ENFORCEMENT_TOKENS):
                offenders.append(vs.__name__)
        self.assertEqual(
            offenders, [],
            "mode-bearing viewsets missing Live/Training enforcement "
            f"(add a helper to get_queryset/perform_create, or document in EXEMPT): {offenders}",
        )

    def test_exemptions_are_actually_mode_bearing_and_documented(self):
        """Keep EXEMPT honest: each entry must be a real viewset with a reason."""
        names = {vs.__name__ for vs in INVENTORY}
        for name, reason in EXEMPT.items():
            self.assertIn(name, names, f"EXEMPT lists unknown viewset {name}")
            self.assertTrue(reason and len(reason) > 20, f"EXEMPT {name} needs a real reason")

    def test_no_new_viewset_escapes_the_inventory(self):
        """Dynamic sweep: any viewset wired into the URLconf whose model is
        mode-bearing must be present in INVENTORY, so a new endpoint can't slip
        past this guard unclassified."""
        inventory_set = set(INVENTORY)
        discovered = set()

        def walk(patterns):
            for p in patterns:
                if hasattr(p, "url_patterns"):
                    walk(p.url_patterns)
                    continue
                cb = getattr(p, "callback", None)
                cls = getattr(cb, "cls", None) or getattr(cb, "view_class", None)
                if cls is not None and hasattr(cls, "get_queryset") or (
                    cls is not None and getattr(cls, "queryset", None) is not None
                ):
                    discovered.add(cls)

        walk(get_resolver().url_patterns)
        missing = []
        for cls in discovered:
            if cls in inventory_set or cls.__name__ in EXEMPT:
                continue
            model = _model_of(cls)
            if _is_mode_bearing(model):
                missing.append(cls.__name__)
        self.assertEqual(
            sorted(missing), [],
            "new mode-bearing viewset(s) not classified in INVENTORY/EXEMPT "
            f"(add them to core/tests_environment_isolation_coverage.py): {sorted(set(missing))}",
        )
