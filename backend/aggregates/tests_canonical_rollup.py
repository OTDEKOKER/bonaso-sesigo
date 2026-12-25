"""Tests for the shared canonical roll-up / de-duplication (count-once).

Covers the rules in ``aggregates.canonical_rollup``: identical duplicates count
once, main-only / variant-only pass through, conflicting values keep the
main/most-recent one with a single idempotent flag, chain resolution + inactive
main, and that differing periods (monthly vs quarterly) are never merged. Also
checks the two roll-up substrates (fact ``GROUP BY`` and the coordinator spec
engine) and the chain-following ``canonical_id_map``.
"""
from datetime import date

from django.test import TestCase

from aggregates.canonical_rollup import (
    build_canonical_link_map,
    deduplicate_aggregates,
    exclude_duplicate_facts,
    resolve_final_canonical,
)
from aggregates.facts import sync_facts_for_aggregate
from aggregates.models import Aggregate, AggregateFact
from aggregates.rollups import rollup_facts
from analysis.services.coordinator_rollups import compute_actuals_for_specs
from flags.models import Flag
from indicators.canonical import canonical_id_map
from indicators.models import Indicator
from organizations.models import Organization
from projects.models import Project
from users.models import User


class CanonicalRollupTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Org R', code='ORG_R', type='district')
        cls.admin = User.objects.create_user(
            username='rollup_admin', email='r@example.com',
            password='TestPass123!', role='admin', organization=cls.org,
        )
        cls.project = Project.objects.create(
            name='Rollup Project', code='ROLL-1',
            start_date=date(2026, 1, 1), end_date=date(2027, 3, 31),
            created_by=cls.admin,
        )
        cls.project.organizations.add(cls.org)

        cls.main = Indicator.objects.create(
            name='Number of people referred for HIV testing', code='MAIN-445',
            type='number', category='hiv_prevention',
        )
        cls.variant = Indicator.objects.create(
            name='Number of people referred for HIV testing (old)', code='OLD-331',
            type='number', category='hiv_prevention',
            canonical_indicator=cls.main, is_deprecated=True,
        )

    # ── helpers ────────────────────────────────────────────────────────────────
    def _agg(self, indicator, value, *, start=date(2026, 4, 1), end=date(2026, 6, 30),
             status='approved', org=None):
        if not isinstance(value, dict):
            value = {'total': value}
        return Aggregate.objects.create(
            indicator=indicator, organization=org or self.org, project=self.project,
            period_start=start, period_end=end, value=value, status=status,
            created_by=self.admin,
        )

    # ── rule 3: singletons ───────────────────────────────────────────────────────
    def test_main_only_passes_through(self):
        a = self._agg(self.main, 100)
        result = deduplicate_aggregates([a])
        self.assertEqual(result.winner_ids, {a.id})
        self.assertEqual(result.loser_ids, set())

    def test_variant_only_passes_through(self):
        a = self._agg(self.variant, 50)
        result = deduplicate_aggregates([a])
        self.assertEqual(result.winner_ids, {a.id})
        self.assertEqual(result.loser_ids, set())

    # ── rule 4: identical duplicate counts once ─────────────────────────────────
    def test_identical_duplicate_counted_once_main_kept(self):
        main = self._agg(self.main, 120)
        dup = self._agg(self.variant, 120)
        result = deduplicate_aggregates([main, dup])
        self.assertEqual(result.winner_ids, {main.id})   # main kept
        self.assertEqual(result.loser_ids, {dup.id})
        self.assertEqual(result.conflicts, [])           # identical => no conflict

    def test_identical_duplicate_with_matching_disaggregates(self):
        payload = {'disaggregates': {'All': {'Male': {'Total': 7}, 'Female': {'Total': 3}}}}
        main = self._agg(self.main, dict(payload))
        dup = self._agg(self.variant, dict(payload))
        result = deduplicate_aggregates([main, dup])
        self.assertEqual(result.loser_ids, {dup.id})
        self.assertEqual(result.conflicts, [])

    # ── rule 5: conflicting values => main wins + one idempotent flag ───────────
    def test_conflict_main_wins_single_flag_idempotent(self):
        main = self._agg(self.main, 10)
        dup = self._agg(self.variant, 7)
        result = deduplicate_aggregates([main, dup], emit_flags=True, run_label='t1')
        self.assertEqual(result.winner_ids, {main.id})
        self.assertEqual(result.loser_ids, {dup.id})
        self.assertEqual(len(result.conflicts), 1)

        flags = Flag.objects.filter(flag_type='data_quality')
        merge_flags = [f for f in flags if (f.metadata or {}).get('category') == 'merge_conflict']
        self.assertEqual(len(merge_flags), 1)

        # Re-run must NOT create a second flag (idempotent on a stable anchor).
        deduplicate_aggregates([main, dup], emit_flags=True, run_label='t2')
        merge_flags = [
            f for f in Flag.objects.filter(flag_type='data_quality')
            if (f.metadata or {}).get('category') == 'merge_conflict'
        ]
        self.assertEqual(len(merge_flags), 1)

    def test_conflict_without_main_uses_most_recent(self):
        v2 = Indicator.objects.create(
            name='Number of people referred for HIV testing (old2)', code='OLD-331B',
            type='number', category='hiv_prevention',
            canonical_indicator=self.main, is_deprecated=True,
        )
        a1 = self._agg(self.variant, 5)
        a2 = self._agg(v2, 9)
        # Force a deterministic "most recently updated" without auto_now races.
        Aggregate.objects.filter(id=a1.id).update(updated_at=date(2026, 7, 1))
        Aggregate.objects.filter(id=a2.id).update(updated_at=date(2026, 7, 2))
        a1.refresh_from_db(); a2.refresh_from_db()
        result = deduplicate_aggregates([a1, a2])
        self.assertEqual(result.winner_ids, {a2.id})     # latest wins (no main row present)
        self.assertEqual(result.loser_ids, {a1.id})
        self.assertEqual(len(result.conflicts), 1)

    # ── chains + inactive main ──────────────────────────────────────────────────
    def test_chain_resolution_and_inactive_main(self):
        # A -> B -> C ; C is the (inactive) main.
        c = Indicator.objects.create(name='Chain C', code='CH-C', is_active=False)
        b = Indicator.objects.create(name='Chain B', code='CH-B',
                                     canonical_indicator=c, is_deprecated=True)
        a = Indicator.objects.create(name='Chain A', code='CH-A',
                                     canonical_indicator=b, is_deprecated=True)
        link_map = build_canonical_link_map()
        self.assertEqual(resolve_final_canonical(a.id, link_map, {}), c.id)
        self.assertEqual(resolve_final_canonical(b.id, link_map, {}), c.id)

        agg_a = self._agg(a, 40)
        agg_c = self._agg(c, 40)   # inactive main still counts as the main
        result = deduplicate_aggregates([agg_a, agg_c])
        self.assertEqual(result.winner_ids, {agg_c.id})  # main (C) kept even though inactive
        self.assertEqual(result.loser_ids, {agg_a.id})

    def test_canonical_id_map_follows_chain_and_guards_loops(self):
        c = Indicator.objects.create(name='Map C', code='MP-C')
        b = Indicator.objects.create(name='Map B', code='MP-B', canonical_indicator=c)
        a = Indicator.objects.create(name='Map A', code='MP-A', canonical_indicator=b)
        id_map = canonical_id_map()
        self.assertEqual(id_map[a.id], c.id)
        self.assertEqual(id_map[b.id], c.id)
        self.assertEqual(id_map[c.id], c.id)

        # A -> B -> A cycle must terminate (no hang) and stay stable.
        x = Indicator.objects.create(name='Loop X', code='LP-X')
        y = Indicator.objects.create(name='Loop Y', code='LP-Y', canonical_indicator=x)
        Indicator.objects.filter(id=x.id).update(canonical_indicator=y)
        id_map = canonical_id_map()
        self.assertIn(id_map[x.id], {x.id, y.id})
        self.assertIn(id_map[y.id], {x.id, y.id})

    # ── rule 2: differing periods are never merged ──────────────────────────────
    def test_monthly_and_quarterly_not_merged(self):
        monthly = self._agg(self.variant, 30, start=date(2026, 4, 1), end=date(2026, 4, 30))
        quarterly = self._agg(self.main, 30, start=date(2026, 4, 1), end=date(2026, 6, 30))
        result = deduplicate_aggregates([monthly, quarterly])
        self.assertEqual(result.winner_ids, {monthly.id, quarterly.id})
        self.assertEqual(result.loser_ids, set())

    # ── fact substrate: GROUP BY dedup ───────────────────────────────────────────
    def test_exclude_duplicate_facts_dedups_rollup(self):
        main = self._agg(self.main, 120)
        dup = self._agg(self.variant, 120)
        sync_facts_for_aggregate(main)
        sync_facts_for_aggregate(dup)
        base = AggregateFact.objects.filter(project=self.project, status='approved')
        # Naive fact sum double-counts (both facts carry canonical = main).
        from django.db.models import Sum
        naive = base.aggregate(s=Sum('value'))['s']
        self.assertEqual(float(naive), 240.0)
        # De-duplicated rollup counts once.
        rows = rollup_facts(base, group_by=['indicator'])
        self.assertEqual(len(rows), 1)
        self.assertEqual(float(rows[0]['value']), 120.0)
        self.assertEqual(rows[0]['canonical_indicator_id'], self.main.id)

    # ── coordinator SSoT spec engine ─────────────────────────────────────────────
    def test_compute_actuals_for_specs_counts_duplicate_once(self):
        self._agg(self.main, 100)
        self._agg(self.variant, 100)   # same org/period duplicate
        specs = [(self.project.id, self.org.id, self.main.id, 2026, 'Q1')]
        actuals = compute_actuals_for_specs(specs)
        key = (self.project.id, self.org.id, self.main.id, 2026, 'Q1')
        self.assertEqual(actuals[key], 100.0)   # not 200

    def test_compute_actuals_for_specs_distinct_months_sum(self):
        # Two DIFFERENT months in one quarter are distinct periods -> they sum
        # (they are not duplicates of each other).
        self._agg(self.main, 10, start=date(2026, 4, 1), end=date(2026, 4, 30))
        self._agg(self.main, 20, start=date(2026, 5, 1), end=date(2026, 5, 31))
        specs = [(self.project.id, self.org.id, self.main.id, 2026, 'Q1')]
        actuals = compute_actuals_for_specs(specs)
        key = (self.project.id, self.org.id, self.main.id, 2026, 'Q1')
        self.assertEqual(actuals[key], 30.0)
