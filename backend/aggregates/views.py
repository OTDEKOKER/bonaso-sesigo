from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from django_filters.rest_framework import DjangoFilterBackend
import django_filters
from rest_framework.filters import OrderingFilter, SearchFilter
from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django.http import HttpResponse
import csv
import json
import logging
import re
from collections import Counter
from pathlib import Path
from decimal import Decimal, InvalidOperation
from io import BytesIO

from .models import Aggregate, AggregateFact
from .pagination import AggregatePagination
from .serializers import AggregateSerializer, AggregateLightSerializer
from . import reporting_workbook as rw
from . import reporting_control


logger = logging.getLogger(__name__)


def _is_truthy(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on", "y"}
from indicators.models import Indicator
from flags.models import Flag, FlagComment
from projects.models import Project
from projects.assignment_rules import (
    disaggregation_fields_by_indicator,
    is_indicator_assigned_to_organization,
    is_organization_in_project_scope,
)
from projects.hierarchy import resolve_organization_scope_with_project_hierarchy
from respondents.models import Response as InteractionResponse
from organizations.access import get_user_organization_ids, is_organization_admin, can_review_aggregates, can_approve_aggregates, can_submit_aggregates, filter_queryset_by_org_ids, apply_training_filter, assert_project_write_allowed
from users.permissions import HasModulePermission
from projects.scope import filter_queryset_by_assigned_projects
from idempotency.mixins import IdempotentMutationMixin
from audit.recording import record_audit_event
from organizations.models import Organization
from respondents.rollups import sync_project_indicator_total
from users.models import User
from messaging.notifications import (
    AggregateNotificationContext,
    notify_aggregate_status_to_submitter,
    notify_aggregate_submitted_for_review,
)
from uploads.management.commands.import_reporting_workbook_overwrite import (
    IndicatorResolver as WorkbookIndicatorResolver,
    OrganizationResolver as WorkbookOrganizationResolver,
    get_age_band_mapping as workbook_get_age_band_mapping,
    normalize_text as workbook_normalize_text,
    snapshot_row_values as workbook_snapshot_row_values,
    row_contains_age_header as workbook_row_contains_age_header,
    SECTION_INDEX_PATTERN as WORKBOOK_SECTION_INDEX_PATTERN,
    TOTAL_COLUMNS as WORKBOOK_TOTAL_COLUMNS,
    resolve_section_age_band_mapping as workbook_resolve_section_age_band_mapping,
    is_skipped_sheet as workbook_is_skipped_sheet,
)


class AggregateFilterSet(django_filters.FilterSet):
    """Allow comma-separated status filters from the review queue UI."""

    status = django_filters.CharFilter(method="filter_status")
    organization = django_filters.CharFilter(method="filter_organization")
    coordinator = django_filters.CharFilter(method="filter_coordinator")
    include_org_descendants = django_filters.CharFilter(method="filter_include_org_descendants")
    date_from = django_filters.DateFilter(field_name="period_start", lookup_expr="gte")
    date_to = django_filters.DateFilter(field_name="period_end", lookup_expr="lte")

    class Meta:
        model = Aggregate
        fields = {
            "indicator": ["exact"],
            "project": ["exact"],
            "period_start": ["exact"],
            "period_end": ["exact"],
        }

    def _to_int(self, value):
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _org_scope_with_descendants(self, org_id: int, project_id: int | None = None):
        return list(resolve_organization_scope_with_project_hierarchy(org_id, project_id=project_id))

    def _is_truthy(self, value):
        return str(value or "").strip().lower() in {"1", "true", "yes", "y", "on"}

    def filter_status(self, queryset, name, value):
        statuses = [item.strip() for item in str(value).split(",") if item.strip()]
        if not statuses:
            return queryset
        return queryset.filter(status__in=statuses)

    def filter_organization(self, queryset, name, value):
        raw_values = [item.strip() for item in str(value or "").split(",") if item.strip()]
        org_ids = []
        for raw in raw_values or [value]:
            org_id = self._to_int(raw)
            if org_id is not None:
                org_ids.append(org_id)
        if not org_ids:
            return queryset.none()
        include_descendants = self._is_truthy(self.data.get("include_org_descendants"))
        project_id_value = self._to_int(self.data.get("project"))
        if include_descendants:
            scoped_org_ids = []
            seen = set()
            for org_id in org_ids:
                for scoped_org_id in self._org_scope_with_descendants(org_id, project_id=project_id_value):
                    if scoped_org_id in seen:
                        continue
                    seen.add(scoped_org_id)
                    scoped_org_ids.append(scoped_org_id)
            if not scoped_org_ids:
                return queryset.none()
            return queryset.filter(organization_id__in=scoped_org_ids)
        return queryset.filter(organization_id__in=org_ids)

    def filter_coordinator(self, queryset, name, value):
        coordinator_id = self._to_int(value)
        if coordinator_id is None:
            return queryset.none()
        project_id_value = self._to_int(self.data.get("project"))
        scoped_org_ids = self._org_scope_with_descendants(coordinator_id, project_id=project_id_value)
        if not scoped_org_ids:
            return queryset.none()
        return queryset.filter(organization_id__in=scoped_org_ids)

    def filter_include_org_descendants(self, queryset, name, value):
        return queryset


class AggregateViewSet(IdempotentMutationMixin, viewsets.ModelViewSet):
    """ViewSet for managing aggregate data."""

    # Outcome labels returned by :meth:`_upsert_pending_aggregate`. They drive
    # the create/update/skip/reject feedback surfaced to uploaders (IMP-1) and
    # let the upsert avoid pointless writes on identical re-submissions.
    OUTCOME_CREATED = 'created'
    OUTCOME_UPDATED = 'updated'
    OUTCOME_UNCHANGED = 'unchanged'
    OUTCOME_RESET_FROM_REVIEW = 'reset_from_review'
    # Statuses that represent human review work already done on a record. An
    # identical re-upload must NOT knock these back to ``pending`` (that would
    # discard the reviewer's decision and spam re-review notifications); a
    # *changed* re-upload still resets them but is reported separately so a
    # reviewer knows a previously-signed-off record moved.
    REVIEW_LOCKED_STATUSES = {'reviewed', 'approved'}

    # Allowed review-state transitions (audit finding P1). The protective
    # invariant is that a record may only become ``approved`` from the review
    # queue (``pending``/``reviewed``) — never straight from ``draft``,
    # ``flagged`` or ``rejected``, which would let a reviewer sign off data that
    # never passed correction. This mirrors ``bulk_approve``'s existing
    # ``status__in=['pending', 'reviewed']`` filter, so single and bulk approval
    # behave identically. Every OTHER transition stays permissive so no
    # legitimate reviewer action is broken; re-issuing the current status is an
    # idempotent no-op (handled below). NOTE: the flag-dismissal restore
    # (flagged → approved) is a distinct, Manager-only sign-off performed by the
    # ``unflag`` action, which sets ``approved`` directly and does NOT route
    # through this map — so restoring a previously-approved-then-flagged record
    # is unaffected.
    REVIEW_TRANSITIONS = {
        'pending': {'draft', 'pending', 'reviewed', 'flagged', 'rejected', 'approved'},
        'reviewed': {'draft', 'pending', 'reviewed', 'flagged', 'approved'},
        'flagged': {'draft', 'pending', 'reviewed', 'flagged', 'rejected', 'approved'},
        'rejected': {'draft', 'pending', 'reviewed', 'flagged', 'rejected', 'approved'},
        'approved': {'pending', 'reviewed'},
    }

    queryset = Aggregate.objects.all()
    serializer_class = AggregateSerializer
    pagination_class = AggregatePagination
    required_module = 'aggregates'
    permission_classes = [IsAuthenticated, HasModulePermission]
    filter_backends = [DjangoFilterBackend, OrderingFilter, SearchFilter]
    filterset_class = AggregateFilterSet
    # Server-side free-text search for the review queue (?search=). Matches the
    # indicator code/name, the org/project name and the notes so the queue can be
    # filtered authoritatively on the server instead of over one loaded page.
    search_fields = [
        'indicator__code', 'indicator__name',
        'organization__name', 'project__name', 'notes',
    ]
    ordering_fields = ['period_start', 'period_end', 'created_at']
    ordering = ['-period_start']

    def _wants_light_projection(self) -> bool:
        """True when the caller opted into the lightweight list projection
        (?light=1). Used by bulk dashboard/analytics fetches that never read
        notes or review/audit fields."""
        raw = str(self.request.query_params.get('light') or '').strip().lower()
        return raw in ('1', 'true', 'yes', 'on')

    def get_serializer_class(self):
        if self.action == 'list' and self._wants_light_projection():
            return AggregateLightSerializer
        return super().get_serializer_class()

    def _notification_context(self, aggregate: Aggregate) -> AggregateNotificationContext:
        indicator_label = (
            (getattr(aggregate.indicator, 'code', None) or '').strip()
            or (getattr(aggregate.indicator, 'name', None) or '').strip()
            or f"Indicator {aggregate.indicator_id}"
        )
        organization_name = (
            (getattr(aggregate.organization, 'name', None) or '').strip()
            or f"Organization {aggregate.organization_id}"
        )
        return AggregateNotificationContext(
            aggregate_id=int(aggregate.id),
            organization_id=int(aggregate.organization_id),
            indicator_label=indicator_label,
            organization_name=organization_name,
            period_start=aggregate.period_start.isoformat() if aggregate.period_start else '',
            period_end=aggregate.period_end.isoformat() if aggregate.period_end else '',
        )

    def _notify_pending_submission(self, aggregate: Aggregate) -> None:
        notify_aggregate_submitted_for_review(
            context=self._notification_context(aggregate),
            actor=self.request.user,
        )

    def _notify_status_change(self, aggregate: Aggregate, status_value: str, *, detail: str | None = None) -> None:
        notify_aggregate_status_to_submitter(
            context=self._notification_context(aggregate),
            actor=self.request.user,
            submitter=aggregate.created_by,
            status_value=status_value,
            detail=detail,
        )

    def _record_aggregate_change(self, aggregate, *, outcome, previous_status, old_value, source):
        """Append one audit row for a programme-data write (IMP-1 audit trail).

        Records the full before/after picture every reporting investigation
        needs — old value, new value, previous status, new status, the acting
        user (via ``request``), the timestamp (``AuditEvent.created_at``) and the
        ``source`` of the change (single edit, bulk, workbook import, …) — so the
        Pending→Reviewed→Approved→(change)→Pending lifecycle of approved data is
        fully reconstructable. No row is written for a no-op ``unchanged`` write.
        """
        if outcome == self.OUTCOME_UNCHANGED:
            return
        record_audit_event(
            action='create' if outcome == self.OUTCOME_CREATED else 'update',
            request=self.request,
            object_type='aggregate',
            object_id=aggregate.id,
            organization=aggregate.organization,
            project=aggregate.project,
            description=(
                f'Aggregate {aggregate.id} {outcome} via {source} '
                f'(status {previous_status or "new"} → {aggregate.status}).'
            ),
            metadata={
                'indicator_id': aggregate.indicator_id,
                'outcome': outcome,
                'source': source,
                'previous_status': previous_status,
                'new_status': aggregate.status,
                'old_value': old_value,
                'new_value': aggregate.value,
            },
        )

    def _resolve_open_correction_flags(self, aggregate, *, note):
        """Close open data-quality flags once a flagged aggregate's value has been
        corrected and resubmitted (status → ``pending``).

        Without this, correcting a flagged record moves it back into the review
        queue but leaves its ``open`` flag dangling forever — the record never
        cleanly "proceeds to the next step" and keeps showing as flagged in the
        Flags / Data-Quality views. Consistency (coherence) flags are owned by the
        save-time signal, which re-raises them if the corrected value is still
        internally inconsistent, so they are skipped here. Never blocks the write.
        """
        try:
            from . import data_quality as dq

            open_flags = Flag.objects.filter(
                content_type='aggregate', object_id=aggregate.id, status='open',
            )
            for flag in open_flags:
                if (flag.metadata or {}).get('category') == dq.CATEGORY_CONSISTENCY:
                    continue  # owned by the coherence signal
                flag.status = 'resolved'
                flag.resolution_notes = note
                flag.resolved_at = timezone.now()
                flag.resolved_by = self.request.user
                flag.save(update_fields=[
                    'status', 'resolution_notes', 'resolved_at', 'resolved_by', 'updated_at',
                ])
        except Exception:  # flag bookkeeping must never break the primary write
            logger.exception(
                "Correction flag auto-resolve failed for aggregate %s",
                getattr(aggregate, 'pk', None),
            )

    def _resolve_flags_on_approval(self, aggregate):
        """Close any flag still open/in-progress on a record at approval time.

        A reviewer may approve a record whose value was affirmed-correct by the
        submitter (``affirm_correct``) rather than edited, so the flag was never
        auto-resolved by ``_resolve_open_correction_flags``. Approving is the
        reviewer accepting the record, so its flags are resolved here. Unlike the
        correction path this does NOT skip consistency flags: approval is an
        explicit human sign-off that supersedes the coherence check. Best-effort.
        """
        try:
            open_flags = Flag.objects.filter(
                content_type='aggregate',
                object_id=aggregate.id,
                status__in=['open', 'in_progress'],
            )
            for flag in open_flags:
                flag.status = 'resolved'
                flag.resolution_notes = (
                    flag.resolution_notes or 'Resolved on approval of the record.'
                )
                flag.resolved_at = timezone.now()
                flag.resolved_by = self.request.user
                flag.save(update_fields=[
                    'status', 'resolution_notes', 'resolved_at', 'resolved_by', 'updated_at',
                ])
        except Exception:  # flag bookkeeping must never break the approval
            logger.exception(
                "Flag resolve-on-approval failed for aggregate %s",
                getattr(aggregate, 'pk', None),
            )

    def get_queryset(self):
        queryset = Aggregate.objects.select_related(
            'indicator', 'project', 'organization', 'created_by', 'reviewed_by'
        )
        user = self.request.user

        # Exclude training-project aggregates from all live views by default.
        # Admin users may opt-in with ?include_training=true.
        queryset = apply_training_filter(queryset, self.request, project_lookup="project")

        if is_organization_admin(user):
            return queryset
        # Project-assignment gate: non-admins only see aggregates for projects
        # they are assigned to (project hierarchy / org scope is layered on top
        # via the filter backends when a project is selected).
        queryset = filter_queryset_by_assigned_projects(queryset, user, 'project_id')
        # Scope to the user's org subtree. When a single project is in scope,
        # resolve the subtree through THAT project's hierarchy (own + descendants)
        # — coordinator↔sub-grantee membership differs per project — matching the
        # project-aware coordinator/organization filters. Falls back to the global
        # tree when browsing across projects (no single project selected).
        org_ids = get_user_organization_ids(user, project_id=self._request_project_id())
        if org_ids:
            return filter_queryset_by_org_ids(queryset, 'organization_id', org_ids)
        return Aggregate.objects.none()

    def _request_project_id(self):
        raw = self.request.query_params.get('project')
        try:
            return int(raw) if raw not in (None, '') else None
        except (TypeError, ValueError):
            return None

    def _allowed_org_ids_for_user(self, project=None):
        user = self.request.user
        if is_organization_admin(user):
            return None
        # For writes, scope by the target project's hierarchy so a coordinator
        # M&E officer may submit for any sub-grantee beneath them in THAT project.
        return set(get_user_organization_ids(user, project=project) or [])

    def _assert_write_scope(self, *, project, organization, indicator=None):
        user = self.request.user
        # Role gate: only data-handling roles may write aggregates. Clients are
        # read/external stakeholders — scope (org-in-project + indicator
        # assignment) must never on its own authorize a write.
        if not can_submit_aggregates(user):
            raise PermissionDenied('Your role does not permit submitting aggregate data.')
        # Enforce the Sesigo Training/Live boundary before any other scope check.
        assert_project_write_allowed(self.request, project)
        # Reporting eligibility by project status (M6): a project that has been
        # archived or completed no longer accepts new submissions. Draft/active
        # projects remain writable (draft is the normal setup state).
        project_status = getattr(project, 'status', None)
        if project_status in {'archived', 'completed'}:
            raise PermissionDenied(
                f"Project '{project.name}' is {project_status} and no longer "
                "accepts new data submissions."
            )
        allowed_org_ids = self._allowed_org_ids_for_user(project=project)
        if allowed_org_ids is not None:
            if not organization or organization.id not in allowed_org_ids:
                raise PermissionDenied('You do not have permission to submit aggregates for this organization.')
            project_visible = (
                project.created_by_id == user.id
                or project.organizations.filter(id__in=allowed_org_ids).exists()
            )
            if not project_visible:
                raise PermissionDenied('You do not have permission to submit aggregates for this project.')

        if not is_organization_in_project_scope(project, organization.id):
            raise PermissionDenied('Selected organization is not assigned to the selected project.')
        if indicator is not None:
            if not is_indicator_assigned_to_organization(
                project=project,
                indicator_id=indicator.id,
                organization_id=organization.id,
            ):
                raise PermissionDenied('Selected indicator is not assigned to this organization for the project.')
    
    @staticmethod
    def _period_overlap_conflict(*, indicator, project, organization,
                                 period_start, period_end, exclude_pk=None):
        """Return an existing Aggregate whose period OVERLAPS but is not identical
        to ``[period_start, period_end]`` for the same indicator/project/org.

        Certification audit C2: coordinator rollups and dashboards sum aggregates
        by period *overlap*, so reporting the same indicator at more than one
        frequency (e.g. a monthly AND a quarterly, or a yearly that spans four
        quarters) double-counts results. Two aggregates for the same natural key
        may only coexist when their periods do not overlap (adjacent months are
        fine); an identical period is the legitimate upsert case and is excluded.
        """
        overlapping = (
            Aggregate.objects.filter(
                indicator=indicator,
                project=project,
                organization=organization,
                period_start__lte=period_end,
                period_end__gte=period_start,
            )
            .exclude(period_start=period_start, period_end=period_end)
        )
        if exclude_pk is not None:
            overlapping = overlapping.exclude(pk=exclude_pk)
        return overlapping.order_by('period_start').first()

    def _assert_no_period_overlap(self, *, indicator, project, organization,
                                  period_start, period_end, exclude_pk=None):
        """Raise ``ValidationError`` when an overlapping (different-cadence) report
        already exists for this indicator/org (C2). Safe on historical data: only
        NEW/edited writes are checked; existing rows are never mutated."""
        conflict = self._period_overlap_conflict(
            indicator=indicator, project=project, organization=organization,
            period_start=period_start, period_end=period_end, exclude_pk=exclude_pk,
        )
        if conflict is not None:
            label = getattr(indicator, 'code', None) or getattr(indicator, 'name', None) or f'Indicator {indicator.id}'
            raise ValidationError(
                f"'{label}' already has a report covering an overlapping period "
                f"({conflict.period_start} to {conflict.period_end}). Reporting the "
                "same indicator at more than one frequency (e.g. monthly and "
                "quarterly) would double-count results. Correct or remove the "
                "existing report before submitting this period."
            )

    def _early_reporting_override_requested(self) -> bool:
        """True when the caller explicitly asked to bypass the quarter-completion
        rule (superusers only — see :meth:`_assert_period_reporting_eligible`)."""
        request = getattr(self, 'request', None)
        if request is None:
            return False
        data = getattr(request, 'data', None) or {}
        params = getattr(request, 'query_params', None) or {}
        return _is_truthy(data.get('allow_early_reporting')) or _is_truthy(
            params.get('allow_early_reporting')
        )

    def _assert_period_reporting_eligible(self, *, project, organization,
                                          period_start, period_end):
        """Quarterly Reporting Control Framework runtime gate (single choke-point).

        Delegates the timing decision to the shared reporting-control service
        (:mod:`aggregates.reporting_control`): a period may only be reported after
        it has fully elapsed (quarter-completion floor) AND, when an administrator
        has configured a :class:`ReportingPeriod` for that project+quarter, only
        while that window is Open (or a Late window is active). When no period is
        configured the floor alone applies, preserving backward compatibility.

        A superuser may perform a deliberate, audited emergency override by
        sending ``allow_early_reporting=true`` alongside the submission; the
        override is recorded once per request in the audit stream. Periods that
        are already eligible pass straight through, so organisations submitting
        workbooks they already downloaded for a completed, open quarter are
        unaffected.
        """
        decision = reporting_control.evaluate_window(
            project, period_start, period_end, now=timezone.now(),
        )
        if decision.can_submit:
            return
        user = getattr(getattr(self, 'request', None), 'user', None)
        if self._early_reporting_override_requested() and getattr(user, 'is_superuser', False):
            if not getattr(self, '_early_override_audited', False):
                record_audit_event(
                    action='reporting_window_override',
                    request=self.request,
                    object_type='reporting_period',
                    object_id=decision.period_id,
                    organization=organization,
                    project=project,
                    description=(
                        'Emergency reporting-window override: accepted a report for '
                        f'period {period_start}–{period_end} while reporting was '
                        f'not permitted (state={decision.state}).'
                    ),
                    metadata={
                        'period_start': str(period_start),
                        'period_end': str(period_end),
                        'window_state': decision.state,
                        'reporting_period_id': decision.period_id,
                        'earliest_open_date': str(decision.earliest_open_date),
                    },
                )
                self._early_override_audited = True
            return
        raise ValidationError(decision.message)

    @staticmethod
    def _values_equal(a, b) -> bool:
        """Order-insensitive equality for aggregate JSON ``value`` payloads.

        The capture UI, workbook import and validator all normalise values
        (whole floats → int), so a canonical JSON dump is a reliable identity
        check for "did this re-submission actually change anything".
        """
        try:
            return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)
        except TypeError:
            return a == b

    def classify_upsert(self, *, indicator, project, organization, period_start, period_end, value, notes=""):
        """Predict the outcome of an upsert without writing — powers dry-run.

        Returns one of the ``OUTCOME_*`` labels.
        """
        existing = Aggregate.objects.filter(
            indicator=indicator, project=project, organization=organization,
            period_start=period_start, period_end=period_end,
        ).first()
        if existing is None:
            return self.OUTCOME_CREATED
        if self._values_equal(existing.value, value) and (notes or "") == (existing.notes or ""):
            return self.OUTCOME_UNCHANGED
        if existing.status in self.REVIEW_LOCKED_STATUSES:
            return self.OUTCOME_RESET_FROM_REVIEW
        return self.OUTCOME_UPDATED

    def _upsert_pending_aggregate(
        self,
        *,
        indicator,
        project,
        organization,
        period_start,
        period_end,
        value,
        notes,
        source='api',
        skip_unchanged=True,
        enforce_period_exclusivity=True,
        enforce_quarter_completion=True,
    ):
        """Idempotent upsert of one pending aggregate on its natural key.

        Returns ``(aggregate, outcome)`` where ``outcome`` is an ``OUTCOME_*``
        label. When ``skip_unchanged`` and the incoming payload is byte-identical
        to the stored record, the write is skipped entirely so an identical
        re-upload (offline replay, double-click, re-sent file) never resets the
        review status, re-fires notifications or churns the derived fact rows.

        Permanent best-practice rule (IMP-1): a *real* change to an existing
        record always returns it to ``pending`` — the prior approval applied to
        the prior value only — and an audit row capturing the before/after is
        written here so every write path (single, bulk, workbook import, future
        importers) is consistent without each caller re-implementing it.
        """
        existing = Aggregate.objects.filter(
            indicator=indicator,
            project=project,
            organization=organization,
            period_start=period_start,
            period_end=period_end,
        ).first()

        if (
            existing is not None
            and skip_unchanged
            and self._values_equal(existing.value, value)
            and (notes or "") == (existing.notes or "")
        ):
            return existing, self.OUTCOME_UNCHANGED

        # Quarter-completion rule: block reporting on a period that has not yet
        # fully elapsed. Only NEW records are gated — an ``existing`` row can
        # only exist for a period that was legitimately open when it was created,
        # so re-submitting/editing an in-flight report (e.g. a workbook already
        # downloaded for a completed quarter) is never blocked.
        if enforce_quarter_completion and existing is None:
            self._assert_period_reporting_eligible(
                project=project, organization=organization,
                period_start=period_start, period_end=period_end,
            )

        # C2: never let a second reporting cadence overlap an existing report for
        # the same indicator/org (would double-count in rollups). The identical
        # period is the upsert target and is excluded by the conflict query.
        if enforce_period_exclusivity:
            self._assert_no_period_overlap(
                indicator=indicator, project=project, organization=organization,
                period_start=period_start, period_end=period_end,
            )

        previous_status = existing.status if existing else None
        old_value = existing.value if existing else None
        aggregate, created = Aggregate.objects.update_or_create(
            indicator=indicator,
            project=project,
            organization=organization,
            period_start=period_start,
            period_end=period_end,
            defaults={
                'value': value,
                'notes': notes or "",
                'status': 'pending',
                'reviewed_at': None,
                'reviewed_by': None,
                'created_by': self.request.user,
            },
        )
        if previous_status == 'approved':
            sync_project_indicator_total(aggregate.project_id, aggregate.indicator_id)

        if created:
            outcome = self.OUTCOME_CREATED
        elif previous_status in self.REVIEW_LOCKED_STATUSES:
            outcome = self.OUTCOME_RESET_FROM_REVIEW
        else:
            outcome = self.OUTCOME_UPDATED

        self._record_aggregate_change(
            aggregate, outcome=outcome, previous_status=previous_status,
            old_value=old_value, source=source,
        )
        # A real correction to a flagged record clears its standing flag so it
        # leaves the correction queue cleanly and re-enters review as pending.
        if existing is not None:
            self._resolve_open_correction_flags(
                aggregate, note=f'Auto-resolved: value corrected and resubmitted via {source}.',
            )
        return aggregate, outcome

    def perform_create(self, serializer):
        validated = serializer.validated_data
        self._assert_write_scope(
            project=validated['project'],
            organization=validated['organization'],
            indicator=validated['indicator'],
        )
        aggregate, outcome = self._upsert_pending_aggregate(
            indicator=validated['indicator'],
            project=validated['project'],
            organization=validated['organization'],
            period_start=validated['period_start'],
            period_end=validated['period_end'],
            value=validated.get('value'),
            notes=validated.get('notes'),
            source='single_create',
        )
        serializer.instance = aggregate
        # An identical re-submission is a no-op: don't re-notify reviewers (the
        # audit row is skipped inside the upsert). A real change always landed
        # the record back in ``pending`` for re-review.
        if outcome != self.OUTCOME_UNCHANGED:
            self._notify_pending_submission(aggregate)

    def perform_update(self, serializer):
        instance = serializer.instance
        validated = serializer.validated_data
        next_project = validated.get('project', instance.project)
        next_organization = validated.get('organization', instance.organization)
        next_indicator = validated.get('indicator', instance.indicator)
        self._assert_write_scope(
            project=next_project,
            organization=next_organization,
            indicator=next_indicator,
        )
        # C2: editing an aggregate's key must not create an overlapping-cadence
        # duplicate for its indicator/org (exclude this row itself).
        self._assert_no_period_overlap(
            indicator=next_indicator, project=next_project, organization=next_organization,
            period_start=validated.get('period_start', instance.period_start),
            period_end=validated.get('period_end', instance.period_end),
            exclude_pk=instance.pk,
        )
        previous_status = instance.status
        old_value = instance.value

        # Permanent best-practice rule (IMP-1): a *real* change to programme data
        # invalidates any prior review/approval — the approval applied to the
        # prior value only — so the record returns to ``pending`` for re-review.
        # A no-op edit (e.g. notes only, identical value) preserves the existing
        # status so an approved record is not pointlessly bounced. This mirrors
        # _upsert_pending_aggregate so direct edit and import behave identically.
        new_value = validated.get('value', instance.value)
        key_changed = (
            next_project.id != instance.project_id
            or next_organization.id != instance.organization_id
            or next_indicator.id != instance.indicator_id
            or validated.get('period_start', instance.period_start) != instance.period_start
            or validated.get('period_end', instance.period_end) != instance.period_end
        )
        needs_rereview = key_changed or not self._values_equal(old_value, new_value)

        if needs_rereview:
            aggregate = serializer.save(status='pending', reviewed_at=None, reviewed_by=None)
        else:
            aggregate = serializer.save()

        if needs_rereview:
            self._notify_pending_submission(aggregate)
            # A real correction clears any standing flag so a flagged record
            # leaves the correction queue and re-enters review as pending.
            self._resolve_open_correction_flags(
                aggregate, note='Auto-resolved: value corrected and resubmitted.',
            )
            if previous_status in self.REVIEW_LOCKED_STATUSES:
                outcome = self.OUTCOME_RESET_FROM_REVIEW
            else:
                outcome = self.OUTCOME_UPDATED
        else:
            outcome = self.OUTCOME_UNCHANGED

        self._record_aggregate_change(
            aggregate, outcome=outcome, previous_status=previous_status,
            old_value=old_value, source='direct_edit',
        )
        if previous_status == 'approved' or aggregate.status == 'approved':
            sync_project_indicator_total(aggregate.project_id, aggregate.indicator_id)

    def perform_destroy(self, instance):
        project_id = instance.project_id
        indicator_id = instance.indicator_id
        should_sync = instance.status == 'approved'
        super().perform_destroy(instance)
        if should_sync:
            sync_project_indicator_total(project_id, indicator_id)

    def _mark_review_state(self, aggregate, status_value, *, detail=None, audit_extra=None):
        user = self.request.user
        # Officers may review, flag and reject within their org scope; only the
        # final "approved" sign-off is reserved for M&E Managers / admins.
        if status_value in {'reviewed', 'flagged', 'rejected'} and not can_review_aggregates(user):
            raise PermissionDenied('Only M&E Officers, Managers, and admins can review, flag, or reject aggregate records.')
        if status_value == 'approved' and not can_approve_aggregates(user):
            raise PermissionDenied('Only M&E Managers and admins can approve aggregate records.')
        previous_status = aggregate.status
        # Transition legality (P1). Checked AFTER the role gates so a role/scope
        # denial still surfaces as 403, not a validation error. Same-status is an
        # idempotent no-op and always allowed.
        if previous_status != status_value:
            allowed_from = self.REVIEW_TRANSITIONS.get(status_value, set())
            if previous_status not in allowed_from:
                if status_value == 'approved':
                    detail = (
                        f"Cannot approve a '{previous_status}' record. It must pass "
                        "through review (pending or reviewed) before approval."
                    )
                else:
                    detail = (
                        f"Cannot change status from '{previous_status}' to "
                        f"'{status_value}'."
                    )
                raise ValidationError(detail)
        aggregate.status = status_value
        if status_value == 'pending':
            aggregate.reviewed_at = None
            aggregate.reviewed_by = None
        else:
            aggregate.reviewed_at = timezone.now()
            aggregate.reviewed_by = self.request.user
        aggregate.save(update_fields=['status', 'reviewed_at', 'reviewed_by', 'updated_at'])
        # Approval is the clean terminal state: close any flag still open on this
        # record (e.g. one the submitter affirmed as correct rather than editing)
        # so an approved record never carries a dangling open/in-progress flag.
        if status_value == 'approved':
            self._resolve_flags_on_approval(aggregate)
        self._notify_status_change(aggregate, status_value, detail=detail)
        record_audit_event(
            action={
                'reviewed': 'review',
                'approved': 'approve',
                'rejected': 'reject',
                'flagged': 'flag',
            }.get(status_value, 'update'),
            request=self.request,
            object_type='aggregate',
            object_id=aggregate.id,
            organization=aggregate.organization,
            project=aggregate.project,
            description=f'Aggregate {aggregate.id} {status_value} (was {previous_status}).',
            metadata={'previous_status': previous_status, 'new_status': status_value, **(audit_extra or {})},
        )
        if previous_status == 'approved' or status_value == 'approved':
            sync_project_indicator_total(aggregate.project_id, aggregate.indicator_id)
        return aggregate

    def _reporting_queryset(self):
        queryset = self.filter_queryset(self.get_queryset())
        status_filter = self.request.query_params.get('status')
        if status_filter:
            statuses = [value.strip() for value in status_filter.split(',') if value.strip()]
            if statuses:
                return queryset.filter(status__in=statuses)
        return queryset.filter(status='approved')

    def _extract_total(self, value):
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, dict):
            if value.get('total') is not None:
                return float(value.get('total') or 0)
            male = float(value.get('male') or 0)
            female = float(value.get('female') or 0)
            return male + female
        return 0.0

    def _normalize_match_tokens(self, raw_value):
        values = raw_value if isinstance(raw_value, list) else [raw_value]
        tokens = set()
        for value in values:
            if value is None:
                continue
            normalized = str(value).strip().lower()
            if normalized:
                tokens.add(normalized)
        return tokens

    def _response_matches(self, response_value, operator, match_tokens):
        if not match_tokens:
            return response_value not in (None, "", [], {})

        if isinstance(response_value, list):
            response_tokens = {
                str(item).strip().lower()
                for item in response_value
                if str(item).strip()
            }
            response_text = " ".join(sorted(response_tokens))
        elif isinstance(response_value, dict):
            response_tokens = {
                str(item).strip().lower()
                for item in response_value.values()
                if str(item).strip()
            }
            response_text = json.dumps(response_value, sort_keys=True).lower()
        else:
            normalized = str(response_value).strip().lower() if response_value is not None else ""
            response_tokens = {normalized} if normalized else set()
            response_text = normalized

        if operator == 'contains':
            return any(token in response_text for token in match_tokens)
        if operator == 'not_equals':
            return not any(token in response_tokens for token in match_tokens)
        return any(token in response_tokens for token in match_tokens)

    @action(detail=False, methods=['post'])
    def generate_from_interactions(self, request):
        """Compute an aggregate from respondent interactions and optionally save it."""
        output_indicator_id = request.data.get('output_indicator')
        source_indicator_id = request.data.get('source_indicator')
        project_id = request.data.get('project')
        organization_id = request.data.get('organization')
        period_start = request.data.get('period_start')
        period_end = request.data.get('period_end')
        operator = str(request.data.get('operator') or 'equals')
        match_value = request.data.get('match_value')
        count_distinct = str(request.data.get('count_distinct') or 'respondent')
        save_rule = bool(request.data.get('save_rule', False))
        save_aggregate = bool(request.data.get('save_aggregate', False))

        if not all([output_indicator_id, source_indicator_id, project_id, organization_id, period_start, period_end]):
            return Response(
                {'detail': 'output_indicator, source_indicator, project, organization, period_start, and period_end are required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if operator not in {'equals', 'not_equals', 'contains'}:
            return Response(
                {'detail': 'operator must be equals, not_equals, or contains.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if count_distinct not in {'respondent', 'interaction'}:
            return Response(
                {'detail': 'count_distinct must be respondent or interaction.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            organization_id_int = int(organization_id)
        except (TypeError, ValueError):
            return Response({'detail': 'organization must be a valid id.'}, status=status.HTTP_400_BAD_REQUEST)

        allowed_org_ids = set(get_user_organization_ids(request.user) or [])
        if not is_organization_admin(request.user) and organization_id_int not in allowed_org_ids:
            return Response(
                {'detail': 'You do not have permission to generate aggregates for this organization.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        try:
            output_indicator = Indicator.objects.get(id=output_indicator_id)
        except Indicator.DoesNotExist:
            return Response({'detail': 'Output indicator not found.'}, status=status.HTTP_404_NOT_FOUND)

        if not Indicator.objects.filter(id=source_indicator_id).exists():
            return Response({'detail': 'Source indicator not found.'}, status=status.HTTP_404_NOT_FOUND)

        if not Project.objects.filter(id=project_id).exists():
            return Response({'detail': 'Project not found.'}, status=status.HTTP_404_NOT_FOUND)

        match_tokens = self._normalize_match_tokens(match_value)
        responses = InteractionResponse.objects.select_related(
            'interaction',
            'interaction__respondent',
        ).filter(
            indicator_id=source_indicator_id,
            interaction__project_id=project_id,
            interaction__respondent__organization_id=organization_id_int,
            interaction__date__gte=period_start,
            interaction__date__lte=period_end,
        )

        matched_responses = [
            response
            for response in responses
            if self._response_matches(response.value, operator, match_tokens)
        ]

        if count_distinct == 'interaction':
            computed = len({response.interaction_id for response in matched_responses})
        else:
            computed = len({response.interaction.respondent_id for response in matched_responses})

        aggregate_payload = None
        project = Project.objects.get(id=project_id)
        organization = Organization.objects.get(id=organization_id_int)

        self._assert_write_scope(
            project=project,
            organization=organization,
            indicator=output_indicator,
        )
        if not is_indicator_assigned_to_organization(
            project=project,
            indicator_id=int(source_indicator_id),
            organization_id=organization.id,
        ):
            return Response(
                {'detail': 'Source indicator is not assigned to this organization for the project.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if save_aggregate:
            aggregate, outcome = self._upsert_pending_aggregate(
                indicator=output_indicator,
                project=project,
                organization=organization,
                period_start=period_start,
                period_end=period_end,
                value={'total': computed},
                notes=(
                    f"Auto-calculated from source indicator {source_indicator_id} "
                    f"using operator '{operator}' and distinct-by '{count_distinct}'."
                ),
                source='interaction_recompute',
            )
            # Skip re-notifying when the recompute produced the identical value.
            if outcome != self.OUTCOME_UNCHANGED:
                self._notify_pending_submission(aggregate)
            aggregate_payload = AggregateSerializer(aggregate).data

        return Response(
            {
                'computed': computed,
                'rule': {
                    'output_indicator': int(output_indicator_id),
                    'output_indicator_code': output_indicator.code,
                    'source_indicator': int(source_indicator_id),
                    'operator': operator,
                    'match_value': match_value,
                    'count_distinct': count_distinct,
                    'project': int(project_id),
                    'organization': organization_id_int,
                    'period_start': period_start,
                    'period_end': period_end,
                    'save_rule_requested': save_rule,
                },
                'aggregate': aggregate_payload,
            }
        )
    
    @action(detail=False, methods=['get'])
    def by_indicator(self, request):
        """Get aggregates grouped by indicator."""
        indicator_id = request.query_params.get('indicator_id')
        if not indicator_id:
            return Response({'error': 'indicator_id required'}, status=400)
        
        aggregates = self._reporting_queryset().filter(indicator_id=indicator_id)
        return Response(AggregateSerializer(aggregates, many=True).data)

    @action(detail=False, methods=['post'])
    def bulk_create(self, request):
        """Bulk create aggregates."""
        project_id = request.data.get('project')
        organization_id = request.data.get('organization')
        period_start = request.data.get('period_start')
        period_end = request.data.get('period_end')
        data = request.data.get('data', [])

        if not project_id or not organization_id or not period_start or not period_end:
            return Response(
                {'error': 'project, organization, period_start, period_end required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        if not isinstance(data, list) or not data:
            return Response({'error': 'data list required'}, status=status.HTTP_400_BAD_REQUEST)

        project = Project.objects.filter(id=project_id).first()
        organization = Organization.objects.filter(id=organization_id).first()
        if not project or not organization:
            return Response({'error': 'project and organization must reference existing records'}, status=status.HTTP_400_BAD_REQUEST)
        self._assert_write_scope(project=project, organization=organization)

        results = []
        created_count = 0
        updated_count = 0
        unchanged_count = 0
        reset_from_review_count = 0
        # Detect indicators sent more than once in the same payload. update_or_create
        # makes the later row silently win; we still process them (last value
        # wins, as the user most likely intends) but report the collision so a
        # duplicated row in the source is never swallowed without a trace.
        seen_indicators = set()
        duplicate_indicators = []
        try:
            with transaction.atomic():
                for item in data:
                    raw_indicator = item.get('indicator')
                    if raw_indicator in seen_indicators:
                        duplicate_indicators.append(raw_indicator)
                    else:
                        seen_indicators.add(raw_indicator)
                    serializer = AggregateSerializer(data={
                        'indicator': item.get('indicator'),
                        'project': project_id,
                        'organization': organization_id,
                        'period_start': period_start,
                        'period_end': period_end,
                        'value': item.get('value'),
                        # notes is blank=True but not nullable; mirror single
                        # create (which omits it) so a bulk row without notes is
                        # not rejected with a spurious "may not be null" 400.
                        'notes': item.get('notes') or '',
                    })
                    serializer.is_valid(raise_exception=True)
                    validated = serializer.validated_data
                    self._assert_write_scope(
                        project=validated['project'],
                        organization=validated['organization'],
                        indicator=validated['indicator'],
                    )
                    aggregate, outcome = self._upsert_pending_aggregate(
                        indicator=validated['indicator'],
                        project=validated['project'],
                        organization=validated['organization'],
                        period_start=validated['period_start'],
                        period_end=validated['period_end'],
                        value=validated.get('value'),
                        notes=validated.get('notes'),
                        source='bulk_create',
                    )
                    if outcome == self.OUTCOME_CREATED:
                        created_count += 1
                    elif outcome == self.OUTCOME_UNCHANGED:
                        unchanged_count += 1
                    elif outcome == self.OUTCOME_RESET_FROM_REVIEW:
                        reset_from_review_count += 1
                        updated_count += 1
                    else:
                        updated_count += 1
                    # Only ping reviewers when something actually changed.
                    if outcome != self.OUTCOME_UNCHANGED:
                        self._notify_pending_submission(aggregate)
                    results.append(AggregateSerializer(aggregate).data)
        except APIException:
            # DRF exceptions carry their own correct status (PermissionDenied →
            # 403, ValidationError → 400, NotFound → 404). Let the default
            # handler render them rather than flattening every failure to 400
            # with a raw exception string. The atomic block has already rolled
            # back the partial batch.
            raise
        except Exception as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                'created': created_count,
                'updated': updated_count,
                'unchanged': unchanged_count,
                'reset_from_review': reset_from_review_count,
                'duplicate_indicators_in_payload': duplicate_indicators,
                'results': results,
            },
            status=status.HTTP_201_CREATED,
        )

    @action(detail=False, methods=['get'])
    def templates(self, request):
        """Return aggregate templates (indicator sets)."""
        project_id = request.query_params.get('project')
        organization_id = request.query_params.get('organization')
        indicators = Indicator.objects.filter(is_active=True)
        organization_id_value = None
        if organization_id not in (None, ""):
            try:
                organization_id_value = int(organization_id)
            except (TypeError, ValueError):
                organization_id_value = None

        if project_id and Project.objects.filter(id=project_id).exists():
            project = Project.objects.filter(id=project_id).first()
            indicators = indicators.filter(projects__id=project_id).distinct()
            if project is not None and organization_id_value is not None:
                assigned_ids = {
                    int(indicator_id)
                    for indicator_id in indicators.values_list('id', flat=True)
                    if is_indicator_assigned_to_organization(
                        project=project,
                        indicator_id=indicator_id,
                        organization_id=organization_id_value,
                    )
                }
                if assigned_ids:
                    indicators = indicators.filter(id__in=assigned_ids)
                else:
                    indicators = indicators.none()
            template_name = f"Project {project_id} Indicators"
        elif organization_id:
            indicators = indicators.filter(organizations__id=organization_id).distinct()
            template_name = "Organization Indicators"
        else:
            template_name = "All Indicators"

        disaggregation_fields_map = {}
        if project_id and Project.objects.filter(id=project_id).exists():
            project = Project.objects.filter(id=project_id).first()
            if project is not None:
                disaggregation_fields_map = disaggregation_fields_by_indicator(
                    project=project,
                    organization_id=organization_id_value,
                    indicator_ids=list(indicators.values_list('id', flat=True)),
                )

        payload = [{
            'id': 1,
            'name': template_name,
            'indicators': [
                {
                    'id': indicator.id,
                    'name': indicator.name,
                    'code': indicator.code,
                    'type': indicator.type,
                    'disaggregation_fields': disaggregation_fields_map.get(indicator.id, []),
                }
                for indicator in indicators
            ],
        }]
        return Response(payload)

    @action(detail=False, methods=['get'])
    def periods(self, request):
        """Distinct reporting periods for the scoped (approved) aggregates.

        Powers the Aggregates page quarter dropdown WITHOUT pulling every
        aggregate row. Previously the frontend derived the list of available
        quarters from the full downloaded dataset, which forced it to fetch all
        rows up front; this endpoint lets the browse fetch instead be scoped by
        the chosen period. It honours exactly the same org/project/coordinator
        scoping and status default (approved) as ``_reporting_queryset`` — so a
        user only ever sees periods for data they are already permitted to read.
        """
        queryset = self._reporting_queryset()
        pairs = (
            queryset.values('period_start', 'period_end')
            .distinct()
            .order_by('-period_end', '-period_start')
        )
        results = [
            {
                'period_start': row['period_start'].isoformat() if row['period_start'] else None,
                'period_end': row['period_end'].isoformat() if row['period_end'] else None,
            }
            for row in pairs
            if row['period_start'] and row['period_end']
        ]
        return Response({'count': len(results), 'results': results})

    @action(detail=False, methods=['get'], url_path='reporting-status')
    def reporting_status(self, request):
        """Read-only reporting-window status for one (project, period), for the
        organisation dashboard. The frontend uses this ONLY to display status and
        enable/disable buttons — every actual write is still independently gated
        by the same :mod:`reporting_control` service, so a tampered client can
        never bypass the rules.

        Query params: ``project`` (required) + a period selector
        (``quarter``+``fiscal_year`` or ``period_start``+``period_end``), and an
        optional ``organization`` to fold in that org's submission status.
        """
        project_id = request.query_params.get('project')
        if not project_id:
            raise ValidationError('project is required.')
        try:
            project = Project.objects.get(pk=project_id)
        except (Project.DoesNotExist, ValueError, TypeError):
            raise ValidationError('Unknown project.')

        resolved = self._resolve_period(request)
        if not resolved:
            raise ValidationError('A valid period (quarter+fiscal_year or period_start+period_end) is required.')
        _quarter, _fy, period_start, period_end, label, _ptype = resolved

        now = timezone.now()
        decision = reporting_control.evaluate_window(project, period_start, period_end, now=now)

        # Days remaining until the relevant edge (close, or late-close if late).
        days_remaining = None
        edge = decision.late_closes if decision.is_late else decision.submission_closes
        if edge is not None:
            days_remaining = max(0, (edge - now).days)

        payload = {
            'project': project.id,
            'period_start': period_start.isoformat(),
            'period_end': period_end.isoformat(),
            'period_label': label,
            'quarter': decision.quarter,
            'fiscal_year': decision.fiscal_year,
            'state': decision.state,
            'can_submit': decision.can_submit,
            'message': decision.message,
            'reporting_period_id': decision.period_id,
            'submission_opens': decision.submission_opens.isoformat() if decision.submission_opens else None,
            'submission_closes': decision.submission_closes.isoformat() if decision.submission_closes else None,
            'allow_late_reporting': decision.allow_late_reporting,
            'late_reporting_opens': decision.late_opens.isoformat() if decision.late_opens else None,
            'late_reporting_closes': decision.late_closes.isoformat() if decision.late_closes else None,
            'earliest_open_date': decision.earliest_open_date.isoformat() if decision.earliest_open_date else None,
            'days_remaining': days_remaining,
            'is_late': decision.is_late,
        }

        org_id = request.query_params.get('organization')
        if org_id:
            allowed = self._allowed_org_ids_for_user(project=project)
            if allowed is not None and int(org_id) not in allowed:
                raise PermissionDenied('You do not have access to that organization.')
            existing = list(
                Aggregate.objects.filter(
                    project=project, organization_id=org_id,
                    period_start=period_start, period_end=period_end,
                ).values_list('status', flat=True)
            )
            payload['submission'] = {
                'organization': int(org_id),
                'has_submitted': bool(existing),
                'statuses': sorted(set(existing)),
                'row_count': len(existing),
            }
        return Response(payload)

    @action(detail=False, methods=['get'])
    def summary(self, request):
        """Get aggregate summary by indicator."""
        queryset = self._reporting_queryset()
        date_from = request.query_params.get('date_from')
        date_to = request.query_params.get('date_to')
        if date_from:
            queryset = queryset.filter(period_start__gte=date_from)
        if date_to:
            queryset = queryset.filter(period_end__lte=date_to)
        totals = {}
        counts = {}
        for agg in queryset:
            totals[agg.indicator_id] = totals.get(agg.indicator_id, 0.0) + self._extract_total(agg.value)
            counts[agg.indicator_id] = counts.get(agg.indicator_id, 0) + 1

        indicators = Indicator.objects.filter(id__in=totals.keys())
        results = []
        for indicator in indicators:
            results.append({
                'indicator_id': indicator.id,
                'indicator_name': indicator.name,
                'total_value': totals.get(indicator.id, 0.0),
                'period_count': counts.get(indicator.id, 0),
                'trend': 'stable',
            })
        return Response(results)

    @action(detail=False, methods=['get'])
    def rollup(self, request):
        """Server-side aggregation over the AggregateFact table (SQL GROUP BY).

        Query params:
          group_by   csv of indicator,sex,age,kp,organization,project (default: indicator)
          status     csv (default: approved)
          fold_ages  fold single-year ages into 5-year groups (default: true when age grouped)
          project, organization, indicator, date_from, date_to  optional filters
        Returns the compact grouped totals instead of every aggregate row.
        """
        from . import rollups

        qs = rollups.scoped_fact_queryset(self, request)

        status_param = request.query_params.get('status', 'approved')
        statuses = [s.strip() for s in str(status_param).split(',') if s.strip()]
        if statuses and 'all' not in statuses:
            qs = qs.filter(status__in=statuses)

        project_id = request.query_params.get('project')
        if project_id:
            qs = qs.filter(project_id=project_id)
        organization_id = request.query_params.get('organization')
        if organization_id:
            qs = qs.filter(organization_id=organization_id)
        indicator_id = request.query_params.get('indicator')
        if indicator_id:
            qs = qs.filter(canonical_indicator_id=indicator_id)
        date_from = request.query_params.get('date_from')
        if date_from:
            qs = qs.filter(period_start__gte=date_from)
        date_to = request.query_params.get('date_to')
        if date_to:
            qs = qs.filter(period_end__lte=date_to)

        group_by = [g.strip() for g in str(request.query_params.get('group_by', 'indicator')).split(',') if g.strip()]
        fold_ages_param = request.query_params.get('fold_ages')
        fold_ages = _is_truthy(fold_ages_param) if fold_ages_param is not None else True

        rows = rollups.rollup_facts(qs, group_by=group_by, fold_ages=fold_ages)
        # Decimals -> JSON-friendly numbers.
        for row in rows:
            if 'value' in row and row['value'] is not None:
                num = float(row['value'])
                row['value'] = int(num) if num.is_integer() else num
        return Response({'group_by': group_by, 'count': len(rows), 'results': rows})

    def _note_template_metadata(self, notes: str):
        text = str(notes or "").strip()
        if not text:
            return None
        match = re.search(
            r"Imported from (?P<workbook>.+?)\s*\|\s*sheet=(?P<sheet>[^|]+?)\s*\|",
            text,
            flags=re.IGNORECASE,
        )
        if not match:
            return None
        workbook_name = str(match.group("workbook") or "").strip()
        sheet_name = str(match.group("sheet") or "").strip()
        if not workbook_name:
            return None
        return {
            "workbook": workbook_name,
            "sheet": sheet_name,
        }

    def _normalized_filename_token(self, value: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())

    def _template_search_roots(self):
        project_root = Path(settings.BASE_DIR).parent
        return [
            project_root / "imports",
            Path(settings.MEDIA_ROOT) / "uploads",
        ]

    def _collect_template_files(self):
        files = []
        for root in self._template_search_roots():
            if not root.exists():
                continue
            for pattern in ("**/*.xlsx", "**/*.xlsm", "**/*.xls"):
                files.extend(root.glob(pattern))
        return files

    def _resolve_template_workbook_path(self, workbook_name: str, indexed_files):
        workbook_name = str(workbook_name or "").strip()
        if not workbook_name:
            return None
        for root in self._template_search_roots():
            direct = root / workbook_name
            if direct.exists():
                return direct

        target = self._normalized_filename_token(workbook_name)
        if not target:
            return None
        exact_matches = []
        partial_matches = []
        for file_path in indexed_files:
            file_token = self._normalized_filename_token(file_path.name)
            if not file_token:
                continue
            if file_token == target:
                exact_matches.append(file_path)
            elif target in file_token or file_token in target:
                partial_matches.append(file_path)
        if exact_matches:
            return sorted(exact_matches, key=lambda path: len(path.name))[0]
        if partial_matches:
            return sorted(partial_matches, key=lambda path: len(path.name))[0]
        return None

    def _select_fallback_template_workbook(self, indexed_files):
        if not indexed_files:
            return None
        cluster_candidates = [
            file_path
            for file_path in indexed_files
            if "cluster" in file_path.name.lower() and "statistics" in file_path.name.lower()
        ]
        if cluster_candidates:
            return sorted(cluster_candidates, key=lambda path: path.stat().st_size, reverse=True)[0]
        return sorted(indexed_files, key=lambda path: path.stat().st_size, reverse=True)[0]

    def _safe_sheet_title(self, workbook, raw_title: str):
        cleaned = re.sub(r'[:/\\?*\[\]]+', ' ', str(raw_title or '').strip())
        cleaned = re.sub(r'\s+', ' ', cleaned).strip() or "Organization"
        base = cleaned[:31]
        candidate = base
        suffix = 2
        existing_titles = set(workbook.sheetnames)
        while candidate in existing_titles:
            suffix_text = f" ({suffix})"
            candidate = f"{base[:max(1, 31 - len(suffix_text))]}{suffix_text}"
            suffix += 1
        return candidate

    def _parse_template_sections_with_rows(self, ws_values, ws_formula):
        sections = []
        current = None
        current_age_header = None
        value_rows = ws_values.iter_rows(min_row=1, min_col=2, max_col=27, values_only=True)
        formula_rows = ws_formula.iter_rows(min_row=1, min_col=2, max_col=27, values_only=True)

        for row_number, (row_values, formula_row_values) in enumerate(zip(value_rows, formula_rows), start=1):
            row_snapshot = workbook_snapshot_row_values(row_values, formula_row_values)
            if workbook_row_contains_age_header(row_snapshot):
                current_age_header = row_snapshot

            index_value = str(row_snapshot.get("B") or "").strip()
            title = str(row_snapshot.get("C") or "").strip()
            is_section_start = bool(WORKBOOK_SECTION_INDEX_PATTERN.fullmatch(index_value))

            if is_section_start:
                if current:
                    sections.append(current)
                current = {
                    "index": index_value,
                    "title": title,
                    "header_row": current_age_header,
                    "rows": [{"row_number": row_number, "row": row_snapshot}],
                }
                continue

            if current:
                if not current["title"] and title:
                    current["title"] = title
                current["rows"].append({"row_number": row_number, "row": row_snapshot})

        if current:
            sections.append(current)
        return sections

    def _decimal_number(self, value):
        if value in (None, ""):
            return None
        if isinstance(value, Decimal):
            return value
        if isinstance(value, (int, float)):
            return Decimal(str(value))
        text = str(value).strip().replace(",", "")
        if not text:
            return None
        try:
            return Decimal(text)
        except (InvalidOperation, ValueError):
            return None

    def _json_number(self, value: Decimal | None):
        if value is None:
            return None
        return int(value) if value == value.to_integral_value() else float(value)

    def _normalize_row_label(self, value: str):
        return workbook_normalize_text(value).replace("-", " ").strip()

    def _is_formula_cell(self, ws, column: str, row_number: int):
        cell = ws[f"{column}{row_number}"]
        return getattr(cell, "data_type", None) == "f" or (
            isinstance(cell.value, str) and str(cell.value).startswith("=")
        )

    def _pick_writable_total_column(self, ws, row_snapshot: dict, row_number: int):
        for column in WORKBOOK_TOTAL_COLUMNS:
            if self._is_formula_cell(ws, column, row_number):
                continue
            value = row_snapshot.get(column)
            if value not in (None, ""):
                return column
        for column in WORKBOOK_TOTAL_COLUMNS:
            if not self._is_formula_cell(ws, column, row_number):
                return column
        return None

    def _write_number(self, ws, column: str, row_number: int, value: Decimal | None):
        if column is None:
            return
        if self._is_formula_cell(ws, column, row_number):
            return
        ws[f"{column}{row_number}"] = self._json_number(value if value is not None else Decimal("0"))

    def _apply_payload_to_template_section(self, ws, section: dict, payload: dict, age_band_by_column: dict[str, str]):
        if not isinstance(payload, dict):
            return

        disaggregates = payload.get("disaggregates") if isinstance(payload.get("disaggregates"), dict) else {}
        normalized_disaggregate_keys = {
            self._normalize_row_label(key): str(key)
            for key in disaggregates.keys()
            if str(key).strip()
        }
        normalized_disaggregate_keys.setdefault("all", normalized_disaggregate_keys.get("all", "All"))
        section_age_mapping = workbook_resolve_section_age_band_mapping(section, age_band_by_column)

        male_total_from_rows = Decimal("0")
        female_total_from_rows = Decimal("0")

        current_primary_label = ""
        for row_item in section.get("rows", []):
            row_number = row_item.get("row_number")
            row_snapshot = row_item.get("row") or {}
            if not row_number:
                continue

            raw_primary = str(row_snapshot.get("E") or "").strip()
            raw_sex = str(row_snapshot.get("F") or "").strip()
            normalized_primary = self._normalize_row_label(raw_primary)
            normalized_sex = self._normalize_row_label(raw_sex)

            if raw_primary and normalized_primary not in {"total", "sub total", "subtotal", "total male", "total female"}:
                current_primary_label = raw_primary
            primary_label = raw_primary or current_primary_label or "All"

            disaggregate_key = normalized_disaggregate_keys.get(
                self._normalize_row_label(primary_label),
                normalized_disaggregate_keys.get("all"),
            )

            if disaggregates and disaggregate_key and normalized_sex in {"male", "female"}:
                sex_label = "Male" if normalized_sex == "male" else "Female"
                band_values = (
                    disaggregates.get(disaggregate_key, {}).get(sex_label, {})
                    if isinstance(disaggregates.get(disaggregate_key), dict)
                    else {}
                )
                if isinstance(band_values, dict) and band_values:
                    row_sum = Decimal("0")
                    for column, age_band in section_age_mapping.items():
                        age_key = str(age_band)
                        cell_value = band_values.get(age_key)
                        number = self._decimal_number(cell_value)
                        if number is None:
                            continue
                        self._write_number(ws, column, row_number, number)
                        row_sum += number
                    total_column = self._pick_writable_total_column(ws, row_snapshot, row_number)
                    self._write_number(ws, total_column, row_number, row_sum)
                    if sex_label == "Male":
                        male_total_from_rows += row_sum
                    else:
                        female_total_from_rows += row_sum
                    continue

            if normalized_primary == "total male":
                total_column = self._pick_writable_total_column(ws, row_snapshot, row_number)
                self._write_number(
                    ws,
                    total_column,
                    row_number,
                    self._decimal_number(payload.get("male")) if payload.get("male") is not None else male_total_from_rows,
                )
                continue

            if normalized_primary == "total female":
                total_column = self._pick_writable_total_column(ws, row_snapshot, row_number)
                self._write_number(
                    ws,
                    total_column,
                    row_number,
                    self._decimal_number(payload.get("female")) if payload.get("female") is not None else female_total_from_rows,
                )
                continue

            if normalized_primary in {"total", "sub total", "subtotal"}:
                total_column = self._pick_writable_total_column(ws, row_snapshot, row_number)
                self._write_number(ws, total_column, row_number, self._decimal_number(payload.get("total")))
                continue

        if not section.get("rows"):
            return

        first_row = section["rows"][0]
        first_row_number = first_row.get("row_number")
        first_row_snapshot = first_row.get("row") or {}
        if not first_row_number:
            return
        fallback_total_column = self._pick_writable_total_column(ws, first_row_snapshot, first_row_number)
        self._write_number(ws, fallback_total_column, first_row_number, self._decimal_number(payload.get("total")))

    def _try_export_template_workbook(self, queryset):
        rows = list(queryset)
        if not rows:
            return None

        project_ids = {row.project_id for row in rows if row.project_id}
        if len(project_ids) != 1:
            return None
        selected_org_ids = {row.organization_id for row in rows if row.organization_id}
        if not selected_org_ids:
            return None
        project_id = next(iter(project_ids))
        project = Project.objects.filter(id=project_id).first()
        if not project:
            return None

        workbook_counter = Counter()
        for row in rows:
            metadata = self._note_template_metadata(row.notes or "")
            if not metadata:
                continue
            workbook_counter[metadata["workbook"]] += 1

        indexed_files = self._collect_template_files()
        if not indexed_files:
            return None

        template_path = None
        if workbook_counter:
            for workbook_name, _count in workbook_counter.most_common():
                template_path = self._resolve_template_workbook_path(workbook_name, indexed_files)
                if template_path:
                    break
        if not template_path:
            if len(selected_org_ids) == 1:
                template_path = self._select_fallback_template_workbook(indexed_files)
            else:
                return None
        if not template_path:
            return None

        try:
            import openpyxl
        except Exception:
            return None

        keep_vba = template_path.suffix.lower() == ".xlsm"
        wb_values = openpyxl.load_workbook(template_path, data_only=True, read_only=True)
        wb_formula = openpyxl.load_workbook(template_path, data_only=False, keep_vba=keep_vba)

        aggregate_value_by_org_indicator = {}
        for row in rows:
            value = row.value
            if isinstance(value, dict):
                payload = value
            elif isinstance(value, (int, float)):
                payload = {"total": value}
            else:
                payload = {}
            aggregate_value_by_org_indicator[(row.organization_id, row.indicator_id)] = payload
        total_payload_count = len(aggregate_value_by_org_indicator)
        applied_payload_keys = set()

        indicator_resolver = WorkbookIndicatorResolver(project=project)
        organization_resolver = WorkbookOrganizationResolver()
        organization_by_id = {
            organization.id: organization
            for organization in Organization.objects.filter(id__in={row.organization_id for row in rows})
        }
        selected_org_ids = set(organization_by_id.keys())
        filled_org_ids = set()
        filled_sheet_titles = set()

        try:
            template_sheet_for_clone = None
            for sheet_name in list(wb_formula.sheetnames):
                if workbook_is_skipped_sheet(sheet_name):
                    continue
                if sheet_name not in wb_values.sheetnames:
                    continue
                if template_sheet_for_clone is None:
                    template_sheet_for_clone = sheet_name
                organization = organization_resolver.resolve(sheet_name)
                if not organization:
                    continue
                if organization.id not in organization_by_id:
                    continue

                ws_values = wb_values[sheet_name]
                ws_formula = wb_formula[sheet_name]
                sections = self._parse_template_sections_with_rows(ws_values, ws_formula)
                age_band_by_column = workbook_get_age_band_mapping(
                    organization_by_id.get(organization.id),
                    None,
                )

                for section in sections:
                    title = str(section.get("title") or "").strip()
                    if not title:
                        continue
                    indicator = indicator_resolver.resolve(title, section.get("index"))
                    if not indicator:
                        continue
                    payload = aggregate_value_by_org_indicator.get((organization.id, indicator.id))
                    if not payload:
                        continue
                    self._apply_payload_to_template_section(
                        ws_formula,
                        section,
                        payload,
                        age_band_by_column=age_band_by_column,
                    )
                    applied_payload_keys.add((organization.id, indicator.id))
                filled_org_ids.add(organization.id)
                filled_sheet_titles.add(sheet_name)

            if template_sheet_for_clone and template_sheet_for_clone in wb_formula.sheetnames:
                source_formula_sheet = wb_formula[template_sheet_for_clone]
                source_values_sheet = (
                    wb_values[template_sheet_for_clone]
                    if template_sheet_for_clone in wb_values.sheetnames
                    else None
                )
                source_sections = (
                    self._parse_template_sections_with_rows(source_values_sheet, source_formula_sheet)
                    if source_values_sheet is not None
                    else self._parse_template_sections_with_rows(source_formula_sheet, source_formula_sheet)
                )

                for organization_id in sorted(selected_org_ids - filled_org_ids):
                    organization = organization_by_id.get(organization_id)
                    if not organization:
                        continue
                    cloned_sheet = wb_formula.copy_worksheet(source_formula_sheet)
                    cloned_sheet.title = self._safe_sheet_title(wb_formula, organization.name or f"Org {organization.id}")
                    age_band_by_column = workbook_get_age_band_mapping(organization, None)

                    for section in source_sections:
                        title = str(section.get("title") or "").strip()
                        if not title:
                            continue
                        indicator = indicator_resolver.resolve(title, section.get("index"))
                        if not indicator:
                            continue
                        payload = aggregate_value_by_org_indicator.get((organization.id, indicator.id))
                        if not payload:
                            continue
                        self._apply_payload_to_template_section(
                            cloned_sheet,
                            section,
                            payload,
                            age_band_by_column=age_band_by_column,
                        )
                        applied_payload_keys.add((organization.id, indicator.id))
                    filled_org_ids.add(organization.id)
                    filled_sheet_titles.add(cloned_sheet.title)

            for sheet_name in list(wb_formula.sheetnames):
                if sheet_name in filled_sheet_titles:
                    continue
                if workbook_is_skipped_sheet(sheet_name):
                    continue
                organization = organization_resolver.resolve(sheet_name)
                if organization and organization.id not in selected_org_ids:
                    del wb_formula[sheet_name]

            coverage_ratio = (
                (len(applied_payload_keys) / total_payload_count)
                if total_payload_count
                else 0.0
            )
            if coverage_ratio < 0.5:
                return None

            output = BytesIO()
            wb_formula.save(output)
            output.seek(0)
            return output.read(), template_path.name
        finally:
            wb_values.close()
            if hasattr(wb_formula, "close"):
                wb_formula.close()

    # ── Reporting workbook (NAHPA/CBO-style download / upload) ──────────────
    def _resolve_quarter_params(self, request):
        """Resolve (quarter, fiscal_start_year) from query params.

        Accepts ``quarter`` (1-4 or "Q3"), ``fiscal_year``/``fiscal_start_year``
        (start year), or an explicit ``period_start``/``period_end`` pair.
        """
        period_start = request.query_params.get('period_start')
        period_end = request.query_params.get('period_end')
        quarter_raw = str(request.query_params.get('quarter') or '').strip()
        fy_raw = request.query_params.get('fiscal_year') or request.query_params.get('fiscal_start_year')

        parsed = rw.parse_quarter_label(quarter_raw)
        if parsed:
            return parsed
        match = re.match(r'^[Qq]?([1-4])$', quarter_raw)
        if match and fy_raw:
            try:
                return int(match.group(1)), int(fy_raw)
            except (TypeError, ValueError):
                pass
        if period_start and period_end:
            try:
                from datetime import date as _date
                resolved = rw.period_to_quarter(
                    _date.fromisoformat(str(period_start)),
                    _date.fromisoformat(str(period_end)),
                )
                if resolved:
                    return resolved
            except ValueError:
                pass
        return None

    def _resolve_period(self, request):
        """Resolve the workbook period from ``period_type`` (quarter|year|month).

        Returns (quarter, fiscal_start_year, period_start, period_end, label,
        period_type) or None. quarter is kept (defaulting to 1) so existing
        target/metadata code keeps working for yearly/monthly too.
        """
        period_type = str(request.query_params.get('period_type') or 'quarter').strip().lower()
        fy_raw = request.query_params.get('fiscal_year') or request.query_params.get('fiscal_start_year')

        if period_type in ('year', 'yearly', 'annual'):
            try:
                fy = int(fy_raw)
            except (TypeError, ValueError):
                return None
            s, e, label = rw.resolve_period('year', fiscal_start_year=fy)
            return 1, fy, s, e, label, 'year'

        if period_type in ('month', 'monthly'):
            try:
                month = int(request.query_params.get('month'))
                cy = int(request.query_params.get('calendar_year') or fy_raw)
            except (TypeError, ValueError):
                return None
            if not 1 <= month <= 12:
                return None
            s, e, label = rw.resolve_period('month', month=month, calendar_year=cy)
            return 1, rw.fiscal_year_of_month(month, cy), s, e, label, 'month'

        resolved = self._resolve_quarter_params(request)
        if not resolved:
            return None
        quarter, fy = resolved
        s, e = rw.quarter_period_range(quarter, fy)
        return quarter, fy, s, e, rw.quarter_label(quarter, fy), 'quarter'

    def _build_indicator_plans(self, *, project, organization, quarter, period_start=None, period_end=None, with_data=False, period_type='quarter'):
        """Resolve assigned indicators + targets (+ existing data) for the form."""
        from projects.models import (
            ProjectIndicator, ProjectIndicatorOrganizationTarget, ProjectIndicatorAssignment,
        )
        from projects.assignment_rules import get_assigned_indicator_ids_for_organization

        indicator_ids = get_assigned_indicator_ids_for_organization(
            project=project, organization_id=organization.id,
        )
        if not indicator_ids:
            return []
        # Workbook order follows the org's assignment sort_order (set from the
        # uploaded targets workbook); indicators without one fall back to name.
        sort_order = {}
        for pia in ProjectIndicatorAssignment.objects.filter(
            project_indicator__project=project,
            organization_id=organization.id,
            project_indicator__indicator_id__in=indicator_ids,
            is_active=True,
        ).select_related('project_indicator'):
            order = (pia.assignment_metadata or {}).get('sort_order')
            if isinstance(order, int):
                sort_order.setdefault(pia.project_indicator.indicator_id, order)
        indicators = sorted(
            Indicator.objects.filter(id__in=indicator_ids, is_active=True)
            .exclude(canonical_indicator__isnull=False),
            key=lambda ind: (sort_order.get(ind.id) is None, sort_order.get(ind.id, 0), ind.name or ''),
        )
        project_indicators = {
            pi.indicator_id: pi
            for pi in ProjectIndicator.objects.filter(project=project, indicator_id__in=indicator_ids)
        }
        org_targets = {
            ot.project_indicator.indicator_id: ot
            for ot in ProjectIndicatorOrganizationTarget.objects.filter(
                project_indicator__project=project,
                project_indicator__indicator_id__in=indicator_ids,
                organization=organization,
            ).select_related('project_indicator')
        }

        existing_by_indicator = {}
        if with_data and period_start and period_end:
            for agg in Aggregate.objects.filter(
                project=project, organization=organization,
                period_start=period_start, period_end=period_end,
                indicator_id__in=indicator_ids,
            ):
                existing_by_indicator[agg.indicator_id] = agg.value

        def _target_for(source):
            # Yearly = sum of the 4 quarter targets; monthly has no defined target;
            # quarterly = that quarter's target (existing behaviour).
            if period_type == 'year':
                nums = []
                for q in (1, 2, 3, 4):
                    v = getattr(source, f'q{q}_target', None)
                    if v is not None:
                        try:
                            nums.append(float(v))
                        except (TypeError, ValueError):
                            pass
                return sum(nums) if nums else None
            if period_type == 'month':
                return None
            raw = getattr(source, f'q{quarter}_target', None)
            try:
                return float(raw) if raw is not None else None
            except (TypeError, ValueError):
                return None

        plans = []
        for indicator in indicators:
            target = None
            ot = org_targets.get(indicator.id)
            pi = project_indicators.get(indicator.id)
            source = ot or pi
            if source is not None:
                target = _target_for(source)
            cfg = rw.resolve_matrix_config(indicator)
            existing_cells = {}
            if with_data and indicator.id in existing_by_indicator:
                existing_cells = rw.extract_cells_from_value(existing_by_indicator[indicator.id], cfg)
            plans.append(rw.IndicatorPlan(
                indicator=indicator, config=cfg, target=target, existing_cells=existing_cells,
            ))
        return plans

    @action(detail=False, methods=['get'], url_path='reporting-workbook')
    def reporting_workbook(self, request):
        """Download a blank (or data-filled) reporting workbook for a project/org/quarter."""
        project_id = request.query_params.get('project')
        organization_id = request.query_params.get('organization')
        if not project_id or not organization_id:
            return Response({'detail': 'project and organization query params are required.'},
                            status=status.HTTP_400_BAD_REQUEST)
        project = Project.objects.filter(id=project_id).first()
        organization = Organization.objects.filter(id=organization_id).first()
        if not project or not organization:
            return Response({'detail': 'Project or organization not found.'}, status=status.HTTP_404_NOT_FOUND)

        # Permission + training/live boundary enforcement (no indicator → scope only).
        self._assert_write_scope(project=project, organization=organization)

        resolved = self._resolve_period(request)
        if not resolved:
            return Response(
                {'detail': 'A valid period is required. Provide period_type=quarter&quarter=Q3&fiscal_year=2025, period_type=year&fiscal_year=2025, or period_type=month&month=4&fiscal_year=2026.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        quarter, fiscal_start_year, period_start, period_end, period_label, period_type = resolved
        with_data = _is_truthy(request.query_params.get("with_data"))

        plans = self._build_indicator_plans(
            project=project, organization=organization, quarter=quarter,
            period_start=period_start, period_end=period_end, with_data=with_data,
            period_type=period_type,
        )
        if not plans:
            return Response(
                {'detail': 'No indicators are assigned to this organization for the selected project.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Apply the coordinator's saved Workbook Layout order (project/period
        # independent). A sub-organisation inherits its coordinator's layout; with
        # no layout the default plan order (built above) is kept.
        from organizations.access import request_mode_value
        from projects.workbook_layout import resolve_layout_for_org, order_plans_by_layout
        layout = resolve_layout_for_org(project, organization, mode=request_mode_value(request))
        # H3: when WORKBOOK_REQUIRE_LAYOUT is enabled, refuse to silently emit the
        # full assigned set (which contradicts "the workbook is the reporting
        # contract"). Default off preserves the existing behaviour for backward
        # compatibility; ops enable it once coordinators have built their layouts.
        if layout is None and getattr(settings, 'WORKBOOK_REQUIRE_LAYOUT', False):
            return Response(
                {'detail': 'No reporting workbook layout is configured for this '
                           "organisation's coordinator. An administrator must build "
                           'and activate a Workbook Layout before reports can be '
                           'downloaded for this project.',
                 'code': 'workbook_layout_missing'},
                status=status.HTTP_409_CONFLICT,
            )
        plans = order_plans_by_layout(plans, layout)

        buf = rw.generate_workbook(
            project=project, organization=organization, quarter=quarter,
            fiscal_start_year=fiscal_start_year, indicator_plans=plans,
            generated_by=getattr(request.user, 'username', '') or '', with_data=with_data,
            period_start=period_start, period_end=period_end, period_label=period_label,
        )
        kind = 'data' if with_data else 'blank'
        org_code = (organization.code or organization.name or 'org').replace(' ', '_')
        period_slug = period_label.replace(' ', '_').replace('/', '-')
        filename = f"reporting_workbook_{org_code}_{period_slug}_{kind}.xlsx"
        response = HttpResponse(
            buf.read(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        response['Cache-Control'] = 'no-store'
        return response

    @staticmethod
    def _coordinator_sub_orgs(project, coordinator):
        """The coordinator + its sub-organisations FOR THIS PROJECT (audit M7).

        Uses the project's own hierarchy (``ProjectOrganizationHierarchy``) — the
        same "under this coordinator" notion the coordinator rollups and layout
        inheritance use — so the coordinator workbook never gets a sheet for an org
        that sits under the coordinator in the *global* org tree but belongs to a
        different project. Fallback (only when the project defined no hierarchy
        edges): the coordinator's global descendants restricted to members of this
        project, so an out-of-project org can never leak in either way.
        """
        from projects.models import ProjectOrganization, ProjectOrganizationHierarchy
        from projects.scope import get_project_subtree_org_ids
        if ProjectOrganizationHierarchy.objects.filter(project=project, is_active=True).exists():
            subtree_ids = get_project_subtree_org_ids(project, coordinator.id)
            return [coordinator] + list(
                Organization.objects.filter(id__in=subtree_ids)
                .exclude(id=coordinator.id).order_by('name')
            )
        member_ids = set(
            ProjectOrganization.objects.filter(project=project, is_active=True)
            .values_list('organization_id', flat=True)
        ) or set(project.organizations.values_list('id', flat=True))
        return [coordinator] + [
            o for o in coordinator.get_descendants() if o.id in member_ids
        ]

    @action(detail=False, methods=['get'], url_path='coordinator-workbook')
    def coordinator_workbook(self, request):
        """Download one workbook for a coordinator: a reporting-form sheet per
        sub-organisation plus a leading TOTAL sheet that live-sums the subs."""
        project_id = request.query_params.get('project')
        coordinator_id = request.query_params.get('coordinator') or request.query_params.get('organization')
        if not project_id or not coordinator_id:
            return Response({'detail': 'project and coordinator query params are required.'},
                            status=status.HTTP_400_BAD_REQUEST)
        project = Project.objects.filter(id=project_id).first()
        coordinator = Organization.objects.filter(id=coordinator_id).first()
        if not project or not coordinator:
            return Response({'detail': 'Project or coordinator not found.'}, status=status.HTTP_404_NOT_FOUND)

        # Scope + training/live boundary: the caller must be able to write at the
        # coordinator org (covers its descendants via the org-scope hierarchy).
        self._assert_write_scope(project=project, organization=coordinator)

        resolved = self._resolve_period(request)
        if not resolved:
            return Response({'detail': 'A valid period is required (period_type=quarter|year|month with quarter/month + fiscal_year).'},
                            status=status.HTTP_400_BAD_REQUEST)
        quarter, fiscal_start_year, period_start, period_end, period_label, period_type = resolved
        with_data = _is_truthy(request.query_params.get("with_data"))

        # Data sheets: the coordinator's own (if it reports) plus every sub that
        # has assignments. The TOTAL sheet sums them all (matches partner template).
        #
        # M7: enumerate the sub-organisations from THIS PROJECT's hierarchy — the
        # same notion of "under this coordinator" that the coordinator rollups and
        # layout inheritance use — never the global org tree. Using the global tree
        # could add a sheet for an org that sits under the coordinator globally but
        # belongs to a different project. Fallback (only when the project defined no
        # hierarchy edges at all): the coordinator's global descendants restricted
        # to members of this project, so an out-of-project org can never leak in.
        sub_specs = []
        seen = {}
        for org in self._coordinator_sub_orgs(project, coordinator):
            plans = self._build_indicator_plans(project=project, organization=org, quarter=quarter,
                                                period_start=period_start, period_end=period_end,
                                                with_data=with_data, period_type=period_type)
            if plans:
                sub_specs.append((org, plans))
                for p in plans:
                    seen.setdefault(p.indicator.id, p.indicator)
        if not sub_specs:
            return Response({'detail': 'No organisations have indicator assignments for this project.'},
                            status=status.HTTP_400_BAD_REQUEST)

        coordinator_plans = [
            rw.IndicatorPlan(indicator=ind, config=rw.resolve_matrix_config(ind), target=None, existing_cells={})
            for ind in sorted(seen.values(), key=lambda i: (i.name or ''))
        ]

        # Apply the coordinator's saved Workbook Layout order to every sub sheet
        # and the TOTAL sheet (project/period independent). No layout → default.
        from organizations.access import request_mode_value
        from projects.workbook_layout import get_active_layout, order_plans_by_layout
        layout = get_active_layout(coordinator.id, mode=request_mode_value(request))
        # H3: fail safely rather than emit an inconsistent full-set workbook when
        # no layout exists (opt-in; default off for backward compatibility).
        if layout is None and getattr(settings, 'WORKBOOK_REQUIRE_LAYOUT', False):
            return Response(
                {'detail': 'No reporting workbook layout is configured for this '
                           'coordinator. An administrator must build and activate a '
                           'Workbook Layout before coordinator workbooks can be '
                           'downloaded.',
                 'code': 'workbook_layout_missing'},
                status=status.HTTP_409_CONFLICT,
            )
        if layout is not None:
            sub_specs = [(org, order_plans_by_layout(plans, layout)) for org, plans in sub_specs]
            coordinator_plans = order_plans_by_layout(coordinator_plans, layout)

        buf = rw.generate_coordinator_workbook(
            project=project, coordinator=coordinator, sub_specs=sub_specs,
            coordinator_plans=coordinator_plans, quarter=quarter, fiscal_start_year=fiscal_start_year,
            generated_by=getattr(request.user, 'username', '') or '',
            period_start=period_start, period_end=period_end, period_label=period_label,
            with_data=with_data,
        )
        coord_code = (coordinator.code or coordinator.name or 'coordinator').replace(' ', '_')
        period_slug = period_label.replace(' ', '_').replace('/', '-')
        filename = f"coordinator_workbook_{coord_code}_{period_slug}.xlsx"
        response = HttpResponse(
            buf.read(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        # Freshly generated from the saved layout every time — never let the
        # browser/proxy serve a cached copy (a re-arranged layout must reflect
        # immediately on re-download).
        response['Cache-Control'] = 'no-store'
        return response

    @action(detail=False, methods=['get'], url_path='bonaso-workbook')
    def bonaso_workbook(self, request):
        """Whole-programme workbook (BONASO / NAHPA level): every coordinator's
        sub-organisation sheets AND its TOTAL sheet, then a final GRAND TOTAL that
        consolidates the shared indicators across all coordinators.

        Scoping (no cross-org leak): the coordinators included are exactly those
        the caller may act on — an org admin gets all of the project's
        coordinators, a coordinator M&E officer gets only their own (so this
        collapses to their coordinator workbook), and anyone with no coordinator
        in scope is refused. Heavy for large programmes, so the frontend runs it
        through the async ExportJob worker; it is safe to call synchronously too.
        """
        project_id = request.query_params.get('project')
        if not project_id:
            return Response({'detail': 'project query param is required.'},
                            status=status.HTTP_400_BAD_REQUEST)
        project = Project.objects.filter(id=project_id).first()
        if not project:
            return Response({'detail': 'Project not found.'}, status=status.HTTP_404_NOT_FOUND)

        # Role gate: this is aggregate data, so only data-handling / oversight
        # roles may export it. Clients are external/read-only stakeholders and are
        # refused even when their org sits in the project — matching the single-org
        # and coordinator workbook downloads (which gate via can_submit_aggregates).
        if not (is_organization_admin(request.user)
                or can_review_aggregates(request.user)
                or can_submit_aggregates(request.user)):
            raise PermissionDenied('Your role does not permit exporting aggregate data.')
        # Training/Live isolation: a live-mode request may only touch live projects
        # and a training-mode request only training projects (the async worker
        # replays the caller's mode, so this holds off the request path too).
        assert_project_write_allowed(request, project)

        resolved = self._resolve_period(request)
        if not resolved:
            return Response({'detail': 'A valid period is required (period_type=quarter|year|month with quarter/month + fiscal_year).'},
                            status=status.HTTP_400_BAD_REQUEST)
        quarter, fiscal_start_year, period_start, period_end, period_label, period_type = resolved
        with_data = _is_truthy(request.query_params.get("with_data"))

        # Coordinators defined for this project, restricted to what the caller may
        # access. ``_allowed_org_ids_for_user`` returns None for org admins (all).
        from projects.models import ProjectOrganization
        from projects.derived_roles import coordinator_org_ids
        allowed = self._allowed_org_ids_for_user(project=project)
        coordinators = []
        seen_coord = set()
        # Rep 3b: coordinator set via the canonical read-through (stored booleans
        # under HIERARCHY_SOURCE='global', POH-derived under 'project').
        coord_ids = coordinator_org_ids(project, active_only=True)
        for po in ProjectOrganization.objects.filter(
            project=project, organization_id__in=coord_ids, is_active=True,
        ).select_related('organization'):
            org = po.organization
            if org is None or org.id in seen_coord:
                continue
            if allowed is not None and org.id not in allowed:
                continue
            seen_coord.add(org.id)
            coordinators.append(org)
        if not coordinators:
            return Response(
                {'detail': 'No coordinators are in scope for you on this project.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        from collections import defaultdict
        from organizations.access import request_mode_value
        from projects.workbook_layout import get_active_layout, order_plans_by_layout
        mode = request_mode_value(request)

        # Consolidated design (demo-safe): sum each coordinator's sub-grantee cells
        # server-side into ONE summed sheet per coordinator, then a GRAND TOTAL
        # across all coordinators. Static values — no 88 sub sheets, no cross-sheet
        # formulas — so it generates in seconds instead of ~15 min. The individual
        # sub-org sheets remain available via the per-coordinator download.
        coordinator_specs = []
        grand_acc = {}  # indicator_id -> {'ind','cfg','cells': defaultdict(float)}
        for coordinator in sorted(coordinators, key=lambda o: (o.name or '')):
            coord_acc = {}  # indicator_id -> {'ind','cfg','cells': defaultdict(float)}
            for org in self._coordinator_sub_orgs(project, coordinator):
                # Defence in depth: never let an org outside the caller's project
                # scope contribute to the totals. For a project with a hierarchy the
                # sub-orgs are already the coordinator's descendants (⊆ the caller's
                # accessible subtree when the coordinator is in scope), but this
                # clamp guarantees it even if the sub enumeration ever widens.
                if allowed is not None and org.id not in allowed:
                    continue
                # Force with_data: a consolidated total is meaningless without values.
                plans = self._build_indicator_plans(
                    project=project, organization=org, quarter=quarter,
                    period_start=period_start, period_end=period_end,
                    with_data=True, period_type=period_type,
                )
                for p in plans:
                    ca = coord_acc.setdefault(p.indicator.id, {'ind': p.indicator, 'cfg': p.config, 'cells': defaultdict(float)})
                    ga = grand_acc.setdefault(p.indicator.id, {'ind': p.indicator, 'cfg': p.config, 'cells': defaultdict(float)})
                    for key, val in (p.existing_cells or {}).items():
                        if isinstance(val, (int, float)) and not isinstance(val, bool):
                            ca['cells'][key] += val
                            ga['cells'][key] += val
            if not coord_acc:
                continue
            plans = [
                rw.IndicatorPlan(indicator=a['ind'], config=a['cfg'], target=None, existing_cells=dict(a['cells']))
                for a in sorted(coord_acc.values(), key=lambda a: (a['ind'].name or ''))
            ]
            layout = get_active_layout(coordinator.id, mode=mode)
            if layout is not None:
                plans = order_plans_by_layout(plans, layout)
            coordinator_specs.append((coordinator, plans))

        if not coordinator_specs:
            return Response(
                {'detail': 'No organisations have indicator assignments for this project.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        grand_plans = [
            rw.IndicatorPlan(indicator=a['ind'], config=a['cfg'], target=None, existing_cells=dict(a['cells']))
            for a in sorted(grand_acc.values(), key=lambda a: (a['ind'].name or ''))
        ]

        # NAHPA (funder) is the natural top of the programme tree; label the roll-up
        # for whoever the caller represents when it is a single coordinator.
        org_label = 'BONASO' if len(coordinator_specs) > 1 else (coordinator_specs[0][0].name or 'BONASO')
        buf = rw.generate_consolidated_workbook(
            project=project, org_label=org_label, coordinator_specs=coordinator_specs,
            grand_plans=grand_plans, quarter=quarter, fiscal_start_year=fiscal_start_year,
            generated_by=getattr(request.user, 'username', '') or '',
            period_start=period_start, period_end=period_end, period_label=period_label,
        )
        # Strip path separators (a project code like "NSC2026/27" would otherwise
        # turn the download filename into a non-existent subdirectory in the worker).
        period_slug = period_label.replace(' ', '_').replace('/', '-')
        proj_code = (project.code or str(project.id)).replace(' ', '_').replace('/', '-').replace('\\', '-')
        filename = f"programme_workbook_{proj_code}_{period_slug}.xlsx"
        response = HttpResponse(
            buf.read(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        response['Cache-Control'] = 'no-store'
        return response

    @action(detail=False, methods=['post'], url_path='import-reporting-workbook')
    def import_reporting_workbook(self, request):
        """Upload a completed reporting workbook. Reads project/org/quarter from the
        embedded metadata — no technical ID columns required.

        Pass ``dry_run=true`` to validate + preview without writing.
        """
        upload = request.FILES.get('file') or request.FILES.get('workbook')
        if upload is None:
            return Response({'error': 'No file uploaded. Attach the completed workbook as "file".'},
                            status=status.HTTP_400_BAD_REQUEST)
        dry_run = _is_truthy(request.data.get("dry_run"))

        try:
            parsed = rw.parse_workbook(upload)
        except rw.WorkbookError as exc:
            return Response({'error': 'Workbook Validation Failed', 'messages': exc.messages},
                            status=status.HTTP_400_BAD_REQUEST)

        metadata = parsed.metadata
        project = Project.objects.filter(id=metadata.get('project_id')).first()
        organization = Organization.objects.filter(id=metadata.get('organization_id')).first()
        period_start = metadata.get('period_start')
        period_end = metadata.get('period_end')
        if not project or not organization or not period_start or not period_end:
            return Response(
                {'error': 'Workbook Validation Failed',
                 'messages': ['The workbook metadata no longer matches an existing project/organization.',
                              'Please download a fresh workbook and try again.']},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Scope/training check up front (without indicator) for a clean 403.
        self._assert_write_scope(project=project, organization=organization)

        # Quarter-completion rule: reject the whole upload up front when the
        # workbook's period has not yet fully elapsed (one clear message instead
        # of a per-row failure), unless a superuser supplies an audited override.
        # Workbooks for a completed quarter — including any already downloaded —
        # pass straight through.
        self._assert_period_reporting_eligible(
            project=project, organization=organization,
            period_start=period_start, period_end=period_end,
        )

        errors = []
        to_write = []
        for item in parsed.indicators:
            indicator = Indicator.objects.filter(id=item.indicator_id).first()
            if indicator is None:
                errors.append({'indicator': item.indicator_code or item.indicator_id,
                               'error': 'Indicator no longer exists.'})
                continue
            # Blocking problems from parsing (e.g. an unrecognised Key Population
            # category) → report and skip; never store a partial/guessed value.
            if getattr(item, 'problems', None):
                errors.append({'indicator': indicator.code or indicator.name,
                               'error': ' '.join(item.problems)})
                continue
            try:
                self._assert_write_scope(project=project, organization=organization, indicator=indicator)
            except PermissionDenied as exc:
                errors.append({'indicator': indicator.code or indicator.name, 'error': str(exc)})
                continue
            serializer = AggregateSerializer(data={
                'indicator': indicator.id, 'project': project.id, 'organization': organization.id,
                'period_start': period_start, 'period_end': period_end, 'value': item.value,
            })
            if not serializer.is_valid():
                errors.append({'indicator': indicator.code or indicator.name,
                               'error': '; '.join(f'{k}: {v}' for k, v in serializer.errors.items())})
                continue
            # C2: reject a row whose period overlaps an existing different-cadence
            # report for this indicator/org (per-row error, other rows still import).
            try:
                self._assert_no_period_overlap(
                    indicator=indicator, project=project, organization=organization,
                    period_start=period_start, period_end=period_end,
                )
            except ValidationError as exc:
                detail = exc.detail
                errors.append({'indicator': indicator.code or indicator.name,
                               'error': detail[0] if isinstance(detail, list) else str(detail)})
                continue
            to_write.append(serializer.validated_data)

        summary = {
            'project': project.name, 'project_id': project.id,
            'organization': organization.name, 'organization_id': organization.id,
            'quarter': metadata.get('quarter_label') or metadata.get('quarter'),
            'period_start': str(period_start), 'period_end': str(period_end),
            'workbook_version': metadata.get('workbook_version'),
            'indicators_found': len(parsed.indicators),
            'indicators_valid': len(to_write),
            'indicators_failed': len(errors),
        }

        def _label(validated):
            ind = validated['indicator']
            return getattr(ind, 'code', None) or getattr(ind, 'name', None) or f'Indicator {ind.id}'

        if dry_run:
            # Preview the exact effect of importing — created vs updated vs
            # unchanged vs records that would be knocked back from a reviewed/
            # approved state — so the user can decide before committing (IMP-1).
            planned = {self.OUTCOME_CREATED: 0, self.OUTCOME_UPDATED: 0,
                       self.OUTCOME_UNCHANGED: 0, self.OUTCOME_RESET_FROM_REVIEW: 0}
            preview = []
            for validated in to_write:
                outcome = self.classify_upsert(
                    indicator=validated['indicator'], project=validated['project'],
                    organization=validated['organization'], period_start=validated['period_start'],
                    period_end=validated['period_end'], value=validated.get('value'), notes='',
                )
                planned[outcome] += 1
                preview.append({'indicator': _label(validated), 'outcome': outcome})
            summary.update({
                'to_create': planned[self.OUTCOME_CREATED],
                'to_update': planned[self.OUTCOME_UPDATED],
                'unchanged': planned[self.OUTCOME_UNCHANGED],
                'to_reset_from_review': planned[self.OUTCOME_RESET_FROM_REVIEW],
            })
            return Response({'dry_run': True, 'summary': summary, 'errors': errors,
                             'warnings': parsed.warnings, 'preview': preview},
                            status=status.HTTP_200_OK)
        if errors and not to_write:
            return Response({'error': 'No rows could be imported.', 'summary': summary,
                             'errors': errors, 'warnings': parsed.warnings},
                            status=status.HTTP_400_BAD_REQUEST)

        counts = {self.OUTCOME_CREATED: 0, self.OUTCOME_UPDATED: 0,
                  self.OUTCOME_UNCHANGED: 0, self.OUTCOME_RESET_FROM_REVIEW: 0}
        reset_indicators = []
        with transaction.atomic():
            for validated in to_write:
                aggregate, outcome = self._upsert_pending_aggregate(
                    indicator=validated['indicator'], project=validated['project'],
                    organization=validated['organization'], period_start=validated['period_start'],
                    period_end=validated['period_end'], value=validated.get('value'), notes='',
                    source='workbook_import',
                )
                counts[outcome] += 1
                if outcome == self.OUTCOME_RESET_FROM_REVIEW:
                    reset_indicators.append(_label(validated))
                # Identical re-uploads are no-ops; don't re-notify reviewers.
                if outcome != self.OUTCOME_UNCHANGED:
                    self._notify_pending_submission(aggregate)
        # ``updated`` keeps its historical meaning (every existing row touched),
        # with the review-reset subset broken out so reviewers are alerted.
        summary['created'] = counts[self.OUTCOME_CREATED]
        summary['updated'] = counts[self.OUTCOME_UPDATED] + counts[self.OUTCOME_RESET_FROM_REVIEW]
        summary['unchanged'] = counts[self.OUTCOME_UNCHANGED]
        summary['reset_from_review'] = counts[self.OUTCOME_RESET_FROM_REVIEW]
        summary['reset_from_review_indicators'] = reset_indicators
        # Durable "report uploaded" receipt to the submitter (in-app notification),
        # in addition to the per-submission reviewer alerts fired above. Only when
        # something was actually received.
        if counts[self.OUTCOME_CREATED] or summary['updated']:
            from messaging.notifications import notify_report_uploaded
            notify_report_uploaded(
                user=request.user,
                organization_name=organization.name,
                period_label=str(metadata.get('quarter_label') or metadata.get('quarter') or ''),
                created=summary['created'],
                updated=summary['updated'],
            )
        return Response({'dry_run': False, 'summary': summary, 'errors': errors,
                         'warnings': parsed.warnings},
                        status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'])
    def export(self, request):
        """Export aggregates to CSV or Excel."""
        fmt = request.query_params.get('file_format', 'csv').lower()
        if fmt not in {'csv', 'excel'}:
            fmt = 'csv'
        sheet_layout = str(request.query_params.get('sheet_layout', '') or '').strip().lower()
        organization_sheet_layout = sheet_layout in {'organization', 'per_organization', 'by_organization'}
        template_sheet_layout = sheet_layout in {'template', 'organization_template', 'workbook_template'}
        queryset = self._reporting_queryset().select_related('indicator', 'project', 'organization')
        date_from = request.query_params.get('date_from')
        date_to = request.query_params.get('date_to')
        if date_from:
            queryset = queryset.filter(period_start__gte=date_from)
        if date_to:
            queryset = queryset.filter(period_end__lte=date_to)

        rows = []
        for agg in queryset:
            value = agg.value
            male = None
            female = None
            total = None
            if isinstance(value, dict):
                male = value.get('male')
                female = value.get('female')
                total = value.get('total')
            elif isinstance(value, (int, float)):
                total = value

            rows.append({
                'indicator_id': agg.indicator_id or '',
                'indicator_name': agg.indicator.name if agg.indicator_id else '',
                'indicator_code': agg.indicator.code if agg.indicator_id else '',
                'project_id': agg.project_id or '',
                'project_name': agg.project.name if agg.project_id else '',
                'organization_id': agg.organization_id or '',
                'organization_name': agg.organization.name if agg.organization_id else '',
                'period_start': agg.period_start.isoformat(),
                'period_end': agg.period_end.isoformat(),
                'male': male if male is not None else '',
                'female': female if female is not None else '',
                'total': total if total is not None else '',
                'value_json': json.dumps(value, ensure_ascii=False) if value is not None else '',
                'notes': agg.notes or '',
            })

        if fmt == 'excel':
            try:
                import openpyxl
            except Exception as exc:
                return Response({'error': f'Excel export not available: {exc}'}, status=500)

            if template_sheet_layout:
                template_export = self._try_export_template_workbook(queryset)
                if template_export:
                    payload_bytes, source_filename = template_export
                    source_suffix = Path(source_filename).suffix.lower() or ".xlsx"
                    content_type = (
                        'application/vnd.ms-excel.sheet.macroEnabled.12'
                        if source_suffix == '.xlsm'
                        else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
                    )
                    response = HttpResponse(
                        payload_bytes,
                        content_type=content_type,
                    )
                    output_name = f"aggregates_template_export_{Path(source_filename).stem}{source_suffix}"
                    response['Content-Disposition'] = f'attachment; filename="{output_name}"'
                    return response

            def _sheet_title(value: str, seen: set[str]) -> str:
                cleaned = re.sub(r'[:/\\?*\[\]]+', ' ', str(value or '').strip())
                cleaned = re.sub(r'\s+', ' ', cleaned).strip()
                base = cleaned or 'Organization'
                title = base[:31]
                suffix = 2
                while title in seen:
                    suffix_text = f' ({suffix})'
                    title = f"{base[:max(1, 31 - len(suffix_text))]}{suffix_text}"
                    suffix += 1
                seen.add(title)
                return title

            wb = openpyxl.Workbook()
            columns = list(rows[0].keys()) if rows else [
                'indicator_id',
                'indicator_name',
                'indicator_code',
                'project_id',
                'project_name',
                'organization_id',
                'organization_name',
                'period_start',
                'period_end',
                'male',
                'female',
                'total',
                'value_json',
                'notes',
            ]

            if organization_sheet_layout and rows:
                grouped_rows = {}
                for row in rows:
                    org_name = str(row.get('organization_name') or f"Organization {row.get('organization_id') or ''}").strip()
                    grouped_rows.setdefault(org_name, []).append(row)

                sheet_names_seen = set()
                active_sheet = wb.active
                first_sheet = True
                for org_name in sorted(grouped_rows.keys(), key=lambda value: value.lower()):
                    if first_sheet:
                        ws = active_sheet
                        first_sheet = False
                    else:
                        ws = wb.create_sheet()
                    ws.title = _sheet_title(org_name, sheet_names_seen)
                    ws.append(columns)
                    for row in grouped_rows[org_name]:
                        ws.append([row.get(column, '') for column in columns])
            else:
                ws = wb.active
                ws.title = 'aggregates'
                ws.append(columns)
                for row in rows:
                    ws.append([row.get(column, '') for column in columns])

            output = BytesIO()
            wb.save(output)
            output.seek(0)
            response = HttpResponse(
                output.read(),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            )
            response['Content-Disposition'] = 'attachment; filename="aggregates.xlsx"'
            return response

        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="aggregates.csv"'
        writer = csv.writer(response)
        if rows:
            writer.writerow(rows[0].keys())
            for row in rows:
                writer.writerow(row.values())
        return response

    @action(detail=True, methods=['post'])
    def review(self, request, pk=None):
        """Mark an aggregate as reviewed and send it back through the approval queue."""
        aggregate = self.get_object()
        return Response(AggregateSerializer(self._mark_review_state(aggregate, 'reviewed')).data)

    def _enforce_not_self_approver(self, aggregate):
        """Problem B: a Manager may not approve data they submitted OR last
        changed in value. Admins / superusers may, and the approval audit event
        is tagged ``self_approved=True``. Returns the audit-metadata extra to
        merge (``{'self_approved': True}`` or ``None``); raises 403 otherwise."""
        from .approval import SELF_APPROVE_MESSAGE, submitter_ids_for
        user = self.request.user
        submitters = submitter_ids_for([aggregate.id]).get(aggregate.id, set())
        if user.id in submitters:
            if is_organization_admin(user):
                return {'self_approved': True}
            raise PermissionDenied(SELF_APPROVE_MESSAGE)
        return None

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        """Approve an aggregate so it appears in the main aggregate view."""
        aggregate = self.get_object()
        audit_extra = self._enforce_not_self_approver(aggregate)
        return Response(AggregateSerializer(
            self._mark_review_state(aggregate, 'approved', audit_extra=audit_extra)
        ).data)

    @action(detail=False, methods=['post'])
    def bulk_approve(self, request):
        """Approve multiple queued aggregates at once.

        Problem B: a Manager may not approve records they submitted or last
        changed — those are skipped and counted in ``self_approval_skipped``
        (admins / superusers may self-approve). Problem C: open / in-progress
        flags on the approved records are resolved here, because the bulk
        ``.update()`` bypasses the per-save signal that otherwise would."""
        if not can_approve_aggregates(request.user):
            return Response({'error': 'admin or manager access required'}, status=status.HTTP_403_FORBIDDEN)

        raw_ids = request.data.get('ids', [])
        if not isinstance(raw_ids, list) or not raw_ids:
            return Response({'error': 'ids list required'}, status=status.HTTP_400_BAD_REQUEST)

        aggregate_ids = []
        for value in raw_ids:
            try:
                aggregate_ids.append(int(value))
            except (TypeError, ValueError):
                continue

        if not aggregate_ids:
            return Response({'error': 'ids list required'}, status=status.HTTP_400_BAD_REQUEST)

        from .approval import submitter_ids_for
        is_admin = is_organization_admin(request.user)

        approved_count = 0
        skipped = 0
        self_skipped_ids = set()
        found_ids = set()
        submitters = {}
        affected_pairs = set()
        reviewed_at = timezone.now()
        with transaction.atomic():
            aggregate_rows = list(
                self.get_queryset().filter(
                    id__in=aggregate_ids,
                    status__in=['pending', 'reviewed'],
                ).values(*self._BULK_ROW_FIELDS)
            )
            candidate_ids = {row['id'] for row in aggregate_rows}
            # Lock the base rows (no select_related joins → safe on PostgreSQL
            # nullable FKs) before mutating, so concurrent approvals serialise.
            if candidate_ids:
                list(Aggregate.objects.select_for_update()
                     .filter(id__in=candidate_ids).values_list('id', flat=True))
            submitters = submitter_ids_for(candidate_ids) if candidate_ids else {}
            if not is_admin:
                self_skipped_ids = {
                    i for i in candidate_ids
                    if request.user.id in submitters.get(i, set())
                }
            found_ids = candidate_ids - self_skipped_ids
            affected_pairs = {
                (row['project_id'], row['indicator_id'])
                for row in aggregate_rows if row['id'] in found_ids
            }

            if found_ids:
                approved_count = Aggregate.objects.filter(id__in=found_ids).update(
                    status='approved',
                    reviewed_at=reviewed_at,
                    reviewed_by_id=request.user.id,
                    updated_at=reviewed_at,
                )
                # A bulk .update() bypasses the post_save fact-sync signal, so the
                # flattened AggregateFact projection would keep the old status and
                # stay invisible to approved-only reads (dashboards, funder reports).
                AggregateFact.objects.filter(aggregate_id__in=found_ids).update(status='approved')
                # Problem C: resolve any open / in-progress flag on an approved
                # row (the per-save hook that normally does this is bypassed by
                # the bulk .update()).
                Flag.objects.filter(
                    content_type='aggregate', object_id__in=found_ids,
                    status__in=['open', 'in_progress'],
                ).update(
                    status='resolved',
                    resolution_notes='Resolved on approval of the record.',
                    resolved_at=reviewed_at, resolved_by_id=request.user.id,
                )

            skipped = len(set(aggregate_ids) - candidate_ids)

        for project_id, indicator_id in affected_pairs:
            sync_project_indicator_total(project_id, indicator_id)

        for row in aggregate_rows:
            if row['id'] not in found_ids:
                continue
            metadata = {
                'organization_id': row.get('organization_id'),
                'project_id': row.get('project_id'),
                'bulk': True,
            }
            if is_admin and request.user.id in submitters.get(row['id'], set()):
                metadata['self_approved'] = True
            record_audit_event(
                action='approve',
                request=request,
                object_type='aggregate',
                object_id=row['id'],
                description=f"Aggregate {row['id']} approved (bulk).",
                metadata=metadata,
            )

        for row in aggregate_rows:
            if row['id'] not in found_ids:
                continue
            submitter_id = row.get('created_by_id')
            if not submitter_id or submitter_id == request.user.id:
                continue
            submitter = User.objects.filter(id=submitter_id, is_active=True).first()
            if not submitter:
                continue
            indicator_label = (row.get('indicator__code') or row.get('indicator__name') or '').strip() or f"Indicator {row.get('indicator_id')}"
            organization_name = (row.get('organization__name') or '').strip() or f"Organization {row.get('organization_id')}"
            context = AggregateNotificationContext(
                aggregate_id=int(row['id']),
                organization_id=int(row['organization_id']),
                indicator_label=indicator_label,
                organization_name=organization_name,
                period_start=row['period_start'].isoformat() if row.get('period_start') else '',
                period_end=row['period_end'].isoformat() if row.get('period_end') else '',
            )
            notify_aggregate_status_to_submitter(
                context=context,
                actor=request.user,
                submitter=submitter,
                status_value='approved',
            )

        return Response(
            {
                'approved': approved_count,
                'skipped': skipped,
                'self_approval_skipped': len(self_skipped_ids),
                'results': [],
            }
        )

    # Shared projection + submitter-notification helper for the bulk review
    # actions, so bulk_reject / bulk_unflag behave identically to bulk_approve.
    _BULK_ROW_FIELDS = (
        'id', 'project_id', 'indicator_id', 'created_by_id', 'organization_id',
        'organization__name', 'indicator__code', 'indicator__name',
        'period_start', 'period_end',
    )

    def _notify_bulk_status(self, rows, found_ids, status_value):
        for row in rows:
            if row['id'] not in found_ids:
                continue
            submitter_id = row.get('created_by_id')
            if not submitter_id or submitter_id == self.request.user.id:
                continue
            submitter = User.objects.filter(id=submitter_id, is_active=True).first()
            if not submitter:
                continue
            indicator_label = (row.get('indicator__code') or row.get('indicator__name') or '').strip() or f"Indicator {row.get('indicator_id')}"
            organization_name = (row.get('organization__name') or '').strip() or f"Organization {row.get('organization_id')}"
            notify_aggregate_status_to_submitter(
                context=AggregateNotificationContext(
                    aggregate_id=int(row['id']),
                    organization_id=int(row['organization_id']),
                    indicator_label=indicator_label,
                    organization_name=organization_name,
                    period_start=row['period_start'].isoformat() if row.get('period_start') else '',
                    period_end=row['period_end'].isoformat() if row.get('period_end') else '',
                ),
                actor=self.request.user,
                submitter=submitter,
                status_value=status_value,
            )

    @action(detail=False, methods=['post'])
    def bulk_reject(self, request):
        """Reject multiple queued aggregates at once (Manager/admin)."""
        if not can_approve_aggregates(request.user):
            return Response({'error': 'admin or manager access required'}, status=status.HTTP_403_FORBIDDEN)
        raw_ids = request.data.get('ids', [])
        if not isinstance(raw_ids, list) or not raw_ids:
            return Response({'error': 'ids list required'}, status=status.HTTP_400_BAD_REQUEST)
        aggregate_ids = []
        for value in raw_ids:
            try:
                aggregate_ids.append(int(value))
            except (TypeError, ValueError):
                continue
        if not aggregate_ids:
            return Response({'error': 'ids list required'}, status=status.HTTP_400_BAD_REQUEST)

        reviewed_at = timezone.now()
        with transaction.atomic():
            rows = list(
                self.get_queryset().filter(
                    id__in=aggregate_ids,
                    status__in=['pending', 'reviewed', 'flagged'],
                ).values(*self._BULK_ROW_FIELDS)
            )
            found_ids = {row['id'] for row in rows}
            rejected_count = 0
            if found_ids:
                rejected_count = Aggregate.objects.filter(id__in=found_ids).update(
                    status='rejected', reviewed_at=reviewed_at,
                    reviewed_by_id=request.user.id, updated_at=reviewed_at,
                )
                # Keep the flattened projection in step (none of these were
                # approved, so reporting totals are unaffected — no indicator sync).
                AggregateFact.objects.filter(aggregate_id__in=found_ids).update(status='rejected')
            skipped = len(set(aggregate_ids) - found_ids)

        for row in rows:
            if row['id'] not in found_ids:
                continue
            record_audit_event(
                action='reject', request=request, object_type='aggregate',
                object_id=row['id'], description=f"Aggregate {row['id']} rejected (bulk).",
                metadata={'organization_id': row.get('organization_id'),
                          'project_id': row.get('project_id'), 'bulk': True},
            )
        self._notify_bulk_status(rows, found_ids, 'rejected')
        return Response({'rejected': rejected_count, 'skipped': skipped})

    @action(detail=False, methods=['post'])
    def bulk_unflag(self, request):
        """Dismiss open flags on multiple flagged aggregates and restore them to
        approved (Manager/admin) — the bulk form of ``unflag``."""
        if not can_approve_aggregates(request.user):
            return Response({'error': 'admin or manager access required'}, status=status.HTTP_403_FORBIDDEN)
        raw_ids = request.data.get('ids', [])
        if not isinstance(raw_ids, list) or not raw_ids:
            return Response({'error': 'ids list required'}, status=status.HTTP_400_BAD_REQUEST)
        notes = str(request.data.get('notes') or '').strip() or 'Verified correct by admin.'
        aggregate_ids = []
        for value in raw_ids:
            try:
                aggregate_ids.append(int(value))
            except (TypeError, ValueError):
                continue
        if not aggregate_ids:
            return Response({'error': 'ids list required'}, status=status.HTTP_400_BAD_REQUEST)

        from .approval import submitter_ids_for
        is_admin = is_organization_admin(request.user)

        reviewed_at = timezone.now()
        affected_pairs = set()
        self_skipped_ids = set()
        found_ids = set()
        submitters = {}
        unflagged_count = 0
        with transaction.atomic():
            rows = list(
                self.get_queryset().filter(
                    id__in=aggregate_ids, status='flagged',
                ).values(*self._BULK_ROW_FIELDS)
            )
            candidate_ids = {row['id'] for row in rows}
            if candidate_ids:
                list(Aggregate.objects.select_for_update()
                     .filter(id__in=candidate_ids).values_list('id', flat=True))
            submitters = submitter_ids_for(candidate_ids) if candidate_ids else {}
            # Problem B: a Manager may not restore (approve) their own records.
            if not is_admin:
                self_skipped_ids = {
                    i for i in candidate_ids
                    if request.user.id in submitters.get(i, set())
                }
            found_ids = candidate_ids - self_skipped_ids
            affected_pairs = {
                (row['project_id'], row['indicator_id'])
                for row in rows if row['id'] in found_ids
            }
            if found_ids:
                unflagged_count = Aggregate.objects.filter(id__in=found_ids).update(
                    status='approved', copy_paste_verified=True, reviewed_at=reviewed_at,
                    reviewed_by_id=request.user.id, updated_at=reviewed_at,
                )
                AggregateFact.objects.filter(aggregate_id__in=found_ids).update(status='approved')
                Flag.objects.filter(
                    content_type='aggregate', object_id__in=found_ids,
                    status__in=['open', 'in_progress'],
                ).update(status='dismissed', resolution_notes=notes,
                         resolved_at=reviewed_at, resolved_by_id=request.user.id)
            skipped = len(set(aggregate_ids) - candidate_ids)

        for project_id, indicator_id in affected_pairs:
            sync_project_indicator_total(project_id, indicator_id)
        for row in rows:
            if row['id'] not in found_ids:
                continue
            metadata = {'organization_id': row.get('organization_id'),
                        'project_id': row.get('project_id'), 'bulk': True}
            if is_admin and request.user.id in submitters.get(row['id'], set()):
                metadata['self_approved'] = True
            record_audit_event(
                action='unflag', request=request, object_type='aggregate',
                object_id=row['id'],
                description=f"Aggregate {row['id']} flags dismissed and restored to approved (bulk).",
                metadata=metadata,
            )
        self._notify_bulk_status(rows, found_ids, 'approved')
        return Response({'unflagged': unflagged_count, 'skipped': skipped,
                         'self_approval_skipped': len(self_skipped_ids)})

    @action(detail=False, methods=['post'])
    def bulk_delete(self, request):
        """Delete multiple queued aggregates at once."""
        if not can_approve_aggregates(request.user):
            return Response({'error': 'admin or manager access required'}, status=status.HTTP_403_FORBIDDEN)

        raw_ids = request.data.get('ids', [])
        if not isinstance(raw_ids, list) or not raw_ids:
            return Response({'error': 'ids list required'}, status=status.HTTP_400_BAD_REQUEST)

        aggregate_ids = []
        for value in raw_ids:
            try:
                aggregate_ids.append(int(value))
            except (TypeError, ValueError):
                continue

        if not aggregate_ids:
            return Response({'error': 'ids list required'}, status=status.HTTP_400_BAD_REQUEST)

        affected_pairs = set()
        deletable_rows = []
        flagged_skipped = 0
        with transaction.atomic():
            aggregate_rows = list(
                self.get_queryset().filter(id__in=aggregate_ids).values(
                    'id',
                    'project_id',
                    'indicator_id',
                    'organization_id',
                    'status',
                )
            )
            found_ids = {row['id'] for row in aggregate_rows}
            # Safety: flagged rows are under data-quality review and must never be
            # swept up by a bulk delete. Skip them and report the count back so the
            # UI can surface it. (Single-record delete is unaffected.)
            deletable_rows = [row for row in aggregate_rows if row['status'] != 'flagged']
            flagged_skipped = len(aggregate_rows) - len(deletable_rows)
            deletable_ids = {row['id'] for row in deletable_rows}
            # Only re-sync project/indicator totals for rows that were already
            # approved (mirrors perform_destroy).
            affected_pairs = {
                (row['project_id'], row['indicator_id'])
                for row in deletable_rows
                if row['status'] == 'approved'
            }

            if deletable_ids:
                Aggregate.objects.filter(id__in=deletable_ids).delete()

        for project_id, indicator_id in affected_pairs:
            sync_project_indicator_total(project_id, indicator_id)

        for row in deletable_rows:
            record_audit_event(
                action='delete',
                request=request,
                object_type='aggregate',
                object_id=row['id'],
                description=f"Aggregate {row['id']} deleted (bulk).",
                metadata={
                    'organization_id': row.get('organization_id'),
                    'project_id': row.get('project_id'),
                    'bulk': True,
                },
            )

        skipped = len(set(aggregate_ids) - found_ids)
        return Response(
            {
                'deleted': len(deletable_rows),
                'skipped': skipped,
                'flagged_skipped': flagged_skipped,
            }
        )

    @action(detail=True, methods=['post'])
    def flag(self, request, pk=None):
        """Flag an aggregate for data quality review."""
        aggregate = self.get_object()
        reason = str(request.data.get('reason') or 'other')
        description = str(request.data.get('description') or '').strip()
        severity = str(request.data.get('severity') or 'medium')
        priority_map = {
            'low': 'low',
            'medium': 'medium',
            'high': 'high',
            'critical': 'critical',
        }
        flag = Flag.objects.create(
            flag_type='data_quality',
            status='open',
            priority=priority_map.get(severity, 'medium'),
            title=f"Aggregate review flag: {aggregate.indicator.code or aggregate.indicator.name}",
            description=description or f"Aggregate flagged during review ({reason}).",
            content_type='aggregate',
            object_id=aggregate.id,
            organization=aggregate.organization,
            created_by=request.user,
            # Persist the structured reason/severity (not just free text) so the
            # Flags views and the correction modal can show + triage by reason.
            metadata={'review': {'reason': reason, 'severity': severity, 'origin': 'review'}},
        )
        # Carry the reason (+ any description) into the submitter's notification so
        # they see exactly what to fix. Keep it short — the record link has detail.
        notify_detail = description or self._humanize_flag_reason(reason)
        flagged_aggregate = self._mark_review_state(aggregate, 'flagged', detail=notify_detail)
        response_data = AggregateSerializer(flagged_aggregate).data
        response_data['flag_id'] = flag.id
        return Response(response_data)

    @staticmethod
    def _humanize_flag_reason(reason: str) -> str:
        return {
            'duplicate': 'Possible duplicate',
            'incorrect_data': 'Incorrect data',
            'suspicious': 'Suspicious value',
            'incomplete': 'Incomplete data',
            'other': 'Flagged for review',
        }.get(str(reason or '').strip(), 'Flagged for review')

    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):
        """Reject an aggregate so it does not appear in aggregate reporting."""
        aggregate = self.get_object()
        return Response(AggregateSerializer(self._mark_review_state(aggregate, 'rejected')).data)

    @action(detail=True, methods=['post'])
    def unflag(self, request, pk=None):
        """Dismiss data-quality flags on an aggregate.

        Problem A: only a *flagged* record is restored to approved (setting the
        reviewer + re-syncing the indicator total); an already *approved* record
        has its standing flags dismissed without changing the status or the
        original reviewer; any other status (draft/pending/reviewed/rejected) is
        rejected with 400 and nothing changes."""
        from .approval import UNFLAG_REJECT, UNFLAG_RESTORE, classify_unflag
        aggregate = self.get_object()
        # Restoring to approved is a sign-off action → Managers / admins only.
        if not can_approve_aggregates(request.user):
            raise PermissionDenied('Only M&E Managers and admins can dismiss flags and restore an aggregate to approved.')
        disposition = classify_unflag(aggregate.status)
        if disposition == UNFLAG_REJECT:
            return Response(
                {'detail': f"Cannot restore a '{aggregate.status}' record. Only a flagged "
                           "record can be restored to approved; an already-approved record "
                           "can have its standing flags dismissed."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        notes = str(request.data.get('notes') or '').strip()
        audit_extra = None
        if disposition == UNFLAG_RESTORE:
            # flagged → approved IS an approval: block Manager self-approval.
            audit_extra = self._enforce_not_self_approver(aggregate)
        now = timezone.now()
        with transaction.atomic():
            locked = Aggregate.objects.select_for_update().get(pk=aggregate.pk)
            Flag.objects.filter(
                content_type='aggregate', object_id=locked.id,
                status__in=['open', 'in_progress'],
            ).update(
                status='dismissed',
                resolution_notes=notes or 'Verified correct by admin.',
                resolved_at=now, resolved_by_id=request.user.id,
            )
            if disposition == UNFLAG_RESTORE:
                locked.status = 'approved'
                locked.copy_paste_verified = True
                locked.reviewed_at = now
                locked.reviewed_by = request.user
                locked.save(update_fields=['status', 'copy_paste_verified',
                                           'reviewed_at', 'reviewed_by', 'updated_at'])
        if disposition == UNFLAG_RESTORE:
            sync_project_indicator_total(locked.project_id, locked.indicator_id)
        record_audit_event(
            action='unflag',
            request=request,
            object_type='aggregate',
            object_id=aggregate.id,
            organization=aggregate.organization,
            project=aggregate.project,
            description=(
                f'Aggregate {aggregate.id} flags dismissed and restored to approved.'
                if disposition == UNFLAG_RESTORE
                else f'Aggregate {aggregate.id} flags dismissed (already approved; status unchanged).'
            ),
            metadata={'disposition': disposition, **(audit_extra or {})},
        )
        aggregate.refresh_from_db()
        return Response(AggregateSerializer(aggregate).data)

    @action(detail=True, methods=['post'])
    def affirm_correct(self, request, pk=None):
        """Submitter-side resolution: assert a flagged value is correct as-is.

        A reviewer who flags a record today leaves the submitter two choices:
        change the value (auto-resolves the flag) or wait for a Manager to
        ``unflag``. There was no way for the submitter to say "this value is
        actually right, here's why" — re-entering the same number is a no-op that
        leaves the record stuck flagged. This action gives them that path:

          * requires a justification note (recorded as a flag comment),
          * does NOT change the value and does NOT approve it (separation of
            duties — only a Manager approves),
          * moves the record ``flagged`` → ``pending`` so it re-enters the review
            queue, and marks the open flag ``in_progress`` so the reviewer sees it
            is awaiting their decision with the submitter's explanation attached.

        Scope: the caller must be able to WRITE this record (same gate as editing
        its value), so an unrelated org cannot clear another's flag.
        """
        aggregate = self.get_object()
        if aggregate.status != 'flagged':
            return Response(
                {'detail': 'Only a flagged record can be affirmed as correct.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        note = str(request.data.get('note') or request.data.get('notes') or '').strip()
        if not note:
            return Response(
                {'detail': 'A short explanation of why the value is correct is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # Submitter-side write gate (role + org-in-project + indicator assignment +
        # training/live boundary) — identical to editing the record's value.
        self._assert_write_scope(
            project=aggregate.project,
            organization=aggregate.organization,
            indicator=aggregate.indicator,
        )
        previous_status = aggregate.status
        with transaction.atomic():
            open_flags = list(Flag.objects.filter(
                content_type='aggregate',
                object_id=aggregate.id,
                status__in=['open', 'in_progress'],
            ))
            for flag in open_flags:
                FlagComment.objects.create(
                    flag=flag,
                    content=f'Submitter affirms the value is correct: {note}',
                    created_by=request.user,
                )
                if flag.status == 'open':
                    flag.status = 'in_progress'
                    flag.save(update_fields=['status', 'updated_at'])
            aggregate.status = 'pending'
            aggregate.reviewed_at = None
            aggregate.reviewed_by = None
            aggregate.save(update_fields=['status', 'reviewed_at', 'reviewed_by', 'updated_at'])
        # Tell the reviewers it is back in their queue (not the submitter — they
        # are the actor here), mirroring a fresh submission.
        self._notify_pending_submission(aggregate)
        record_audit_event(
            action='update',
            request=request,
            object_type='aggregate',
            object_id=aggregate.id,
            organization=aggregate.organization,
            project=aggregate.project,
            description=(
                f'Aggregate {aggregate.id} affirmed-correct by submitter '
                f'(status {previous_status} → pending); value unchanged.'
            ),
            metadata={'previous_status': previous_status, 'new_status': 'pending',
                      'affirm_note': note, 'flags_touched': [f.id for f in open_flags]},
        )
        response_data = AggregateSerializer(aggregate).data
        response_data['affirmed'] = True
        return Response(response_data)

    @action(detail=False, methods=['post'])
    def detect_copy_paste(self, request):
        """Detect and flag org-period groups where 5+ indicators share the same value.
        Skips any aggregate that has been marked copy_paste_verified=True by an admin."""
        min_count = max(2, int(request.data.get('min_count') or 5))
        tolerance = min(0.5, float(request.data.get('tolerance') or 0.05))
        project_id = request.data.get('project_id')
        dry_run = bool(request.data.get('dry_run'))

        qs = Aggregate.objects.filter(
            status__in=['approved', 'pending', 'reviewed'],
            copy_paste_verified=False,
        ).select_related('indicator', 'organization', 'project')
        if project_id:
            qs = qs.filter(project_id=project_id)

        from collections import defaultdict
        groups = defaultdict(list)
        for agg in qs:
            total = self._extract_total(agg.value)
            if total > 0:
                key = (agg.organization_id, agg.project_id, agg.period_start, agg.period_end)
                groups[key].append((agg, total))

        flagged_groups = []
        for (org_id, proj_id, period_start, period_end), agg_totals in groups.items():
            if len(agg_totals) < min_count:
                continue
            sorted_totals = sorted(t for _, t in agg_totals)
            median = sorted_totals[len(sorted_totals) // 2]
            if median < 10:
                continue
            within = [(agg, t) for agg, t in agg_totals if abs(t - median) / median <= tolerance]
            if len(within) >= min_count:
                flagged_groups.append({
                    'org': within[0][0].organization,
                    'period_start': period_start,
                    'period_end': period_end,
                    'median': median,
                    'aggregates': [agg for agg, _ in within],
                })

        if dry_run:
            return Response({
                'total_groups': len(flagged_groups),
                'total_aggregates': sum(len(g['aggregates']) for g in flagged_groups),
                'groups': [
                    {
                        'org': g['org'].name,
                        'period': f"{g['period_start']} – {g['period_end']}",
                        'median': g['median'],
                        'count': len(g['aggregates']),
                        'indicators': [a.indicator.code or a.indicator.name for a in g['aggregates']],
                    }
                    for g in flagged_groups
                ],
            })

        created_flags = 0
        flagged_aggs = 0
        with transaction.atomic():
            for group in flagged_groups:
                org = group['org']
                indicator_codes = ', '.join(
                    a.indicator.code or a.indicator.name for a in group['aggregates']
                )
                cluster_desc = (
                    f"Copy-paste pattern: {len(group['aggregates'])} indicators all report "
                    f"≈{group['median']:.0f} for {org.name} "
                    f"({group['period_start']} – {group['period_end']}). "
                    f"Indicators: {indicator_codes}"
                )
                for agg in group['aggregates']:
                    if agg.status == 'flagged':
                        continue
                    already = Flag.objects.filter(
                        content_type='aggregate',
                        object_id=agg.id,
                        flag_type='data_quality',
                        status='open',
                    ).exists()
                    if already:
                        continue
                    Flag.objects.create(
                        flag_type='data_quality',
                        status='open',
                        priority='high',
                        title=f"Copy-paste pattern: {agg.indicator.code or agg.indicator.name}",
                        description=cluster_desc,
                        content_type='aggregate',
                        object_id=agg.id,
                        organization=org,
                        created_by=request.user,
                    )
                    agg.status = 'flagged'
                    agg.save(update_fields=['status', 'updated_at'])
                    created_flags += 1
                    flagged_aggs += 1

        return Response({
            'groups_detected': len(flagged_groups),
            'flags_created': created_flags,
            'aggregates_flagged': flagged_aggs,
        })

