"""Shared canonical roll-up / de-duplication — the single source of truth.

Duplicate indicators were merged by marking the old copy ``is_deprecated=True``
and pointing ``canonical_indicator`` at the main indicator. The old copies stay
usable so previously downloaded workbooks still upload. The side effect: a CSO
could enter the same figure under BOTH the old and the main indicator for the
same organisation + period, and every surface that rolls a metric up to its
canonical then counts that figure twice.

This module is the ONE place that

  * resolves an indicator to its FINAL canonical, following ``A -> B -> C``
    chains and guarding against loops (an *inactive* main indicator still counts
    as the main), and
  * collapses duplicate submissions so each
    ``(canonical_indicator, organization, project, period_start, period_end)``
    is counted exactly once.

It NEVER modifies or deletes stored ``Aggregate`` rows and runs no data
migrations — it only decides which rows "win" a read-time roll-up, and returns
the winning / losing aggregate ids so both roll-up substrates (iterating
``Aggregate`` rows, and ``GROUP BY`` over the derived ``AggregateFact`` table)
reach the same answer.

De-dup rules, per group ``(canonical_id, org, project, period_start, period_end)``:
  1. Resolve each indicator to its final canonical (chains; loop-guarded).
  2. Group records by the key above.
  3. One record in a group -> use it.
  4. Several with the same total AND the same disaggregates -> count once.
  5. Several with different values -> use the record on the MAIN (canonical)
     indicator if there is one, else the most-recently-updated record. They are
     never summed together. An idempotent ``data_quality`` "Merge conflict" flag
     is raised (only when ``emit_flags=True`` — read endpoints stay side-effect
     free; the verification command and the data-quality run opt in).
  6. Disaggregates follow the same chosen record as the total — one record wins
     the whole group.

The period grouping is produced by :func:`period_key`, deliberately isolated so
a future "fold a mis-selected month into its fiscal quarter" mode can be swapped
in without touching the de-dup logic.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from indicators.models import Indicator

from .facts import flatten_value

MERGE_CONFLICT_CATEGORY = "merge_conflict"


# ── canonical resolution (chains + loop guard) ─────────────────────────────────
def build_canonical_link_map() -> dict[int, int | None]:
    """``{indicator_id: immediate canonical_indicator_id or None}`` in one query."""
    return {
        ind_id: canon_id
        for ind_id, canon_id in Indicator.objects.values_list("id", "canonical_indicator_id")
    }


def resolve_final_canonical(indicator_id, link_map, cache=None):
    """Follow ``canonical_indicator`` links to the final canonical id.

    Follows ``A -> B -> C`` chains; a self-link or a cycle stops resolution at
    the node where the loop closes (so a corrupt ``A -> B -> A`` never spins).
    ``None`` in, ``None`` out. ``cache`` memoises every node visited on the path.
    """
    if indicator_id is None:
        return None
    if cache is not None and indicator_id in cache:
        return cache[indicator_id]
    path = []
    guard = set()
    current = indicator_id
    while True:
        if current in guard:          # loop detected -> stop here
            break
        guard.add(current)
        path.append(current)
        parent = link_map.get(current)
        if parent is None or parent == current:
            break
        current = parent
    if cache is not None:
        for node in path:
            cache[node] = current
    return current


def cluster_indicator_ids() -> set[int]:
    """Ids that can possibly participate in a duplicate group — a deprecated
    variant (has a canonical) or a canonical that has at least one variant. Any
    other indicator is always a sole winner, so roll-ups can skip de-dup for it.
    """
    deprecated = set(
        Indicator.objects.filter(canonical_indicator__isnull=False)
        .values_list("id", flat=True)
    )
    canonical_with_variants = set(
        Indicator.objects.filter(deprecated_variants__isnull=False)
        .values_list("id", flat=True)
    )
    return deprecated | canonical_with_variants


# ── value signature ("same total AND same disaggregates") ──────────────────────
def value_signature(value) -> tuple:
    """A hashable signature of an aggregate ``value`` that is equal iff two
    records carry the same total *and* the same disaggregate breakdown. Built
    from :func:`aggregates.facts.flatten_value` so it mirrors exactly what the
    roll-ups sum."""
    leaves = sorted(
        (p, s, b, format(Decimal(a), "f")) for (p, s, b, a) in flatten_value(value)
    )
    total = sum((Decimal(a) for (_p, _s, _b, a) in flatten_value(value)), Decimal("0"))
    return (format(total, "f"), tuple(leaves))


# ── de-dup core ────────────────────────────────────────────────────────────────
def period_key(aggregate):
    """Grouping key for the period dimension.

    Exact ``(period_start, period_end)`` — so monthly and quarterly rows are NOT
    merged (the approved default). Isolated here so a future read-time
    month->fiscal-quarter fold can replace it in one place.
    """
    return (aggregate.period_start, aggregate.period_end)


@dataclass
class ConflictInfo:
    canonical_id: int
    organization_id: int
    project_id: int
    period_start: object
    period_end: object
    codes: list[str]
    winner_id: int
    winner_indicator_id: int
    anchor_id: int
    members: list[dict] = field(default_factory=list)


@dataclass
class DedupResult:
    winner_ids: set[int] = field(default_factory=set)
    loser_ids: set[int] = field(default_factory=set)
    conflicts: list[ConflictInfo] = field(default_factory=list)


def _mains(members, canonical):
    return [m for m in members if m.indicator_id == canonical]


def _identical_winner(members, canonical):
    """Count-once representative: prefer the main-indicator row, else lowest id."""
    pool = _mains(members, canonical) or members
    return min(pool, key=lambda m: m.id)


def _conflict_winner(members, canonical):
    """Different values: the main-indicator row if present, else most recently
    updated (tie-break: higher id). Never a sum."""
    pool = _mains(members, canonical) or members
    return max(pool, key=lambda m: (m.updated_at, m.id))


def _flag_anchor(members, canonical):
    """Stable aggregate the conflict flag hangs off, so re-runs refresh one flag
    instead of creating new ones: the main-indicator row if present, else the
    lowest-id member. Independent of ``updated_at`` (which the winner uses)."""
    pool = _mains(members, canonical) or members
    return min(pool, key=lambda m: m.id)


def deduplicate_aggregates(
    aggregates,
    *,
    link_map=None,
    canon_cache=None,
    emit_flags=False,
    run_label="",
    actor=None,
) -> DedupResult:
    """Partition ``aggregates`` into winners / losers per the module rules.

    ``aggregates`` is any iterable of objects exposing ``id``, ``indicator_id``,
    ``organization_id``, ``project_id``, ``period_start``, ``period_end``,
    ``value`` and ``updated_at``. When ``emit_flags`` is set, callers must also
    provide ``.indicator`` and ``.organization`` (``select_related``) so a
    "Merge conflict" data-quality flag can be raised idempotently.
    """
    if link_map is None:
        link_map = build_canonical_link_map()
    if canon_cache is None:
        canon_cache = {}

    groups: dict[tuple, list] = defaultdict(list)
    for agg in aggregates:
        canonical = resolve_final_canonical(agg.indicator_id, link_map, canon_cache)
        key = (canonical, agg.organization_id, agg.project_id) + period_key(agg)
        groups[key].append(agg)

    result = DedupResult()
    for key, members in groups.items():
        if len(members) == 1:
            result.winner_ids.add(members[0].id)
            continue
        canonical = key[0]
        signatures = {value_signature(m.value) for m in members}
        if len(signatures) == 1:
            winner = _identical_winner(members, canonical)
            result.winner_ids.add(winner.id)
            result.loser_ids.update(m.id for m in members if m.id != winner.id)
            continue
        # Conflict: differing values in one group.
        winner = _conflict_winner(members, canonical)
        anchor = _flag_anchor(members, canonical)
        result.winner_ids.add(winner.id)
        result.loser_ids.update(m.id for m in members if m.id != winner.id)
        result.conflicts.append(_build_conflict(key, members, winner, anchor, canonical))
        if emit_flags:
            _raise_merge_conflict_flag(key, members, winner, anchor, canonical,
                                       run_label=run_label, actor=actor)
    return result


def _agg_total(value) -> float:
    return float(sum((Decimal(a) for (_p, _s, _b, a) in flatten_value(value)), Decimal("0")))


def _indicator_code(agg) -> str:
    ind = getattr(agg, "indicator", None)
    if ind is not None:
        return ind.code or ind.name or str(agg.indicator_id)
    return str(agg.indicator_id)


def _build_conflict(key, members, winner, anchor, canonical) -> ConflictInfo:
    canonical_id, organization_id, project_id, period_start, period_end = key
    return ConflictInfo(
        canonical_id=canonical_id,
        organization_id=organization_id,
        project_id=project_id,
        period_start=period_start,
        period_end=period_end,
        codes=sorted({_indicator_code(m) for m in members}),
        winner_id=winner.id,
        winner_indicator_id=winner.indicator_id,
        anchor_id=anchor.id,
        members=[
            {
                "aggregate_id": m.id,
                "indicator_id": m.indicator_id,
                "code": _indicator_code(m),
                "total": _agg_total(m.value),
            }
            for m in members
        ],
    )


def _raise_merge_conflict_flag(key, members, winner, anchor, canonical, *, run_label="", actor=None):
    """Idempotent ``data_quality`` flag for a conflicting duplicate group.

    Hangs off a STABLE anchor aggregate so re-runs refresh the single open flag
    rather than creating duplicates. Never raises into the caller.
    """
    from .data_quality_checks import upsert_dq_flag

    conflict = _build_conflict(key, members, winner, anchor, canonical)
    org_name = getattr(getattr(anchor, "organization", None), "name", conflict.organization_id)
    period = f"{conflict.period_start} to {conflict.period_end}"
    codes = ", ".join(conflict.codes)
    lines = "; ".join(f"{m['code']}={m['total']:g}" for m in conflict.members)
    try:
        upsert_dq_flag(
            category=MERGE_CONFLICT_CATEGORY,
            aggregate=anchor,
            severity="high",
            title=f"Merge conflict: {codes}, {org_name}, {period}",
            description=(
                "Deprecated and main indicator variants were reported with "
                f"different values for the same organisation and period ({lines}). "
                f"The roll-up counts the value on indicator {conflict.winner_indicator_id} "
                "once; it does not add the variants together."
            ),
            details={
                "canonical_id": conflict.canonical_id,
                "organization_id": conflict.organization_id,
                "project_id": conflict.project_id,
                "period_start": str(conflict.period_start),
                "period_end": str(conflict.period_end),
                "winner_aggregate_id": conflict.winner_id,
                "winner_indicator_id": conflict.winner_indicator_id,
                "members": conflict.members,
            },
            run_label=run_label,
            actor=actor,
        )
    except Exception:  # a flag write must never break a roll-up / verification
        import logging
        logging.getLogger(__name__).exception(
            "merge-conflict flag upsert failed for anchor aggregate %s", getattr(anchor, "id", None)
        )


# ── adapters for the two roll-up substrates ────────────────────────────────────
def duplicate_loser_aggregate_ids(aggregate_qs, *, link_map=None, canon_cache=None,
                                  emit_flags=False, run_label="", actor=None) -> set[int]:
    """Loser aggregate ids within an ``Aggregate`` queryset. Only aggregates on
    cluster indicators can lose, so the scan is restricted to them."""
    cluster = cluster_indicator_ids()
    if not cluster:
        return set()
    candidates = aggregate_qs.filter(indicator_id__in=cluster)
    if emit_flags:
        candidates = candidates.select_related("indicator", "organization")
    return deduplicate_aggregates(
        candidates, link_map=link_map, canon_cache=canon_cache,
        emit_flags=emit_flags, run_label=run_label, actor=actor,
    ).loser_ids


def exclude_duplicate_facts(fact_qs):
    """Return ``fact_qs`` with duplicate (loser) aggregate rows removed, so a
    ``GROUP BY canonical_indicator_id`` + ``SUM`` counts each
    (canonical, org, project, period) once.

    Scopes the loser computation to exactly the aggregates feeding this fact
    queryset, restricted to cluster indicators (the only ones that can lose).
    """
    from .models import Aggregate

    cluster = cluster_indicator_ids()
    if not cluster:
        return fact_qs
    candidates = Aggregate.objects.filter(
        id__in=fact_qs.values("aggregate_id"),
        indicator_id__in=cluster,
    )
    losers = deduplicate_aggregates(candidates).loser_ids
    if not losers:
        return fact_qs
    return fact_qs.exclude(aggregate_id__in=losers)
