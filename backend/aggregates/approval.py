"""Aggregate review/approval rules, as one cohesive service object.

``ApprovalService`` is the single home of the review/approval *rules* enforced by
the ``AggregateViewSet`` actions (Problems A/B/C):

  * Problem A — what an ``unflag`` may legally do for each status
    (``classify_unflag``);
  * Problem B — who counts as a record's "submitter" (``created_by`` OR the last
    person to change its value, read from the ``audit`` trail) and whether a
    caller would be approving their own data (``submitter_ids_for`` /
    ``self_approval_extra`` / ``self_skipped_ids``);
  * the legal review-state transitions (``REVIEW_TRANSITIONS`` /
    ``assert_transition_allowed``);
  * closing flags on approval / on correction (``resolve_flags_on_approval`` /
    ``resolve_open_correction_flags``).

The viewset still owns the HTTP layer, DB transaction, row locking,
notifications and audit events; it instantiates ``ApprovalService(user)`` and
delegates the decisions here. Keeping the rules in one testable object (instead
of scattered across a 3k-line viewset) is the point of this module.

Module-level ``SELF_APPROVE_MESSAGE``, ``UNFLAG_*``, ``classify_unflag`` and
``submitter_ids_for`` remain as thin aliases for existing importers (e.g. the
``report_approval_integrity`` command).
"""
from __future__ import annotations

import logging

from rest_framework.exceptions import PermissionDenied, ValidationError

logger = logging.getLogger(__name__)

SELF_APPROVE_MESSAGE = (
    "You submitted or last changed this record, so another Manager or an "
    "admin must approve it."
)

# ``unflag`` disposition by the record's current status (Problem A).
UNFLAG_RESTORE = "restore"            # flagged      -> approved (+reviewer, dismiss flags)
UNFLAG_DISMISS_ONLY = "dismiss_only"  # approved      -> dismiss flags, keep status + reviewer
UNFLAG_REJECT = "reject"              # anything else -> 400, change nothing


