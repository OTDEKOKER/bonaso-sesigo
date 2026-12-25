"""Read-only verification: naive vs de-duplicated canonical roll-up totals.

Compares, per canonical indicator, the NAIVE sum (every approved aggregate
mapped to the canonical, which double-counts a figure entered under both the old
and the main indicator) against the DE-DUPLICATED total produced by
``aggregates.canonical_rollup`` (each (canonical, org, project, period) counted
once). Also prints a monthly-vs-quarterly audit so a period-folding decision can
be made from the actual data.

    python manage.py rollup_check --project 2
    python manage.py rollup_check --project 2 --flags   # also raise/refresh
                                                        # idempotent conflict flags

Expected for project 2 (the merged NAHPA SC 2025/26 pairs):
    445 (+331): naive 9,710 -> de-duplicated 5,819
    446 (+339): naive 229   -> de-duplicated 143

Never modifies or deletes Aggregate rows. ``--flags`` is the only writing mode
and it only upserts Flag rows (idempotent).
"""
from __future__ import annotations

from collections import defaultdict

from django.core.management.base import BaseCommand

from aggregates.canonical_rollup import (
    build_canonical_link_map,
    cluster_indicator_ids,
    deduplicate_aggregates,
    resolve_final_canonical,
)
from aggregates.models import Aggregate
from analysis.services.coordinator_rollups import aggregate_total
from indicators.models import Indicator


def _period_days(agg) -> int:
    return (agg.period_end - agg.period_start).days + 1


def _period_kind(days: int) -> str:
    if 28 <= days <= 31:
        return "monthly"
    if 89 <= days <= 92:
        return "quarterly"
    if 365 <= days <= 366:
        return "annual"
    return "other"


