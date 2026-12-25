"""Shared approval-integrity rules for aggregate review.

A single place for the rules enforced by ``approve`` / ``bulk_approve`` /
``unflag`` / ``bulk_unflag`` so every endpoint behaves identically:

  * who counts as a record's "submitter" — ``created_by`` OR the last person to
    change its value (read from the ``audit`` trail, no new column needed) —
    Problem B;
  * what an ``unflag`` may legally do for each status — Problem A.

Deliberately pure/stateless: the views own the DB writes, the transaction, the
audit events and the notifications, so training/live scope and existing
behaviour are unchanged. These helpers only *decide*.
"""
from __future__ import annotations

SELF_APPROVE_MESSAGE = (
    "You submitted or last changed this record, so another Manager or an "
    "admin must approve it."
)

# ``unflag`` disposition by the record's current status (Problem A).
UNFLAG_RESTORE = "restore"            # flagged      -> approved (+reviewer, dismiss flags)
UNFLAG_DISMISS_ONLY = "dismiss_only"  # approved      -> dismiss flags, keep status + reviewer
UNFLAG_REJECT = "reject"              # anything else -> 400, change nothing


def classify_unflag(current_status: str) -> str:
    """Decide what an ``unflag`` is allowed to do for ``current_status``."""
    if current_status == "flagged":
        return UNFLAG_RESTORE
    if current_status == "approved":
        return UNFLAG_DISMISS_ONLY
    return UNFLAG_REJECT


def submitter_ids_for(aggregate_ids) -> dict[int, set[int]]:
    """Map each aggregate id -> the set of user ids who "own" its value.

    A record's value is "owned" by its ``created_by`` AND by whoever last
    changed the value. ``perform_update`` does not touch ``created_by``, so the
    last value-changer is read from the audit trail: the actor of the most recent
    ``create``/``update`` ``AuditEvent`` for the aggregate (status-change events
    use ``review``/``approve``/… actions and are correctly ignored here).

    Uses exactly two queries for the whole id set (one over ``Aggregate``, one
    over ``AuditEvent``), so the bulk endpoints never issue a query per record.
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

    # ``object_id`` is stored as text on AuditEvent. Ordering by object_id then
    # newest-first means the first row seen per id is its latest value change.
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


def submitter_ids(aggregate) -> set[int]:
    """Single-record convenience wrapper around :func:`submitter_ids_for`."""
    return submitter_ids_for([aggregate.id]).get(aggregate.id, set())
