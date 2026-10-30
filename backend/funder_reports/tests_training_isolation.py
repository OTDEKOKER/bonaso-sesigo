"""Regression tests: funder reports must NEVER include Training data (audit M-1).

`funder_reports.generation.generate_figure` reads `AggregateFact` with an explicit
`is_training=False` filter (generation.py). These tests prove that a training fact
which otherwise matches the live scope (same project / indicator / org / period /
approved) is excluded from the generated figure — through totals, grouping and the
approved path — so training data cannot leak into a live funder deliverable.

Reuses the existing funder-report factory (`ReportBase`) and period.
"""
from funder_reports.generation import generate_figure
from funder_reports.models import Dimension
from funder_reports.tests import ReportBase, PS, PE
from aggregates.models import Aggregate, AggregateFact


class FunderReportTrainingIsolationTests(ReportBase):
    def _training_leaf(self, org, value, statusv="approved", secondary="All", band="Total"):
        """A fact flagged is_training=True that otherwise matches the LIVE scope.

        This is the exact contamination the generation `is_training=False` filter
        defends against — if the filter were removed, this value would leak into
        the live figure.
        """
        agg, _ = Aggregate.objects.get_or_create(
            indicator=self.ind_reach, project=self.project, organization=org,
            period_start=PS, period_end=PE,
            defaults={"value": {"total": 0}, "status": statusv, "created_by": self.admin},
        )
        return AggregateFact.objects.create(
            aggregate=agg, indicator=self.ind_reach, canonical_indicator=self.ind_reach,
            project=self.project, organization=org, period_start=PS, period_end=PE,
            status=statusv, is_training=True, primary="All", secondary=secondary,
            band=band, value=value,
        )

    def test_live_total_excludes_training_fact(self):
        self._fact(self.org_a, 100)            # live, approved
        self._training_leaf(self.org_a, 7777)  # training contamination (approved)
        out = generate_figure(self._figure(), project=self.project, period_start=PS, period_end=PE)
        # If training leaked, this would be 7877.
        self.assertEqual(out["totals"]["total"], 100)

    def test_approved_training_still_excluded(self):
        self._fact(self.org_a, 50)
        self._training_leaf(self.org_a, 5000, statusv="approved")
        out = generate_figure(self._figure(), project=self.project, period_start=PS, period_end=PE)
        self.assertEqual(out["totals"]["total"], 50)

    def test_training_excluded_from_grouping(self):
        # Grouping by organisation must not surface a training-only contribution.
        self._fact(self.org_a, 100)
        self._fact(self.org_b, 40)
        self._training_leaf(self.org_a, 7777)
        out = generate_figure(self._figure(), project=self.project, period_start=PS, period_end=PE)
        self.assertEqual(set(out["categories"]), {"Alpha CSO", "Beta CSO"})
        self.assertEqual(out["totals"]["total"], 140)  # live-only, unchanged by training noise

    def test_live_only_result_matches_baseline(self):
        # Control: with no training noise the figure is identical — proves the
        # training rows (not some other change) are what the filter removes.
        self._fact(self.org_a, 100)
        self._fact(self.org_b, 40)
        baseline = generate_figure(self._figure(figure_number="B1"),
                                   project=self.project, period_start=PS, period_end=PE)
        self._training_leaf(self.org_a, 999)
        self._training_leaf(self.org_b, 999)
        withnoise = generate_figure(self._figure(figure_number="B2"),
                                    project=self.project, period_start=PS, period_end=PE)
        self.assertEqual(withnoise["totals"]["total"], baseline["totals"]["total"])

    def test_training_excluded_from_sex_disaggregation(self):
        # A SEX-disaggregated figure must not pick up a training leaf, even one
        # carrying a real sex value — exclusion happens before disaggregation.
        self._fact(self.org_a, 60, secondary="Male")
        self._fact(self.org_a, 40, secondary="Female")
        self._training_leaf(self.org_a, 7777, secondary="Male")
        fig = self._figure(figure_number="SX", grouping_dimension=Dimension.SEX)
        out = generate_figure(fig, project=self.project, period_start=PS, period_end=PE)
        self.assertEqual(out["totals"]["total"], 100,
                         "training Male leaf (7777) must be excluded from the sex breakdown")