class Command(BaseCommand):
    help = "Read-only: compare naive vs de-duplicated canonical roll-up totals."

    def add_arguments(self, parser):
        parser.add_argument("--project", type=int, default=None,
                            help="Restrict to one project id (default: all).")
        parser.add_argument("--status", default="approved",
                            help="Aggregate status to include ('approved' default, or 'all').")
        parser.add_argument("--flags", action="store_true",
                            help="Also raise/refresh idempotent merge-conflict flags (writes Flag rows only).")

    def handle(self, *args, **opts):
        project_id = opts["project"]
        status = opts["status"]

        qs = Aggregate.objects.select_related("indicator", "organization")
        if status and status != "all":
            qs = qs.filter(status=status)
        if project_id is not None:
            qs = qs.filter(project_id=project_id)

        link_map = build_canonical_link_map()
        cache: dict[int, int] = {}
        cluster = cluster_indicator_ids()

        aggregates = list(qs)
        scope = f"project {project_id}" if project_id is not None else "all projects"
        self.stdout.write(f"rollup_check — {scope}, status={status}, {len(aggregates)} aggregates\n")

        if not aggregates:
            self.stdout.write("No aggregates in scope.")
            return

        # Naive vs de-duplicated totals per final canonical.
        naive: dict[int, float] = defaultdict(float)
        variant_codes: dict[int, set[str]] = defaultdict(set)
        for a in aggregates:
            if not a.indicator_id:
                continue
            canon = resolve_final_canonical(a.indicator_id, link_map, cache)
            naive[canon] += aggregate_total(a.value)
            variant_codes[canon].add(a.indicator.code or str(a.indicator_id))

        result = deduplicate_aggregates(aggregates, link_map=link_map, canon_cache=cache)
        losers = result.loser_ids
        dedup: dict[int, float] = defaultdict(float)
        for a in aggregates:
            if a.id in losers or not a.indicator_id:
                continue
            canon = resolve_final_canonical(a.indicator_id, link_map, cache)
            dedup[canon] += aggregate_total(a.value)

        changed = [c for c in naive if abs(naive[c] - dedup.get(c, 0.0)) > 1e-6]
        changed.sort(key=lambda c: -(naive[c] - dedup.get(c, 0.0)))

        meta = {i.id: i for i in Indicator.objects.filter(id__in=list(naive.keys()))}

        self.stdout.write("Canonicals whose total changes after de-duplication")
        self.stdout.write("-" * 72)
        if not changed:
            self.stdout.write("  (none — no duplicate submissions in scope)")
        for c in changed:
            ind = meta.get(c)
            name = ind.name if ind else f"Indicator {c}"
            code = ind.code if ind else str(c)
            others = sorted(x for x in variant_codes[c] if x != code)
            variants = f" (+{', '.join(others)})" if others else ""
            n = naive[c]
            d = dedup.get(c, 0.0)
            self.stdout.write(
                f"  {code}{variants}  {name[:46]!s:48}"
                f" naive {n:12,.0f} -> de-duplicated {d:12,.0f}  (removed {n - d:,.0f})"
            )

        self.stdout.write("")
        self.stdout.write(
            f"Conflicts (duplicate rows with DIFFERENT values): {len(result.conflicts)}"
        )
        for conf in result.conflicts[:40]:
            codes = ", ".join(conf.codes)
            self.stdout.write(
                f"  - canonical {conf.canonical_id}, org {conf.organization_id}, "
                f"{conf.period_start}..{conf.period_end}: {codes} "
                f"-> kept indicator {conf.winner_indicator_id}"
            )
        if len(result.conflicts) > 40:
            self.stdout.write(f"  ... and {len(result.conflicts) - 40} more")

        self._monthly_audit(aggregates, link_map, cache, cluster, meta)

        if opts["flags"]:
            self.stdout.write("")
            self.stdout.write("Raising/refreshing idempotent merge-conflict flags ...")
            cluster_aggs = [a for a in aggregates if a.indicator_id in cluster]
            flagged = deduplicate_aggregates(
                cluster_aggs, link_map=link_map, canon_cache=cache,
                emit_flags=True, run_label="rollup_check",
            )
            self.stdout.write(f"  {len(flagged.conflicts)} conflict flag(s) upserted.")

    def _monthly_audit(self, aggregates, link_map, cache, cluster, meta):
        """Show monthly vs quarterly reporting, so a month->quarter folding
        decision can be made from the data (no changes are made here)."""
        self.stdout.write("")
        self.stdout.write("Monthly-vs-quarterly audit")
        self.stdout.write("-" * 72)
        kinds: dict[str, int] = defaultdict(int)
        for a in aggregates:
            kinds[_period_kind(_period_days(a))] += 1
        for kind in ("monthly", "quarterly", "annual", "other"):
            if kinds.get(kind):
                self.stdout.write(f"  {kind:10} rows: {kinds[kind]:,}")

        if not kinds.get("monthly"):
            self.stdout.write("  No monthly-length rows in scope — nothing to fold.")
            return

        # For cluster canonicals, show (canonical, org) groups that mix period
        # windows or repeat a month — the ambiguous cases to eyeball.
        groups: dict[tuple, list] = defaultdict(list)
        for a in aggregates:
            if a.indicator_id not in cluster:
                continue
            canon = resolve_final_canonical(a.indicator_id, link_map, cache)
            groups[(canon, a.organization_id)].append(a)

        shown = 0
        self.stdout.write("")
        self.stdout.write("  Merged-indicator (canonical, org) groups with >1 period window:")
        for (canon, org_id), rows in groups.items():
            windows = {(r.period_start, r.period_end) for r in rows}
            if len(windows) <= 1:
                continue
            if shown >= 25:
                self.stdout.write("    ... (truncated)")
                break
            ind = meta.get(canon)
            code = ind.code if ind else str(canon)
            self.stdout.write(f"    {code} / org {org_id}:")
            for (ps, pe) in sorted(windows):
                total = sum(
                    aggregate_total(r.value) for r in rows
                    if (r.period_start, r.period_end) == (ps, pe)
                )
                self.stdout.write(
                    f"       {ps}..{pe}  [{_period_kind((pe - ps).days + 1)}]  total {total:,.0f}"
                )
            shown += 1
        if shown == 0:
            self.stdout.write("    (none)")