class ApprovalService:
    """Review/approval rules for aggregates. Instantiate per request with the
    acting user; methods that only *decide* are class/static methods."""

    SELF_APPROVE_MESSAGE = SELF_APPROVE_MESSAGE
    UNFLAG_RESTORE = UNFLAG_RESTORE
    UNFLAG_DISMISS_ONLY = UNFLAG_DISMISS_ONLY
    UNFLAG_REJECT = UNFLAG_REJECT

    # Statuses that represent review work already done (an identical re-upload
    # must not knock these back to pending).
    REVIEW_LOCKED_STATUSES = {"reviewed", "approved"}

    # Allowed review-state transitions (audit finding P1): a record may only
    # become ``approved`` from the review queue (pending/reviewed) — never straight
    # from draft/flagged/rejected. Every other target stays permissive. The
    # flag-dismissal restore (flagged -> approved) is the separate Manager-only
    # ``unflag`` path and does not route through this map.
    REVIEW_TRANSITIONS = {
        "pending": {"draft", "pending", "reviewed", "flagged", "rejected", "approved"},
        "reviewed": {"draft", "pending", "reviewed", "flagged", "approved"},
        "flagged": {"draft", "pending", "reviewed", "flagged", "rejected", "approved"},
        "rejected": {"draft", "pending", "reviewed", "flagged", "rejected", "approved"},
        "approved": {"pending", "reviewed"},
    }

    def __init__(self, user):
        self.user = user

    # ── Pure decisions ───────────────────────────────────────────────────────
    @classmethod
    def classify_unflag(cls, current_status: str) -> str:
        """Decide what an ``unflag`` is allowed to do for ``current_status``."""
        if current_status == "flagged":
            return cls.UNFLAG_RESTORE
        if current_status == "approved":
            return cls.UNFLAG_DISMISS_ONLY
        return cls.UNFLAG_REJECT

    @classmethod
    def assert_transition_allowed(cls, previous_status: str, target_status: str) -> None:
        """Raise ``ValidationError`` if ``previous_status -> target_status`` is not
        a legal review transition. Same-status is an idempotent no-op."""
        if previous_status == target_status:
            return
        if previous_status in cls.REVIEW_TRANSITIONS.get(target_status, set()):
            return
        if target_status == "approved":
            detail = (
                f"Cannot approve a '{previous_status}' record. It must pass "
                "through review (pending or reviewed) before approval."
            )
        else:
            detail = (
                f"Cannot change status from '{previous_status}' to '{target_status}'."
            )
        raise ValidationError(detail)

    @staticmethod
    def submitter_ids_for(aggregate_ids) -> dict[int, set[int]]:
        """Map each aggregate id -> the set of user ids who "own" its value:
        ``created_by`` plus the actor of the most recent create/update audit
        event (status-change events use review/approve/… actions and are ignored).

        Two queries for the whole id set, so the bulk endpoints never issue a
        query per record.
        """
        from audit.models import AuditEvent

        from .models import Aggregate

        ids: list[int] = []
        for value in aggregate_ids:
            try:
                ids.append(int(value))
            except (TypeError, ValueError):
                continue
        result: dict[int, set[int]] = {i: set() for i in ids}
        if not ids:
            return result

        for agg_id, created_by_id in Aggregate.objects.filter(id__in=ids).values_list(
            "id", "created_by_id"
        ):
            if created_by_id:
                result[agg_id].add(created_by_id)

        seen: set[int] = set()
        for event in (
            AuditEvent.objects.filter(
                object_type="aggregate",
                object_id__in=[str(i) for i in ids],
                action__in=["create", "update"],
            )
            .order_by("object_id", "-created_at", "-id")
            .values("object_id", "actor_id")
        ):
            try:
                oid = int(event["object_id"])
            except (TypeError, ValueError):
                continue
            if oid in seen or oid not in result:
                continue
            seen.add(oid)
            if event["actor_id"]:
                result[oid].add(event["actor_id"])
        return result

    def submitters(self, aggregate) -> set[int]:
        return self.submitter_ids_for([aggregate.id]).get(aggregate.id, set())

    # ── Self-approval (Problem B) ────────────────────────────────────────────
    def is_admin(self) -> bool:
        from organizations.access import is_organization_admin

        return is_organization_admin(self.user)

    def self_approval_extra(self, aggregate) -> dict | None:
        """A Manager may not approve data they submitted/last changed → raise 403.
        Admins/superusers may, tagged ``self_approved=True`` for the audit event.
        Returns the audit-metadata extra (``{'self_approved': True}`` or ``None``)."""
        if self.user.id in self.submitters(aggregate):
            if self.is_admin():
                return {"self_approved": True}
            raise PermissionDenied(self.SELF_APPROVE_MESSAGE)
        return None

    def self_skipped_ids(self, candidate_ids, submitter_map: dict[int, set[int]]) -> set[int]:
        """The caller's OWN records among ``candidate_ids`` (empty for admins, who
        may self-approve). ``submitter_map`` is a pre-fetched ``submitter_ids_for``."""
        if self.is_admin():
            return set()
        return {i for i in candidate_ids if self.user.id in submitter_map.get(i, set())}

    # ── Flag resolution (DB writes; no notifications) ────────────────────────
    def resolve_flags_on_approval(self, aggregate) -> None:
        """Close any flag still open/in-progress on a record at approval time.
        Approval is an explicit human sign-off, so (unlike the correction path)
        this does NOT skip consistency flags. Best-effort."""
        from django.utils import timezone

        from flags.models import Flag

        try:
            for flag in Flag.objects.filter(
                content_type="aggregate", object_id=aggregate.id,
                status__in=["open", "in_progress"],
            ):
                flag.status = "resolved"
                flag.resolution_notes = flag.resolution_notes or "Resolved on approval of the record."
                flag.resolved_at = timezone.now()
                flag.resolved_by = self.user
                flag.save(update_fields=[
                    "status", "resolution_notes", "resolved_at", "resolved_by", "updated_at",
                ])
        except Exception:  # flag bookkeeping must never break the approval
            logger.exception(
                "Flag resolve-on-approval failed for aggregate %s", getattr(aggregate, "pk", None)
            )

    def resolve_open_correction_flags(self, aggregate, *, note: str) -> None:
        """Close open data-quality flags once a flagged aggregate's value has been
        corrected and resubmitted. Consistency (coherence) flags are owned by the
        save-time signal, so they are skipped here. Never blocks the write."""
        from django.utils import timezone

        from flags.models import Flag

        from . import data_quality as dq

        try:
            for flag in Flag.objects.filter(
                content_type="aggregate", object_id=aggregate.id, status="open",
            ):
                if (flag.metadata or {}).get("category") == dq.CATEGORY_CONSISTENCY:
                    continue  # owned by the coherence signal
                flag.status = "resolved"
                flag.resolution_notes = note
                flag.resolved_at = timezone.now()
                flag.resolved_by = self.user
                flag.save(update_fields=[
                    "status", "resolution_notes", "resolved_at", "resolved_by", "updated_at",
                ])
        except Exception:  # flag bookkeeping must never break the primary write
            logger.exception(
                "Correction flag auto-resolve failed for aggregate %s", getattr(aggregate, "pk", None)
            )


# ── Back-compat module-level aliases (existing importers) ────────────────────
classify_unflag = ApprovalService.classify_unflag
submitter_ids_for = ApprovalService.submitter_ids_for


def submitter_ids(aggregate) -> set[int]:
    """Single-record convenience wrapper around :meth:`ApprovalService.submitter_ids_for`."""
    return ApprovalService.submitter_ids_for([aggregate.id]).get(aggregate.id, set())
