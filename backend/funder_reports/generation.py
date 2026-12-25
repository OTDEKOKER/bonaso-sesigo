"""Figure generation service — turns a configured ``ReportFigure`` into
chart-ready JSON from EXISTING approved aggregate data.

Source of truth: ``aggregates.AggregateFact`` (the flattened, indexed projection
of approved ``Aggregate.value`` — one row per numeric disaggregate leaf, carrying
``canonical_indicator`` (alias-safe), ``organization``, ``period``, ``primary``
(KVP/category), ``secondary`` (sex), ``band`` (age) and ``value``). Targets come
from ``projects.ProjectIndicatorOrganizationTarget``. Nothing is invented here —
the service only groups/filters/compares what has already been reported and
approved.

The output is a normalized, frontend-agnostic dict so any chart library can
render it, plus warnings + a completeness snapshot so M&E officers see gaps.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from django.db.models import Sum

from aggregates.models import AggregateFact
from aggregates import reporting_workbook as rw
from indicators.models import Indicator
from organizations.models import Organization
from projects.models import (
    ProjectIndicator, ProjectIndicatorOrganizationTarget,
    ProjectIndicatorAssignment, ProjectOrganization,
)

from .models import Dimension, CalculationMode, TargetMode, MappingRole, ChartType

# Roles that contribute a positive "achieved" value.
ACHIEVED_ROLES = {
    MappingRole.ACHIEVED, MappingRole.CATEGORY, MappingRole.NUMERATOR,
    MappingRole.DENOMINATOR, MappingRole.COMPARISON,
}

# How each grouping dimension maps onto an AggregateFact column. ``period`` and
# ``coordinator`` are resolved specially.
_DIM_FIELD = {
    Dimension.ORGANIZATION: 'organization_id',
    Dimension.INDICATOR: 'canonical_indicator_id',
    Dimension.SEX: 'secondary',
    Dimension.AGE: 'band',
    Dimension.KEY_POPULATION: 'primary',
    Dimension.PERIOD: 'period_start',
}


def _f(value) -> float:
    if value is None:
        return 0.0
    if isinstance(value, Decimal):
        return float(value)
    return float(value)


# Request filter keys → AggregateFact columns. ``district`` is intentionally
# absent (not carried on aggregate facts) and is reported as unsupported.
_FILTER_FIELD = {
    'organization': 'organization_id',
    'coordinator': 'organization_id',   # pre-expanded to descendant org ids
    'indicator': 'canonical_indicator_id',
    'message_type': 'canonical_indicator_id',
    'service_category': 'canonical_indicator_id',
    'indicator_group': 'canonical_indicator_id',
    'sex': 'secondary',
    'age': 'band',
    'age_range': 'band',
    'key_population': 'primary',
    'kvp': 'primary',
}


class FigureGenerator:
    def __init__(self, figure, *, project, period_start, period_end, org_ids=None,
                 include_unapproved=False, filters=None, include_non_reporting=False):
        self.figure = figure
        self.project = project
        self.period_start = period_start
        self.period_end = period_end
        self.org_ids = set(org_ids) if org_ids is not None else None
        self.include_unapproved = include_unapproved
        # When grouping by organization, also draw the assigned-but-not-reporting
        # orgs as zero bars (a coverage/gap view), instead of only those with data.
        self.include_non_reporting = include_non_reporting
        # ``filters`` is the caller's already-scope-safe request filter dict
        # (the view intersects any org/coordinator filter with the user's
        # allowed scope before we see it — see permissions.scoped_filters).
        self.filters = filters or {}
        self.warnings: list[str] = []

    # ── public ────────────────────────────────────────────────────────────────
    def build(self) -> dict:
        fig = self.figure
        if fig.chart_type == ChartType.COMPLIANCE:
            return self._compliance_result()
        mappings = list(fig.mappings.select_related('indicator').all())
        achieved = [m for m in mappings if m.role in ACHIEVED_ROLES]
        if not achieved:
            self.warnings.append('Figure has no mapped indicators.')

        indicator_ids = [m.indicator_id for m in achieved]
        label_by_indicator = {
            m.indicator_id: (m.label_override or m.indicator.name) for m in achieved
        }

        base = self._base_facts(indicator_ids)
        primary_dim = fig.grouping_dimension
        secondary_dim = fig.secondary_grouping_dimension

        categories, series, category_keys = self._pivot(
            base, primary_dim, secondary_dim, label_by_indicator,
        )

        result = {
            'figure_id': fig.id,
            'figure_number': fig.figure_number,
            'title': fig.title,
            'description': fig.description,
            'chart_type': fig.chart_type,
            'grouping_dimension': primary_dim,
            'secondary_grouping_dimension': secondary_dim,
            'categories': categories,
            'series': series,
            'warnings': self.warnings,
        }

        total_achieved = sum(sum(s['data']) for s in series)
        if not indicator_ids:
            pass
        elif total_achieved == 0:
            self.warnings.append('Mapped indicators have no approved data for the selected period.')

        # Targets + achievement %.
        target_values = None
        totals = {'total': round(total_achieved, 2)}
        if fig.target_mode != TargetMode.NONE and primary_dim in (
            Dimension.ORGANIZATION, Dimension.COORDINATOR,
        ):
            target_values = self._targets_by_org(indicator_ids, category_keys)
            result['target'] = target_values
            total_target = sum(target_values)
            totals['target'] = round(total_target, 2)
            if total_target <= 0:
                self.warnings.append('Target required for this figure but none is configured.')
            if fig.calculation_mode == CalculationMode.ACHIEVEMENT_PERCENT:
                result['achievement_percent'] = [
                    round(100 * self._series_total_at(series, i) / t, 1) if t else None
                    for i, t in enumerate(target_values)
                ]
                totals['achievement_percent'] = (
                    round(100 * total_achieved / total_target, 1) if total_target else None
                )
        elif fig.target_mode != TargetMode.NONE:
            self.warnings.append(
                'Achieved-vs-target is only computed when grouping by organization; '
                'target skipped for this grouping.'
            )

        # Ratio (numerator / denominator × 100), e.g. referral rates.
        if fig.calculation_mode == CalculationMode.RATIO_PERCENT:
            result['ratio_percent'] = self._ratio(mappings, base)

        result['totals'] = totals
        result['completeness'] = self._completeness(indicator_ids)
        # Coverage view: when grouping by organization, append the assigned-but-not-
        # reporting orgs as explicit zero bars so gaps are visible (not just hidden
        # by absence). Only for org grouping — for other dims "missing org" has no
        # category to attach to.
        if self.include_non_reporting and primary_dim == Dimension.ORGANIZATION:
            shown = set(category_keys)
            pad_ids = [oid for oid in result['completeness'].get('missing_organization_ids', []) if oid not in shown]
            if pad_ids:
                names = dict(Organization.objects.filter(id__in=pad_ids).values_list('id', 'name'))
                for oid in pad_ids:
                    result['categories'].append(names.get(oid, f'Org {oid}'))
                    for s in result['series']:
                        s['data'].append(0)
                if target_values is not None:
                    result['target'].extend([0] * len(pad_ids))
                    if result.get('achievement_percent') is not None:
                        result['achievement_percent'].extend([None] * len(pad_ids))
        result['narrative'] = self._narrative(totals, categories, series)
        # Context echoed for display, snapshotting and export parity.
        result['applied_filters'] = {k: v for k, v in self.filters.items() if v not in (None, '', [])}
        result['scope'] = {
            'unrestricted': self.org_ids is None,
            'organization_ids': sorted(self.org_ids) if self.org_ids is not None else None,
            'approved_only': not self.include_unapproved,
        }
        result['period_start'] = str(self.period_start)
        result['period_end'] = str(self.period_end)
        if not result['categories']:
            self.warnings.append('No data matches the selected filters for this figure.')
        return result

    # ── data access ────────────────────────────────────────────────────────────
    def _base_facts(self, indicator_ids):
        qs = AggregateFact.objects.filter(
            project=self.project,
            canonical_indicator_id__in=indicator_ids or [0],
            is_training=False,
            period_start__gte=self.period_start,
            period_end__lte=self.period_end,
        )
        if not self.include_unapproved:
            qs = qs.filter(status='approved')
        if self.org_ids is not None:
            qs = qs.filter(organization_id__in=self.org_ids or [0])
        qs = self._apply_request_filters(qs)
        qs = self._apply_filters(qs)
        # Collapse duplicate submissions (old + main indicator variant reported
        # for the same org/project/period) so a figure counts each canonical
        # metric once instead of summing the deprecated twin on top.
        from aggregates.canonical_rollup import exclude_duplicate_facts
        qs = exclude_duplicate_facts(qs)
        return qs

    def _apply_request_filters(self, qs):
        """Apply the caller's dashboard filters (sex/age/KVP/indicator/org/…).
        These NARROW within the already-enforced org scope; they can never widen
        it (the view has intersected org/coordinator filters with the user's
        allowed scope). ``status`` is honoured only when ``include_unapproved``
        was already granted by the view's permission check."""
        for key, value in self.filters.items():
            if key in ('status', 'approval_status'):
                continue
            field = _FILTER_FIELD.get(key)
            values = value if isinstance(value, (list, tuple, set)) else [value]
            values = [v for v in values if v not in (None, '')]
            if not values:
                continue
            if field is None:
                if key in ('district', 'districts'):
                    self.warnings.append(
                        'District filtering is not available from aggregate facts; '
                        'the district filter was ignored for this figure.'
                    )
                continue
            qs = qs.filter(**{f'{field}__in': values})
        return qs

    def _apply_filters(self, qs):
        for flt in self.figure.filters.all():
            field = _DIM_FIELD.get(flt.dimension_name)
            if field is None:
                continue
            if flt.filter_mode == flt.FILTER_INCLUDE and flt.allowed_values:
                qs = qs.filter(**{f'{field}__in': flt.allowed_values})
            if flt.exclude_values:
                qs = qs.exclude(**{f'{field}__in': flt.exclude_values})
        return qs

    # ── pivot ───────────────────────────────────────────────────────────────────
    def _pivot(self, base, primary_dim, secondary_dim, label_by_indicator):
        """Return (category_labels, series, category_keys). Categories are the
        primary-dimension buckets (x-axis); series are secondary-dimension splits.
        When there is no secondary dimension a single 'Value' series is returned.

        ``coordinator`` is a virtual dimension: facts are grouped by organization
        and each org is rolled up to its coordinator using the PROJECT-SPECIFIC
        hierarchy (org membership changes per project), so a fact only counts if
        its org sits under one of this project's coordinators."""
        p_field, p_remap = self._dim_group(primary_dim)
        if secondary_dim != Dimension.NONE:
            s_field, s_remap = self._dim_group(secondary_dim)
        else:
            s_field, s_remap = None, None

        if p_field is None:  # NONE / unsupported (district has no aggregate-fact column)
            if primary_dim == Dimension.DISTRICT:
                self.warnings.append(
                    'Grouping by district is not available from aggregate facts; '
                    'showing an overall total instead.'
                )
            total = _f(base.aggregate(s=Sum('value'))['s'])
            return ['Total'], [{'name': 'Value', 'data': [round(total, 2)]}], ['Total']

        group_fields = [p_field] + ([s_field] if s_field and s_field != p_field else [])
        rows = base.values(*group_fields).annotate(v=Sum('value'))

        cat_totals: dict = defaultdict(float)
        cell: dict = defaultdict(float)
        series_keys: list = []
        dropped = False
        for r in rows:
            pk = p_remap(r[p_field])
            if pk is None:  # e.g. org not mapped to any of this project's coordinators
                dropped = True
                continue
            cat_totals[pk] += _f(r['v'])
            if s_field:
                sk = s_remap(r[s_field] if s_field != p_field else r[p_field])
                if sk is None:
                    dropped = True
                    continue
                cell[(pk, sk)] += _f(r['v'])
                if sk not in series_keys:
                    series_keys.append(sk)
            else:
                cell[(pk, '_')] += _f(r['v'])

        if dropped and Dimension.COORDINATOR in (primary_dim, secondary_dim):
            self.warnings.append(
                'Some reported data is from organisations not mapped to a '
                'coordinator in this project and was excluded from the rollup.'
            )

        # Order categories: for indicator grouping keep the configured MAPPING
        # order (cascade/funnel stages must read testing→positive→ART in sequence,
        # never reordered by value); age is ordered youngest→oldest (so any age
        # band set — standard health bands or the Facebook/social 18-24…65+ set —
        # reads chronologically, not by size); every other grouping is by value desc.
        if primary_dim == Dimension.INDICATOR:
            order = {k: i for i, k in enumerate(label_by_indicator)}
            category_keys = sorted(cat_totals, key=lambda k: (order.get(k, len(order)), -cat_totals[k]))
        elif primary_dim == Dimension.AGE:
            from indicators.disaggregation import _age_band_sort_key
            category_keys = sorted(cat_totals, key=lambda k: _age_band_sort_key(str(k)))
        else:
            category_keys = sorted(cat_totals, key=lambda k: -cat_totals[k])
        # Drop the residual "Total"/"All" placeholder (facts carrying no value on
        # this axis) when it is empty, so a disaggregate chart doesn't show a
        # stray zero "Total" bar. Kept when non-zero (it's real un-disaggregated
        # data) and never affects indicator/coordinator/org keys.
        _residual = {AggregateFact.TOTAL_BAND, AggregateFact.ALL}
        category_keys = [k for k in category_keys if not (str(k) in _residual and not cat_totals.get(k))]
        p_labels = self._labels_for(primary_dim, category_keys, label_by_indicator)

        if s_field:
            # Series order is deterministic, not database-encounter order: by the
            # configured mapping order for an indicator split (so screened→eligible→
            # referred etc. read in sequence), by the indicator's configured value
            # order for a category split (e.g. provider types), and youngest→oldest
            # for an age split. Values not in the config keep their order, last.
            series_keys = self._order_series_keys(secondary_dim, series_keys, label_by_indicator)
            series = []
            s_labels = self._labels_for(secondary_dim, series_keys, label_by_indicator)
            for sk, sname in zip(series_keys, s_labels):
                series.append({
                    'name': sname,
                    'data': [round(cell[(pk, sk)], 2) for pk in category_keys],
                })
        else:
            series = [{'name': 'Value', 'data': [round(cell[(pk, '_')], 2) for pk in category_keys]}]

        return p_labels, series, category_keys

    def _order_series_keys(self, dim, keys, label_by_indicator):
        """Order the secondary-split series keys deterministically (see call site)."""
        if dim == Dimension.INDICATOR:
            order = {k: i for i, k in enumerate(label_by_indicator)}
            return sorted(keys, key=lambda k: order.get(k, len(order)))
        if dim == Dimension.AGE:
            from indicators.disaggregation import _age_band_sort_key
            return sorted(keys, key=lambda k: _age_band_sort_key(str(k)))
        if dim == Dimension.KEY_POPULATION:
            cfg_order = self._primary_disagg_value_order(list(label_by_indicator.keys()))
            if cfg_order:
                idx = {v: i for i, v in enumerate(cfg_order)}
                return sorted(keys, key=lambda k: (idx.get(k, len(idx)), str(k)))
        return keys

    def _primary_disagg_value_order(self, indicator_ids):
        """The configured value order of the primary (non sex/age) disaggregation
        across the mapped indicators — e.g. the provider-type order on a training
        indicator — so a category split renders in the maintainer-defined order."""
        order: list = []
        seen: set = set()
        for ind in Indicator.objects.filter(id__in=indicator_ids or [0]):
            cfg = ind.aggregate_disaggregation_config or {}
            for d in (cfg.get('dimensions') or []):
                key = str(d.get('key') or '').lower()
                label = str(d.get('label') or '').lower()
                if key == 'sex' or label == 'sex' or 'age' in key or 'age' in label:
                    continue
                for v in (d.get('values') or []):
                    if v not in seen:
                        seen.add(v)
                        order.append(v)
                break  # first non-sex/age dimension is the primary category
        return order

    def _dim_group(self, dim):
        """Return (aggregate_field, key_remap) for a grouping dimension. Coordinator
        is virtual — group by organization then roll each org up to its coordinator
        (per THIS project's hierarchy); an org outside every coordinator subtree
        remaps to None and is dropped from the rollup."""
        if dim == Dimension.COORDINATOR:
            cmap = self._coordinator_map()
            if not cmap:
                # No coordinators configured for this project → fall back to a
                # plain per-organization grouping so the figure still renders.
                return 'organization_id', (lambda k: k)
            return 'organization_id', (lambda k: cmap.get(k))
        return _DIM_FIELD.get(dim), (lambda k: k)

    def _coordinator_map(self) -> dict:
        """{org_id -> coordinator_org_id} for THIS project. Coordinators are the
        project's ``is_coordinator`` orgs; each coordinator's subtree is resolved
        through the project-specific hierarchy (which differs per project), so the
        same org can belong to different coordinators in different projects."""
        cached = getattr(self, '_coord_map_cache', None)
        if cached is not None:
            return cached
        from projects.hierarchy import resolve_organization_scope_with_project_hierarchy
        from projects.derived_roles import coordinator_org_ids
        # Rep 3b: canonical coordinator read-through. No is_active filter here
        # historically, so active_only=False preserves the legacy set exactly
        # under HIERARCHY_SOURCE='global'.
        coord_ids = list(coordinator_org_ids(self.project, active_only=False))
        # Permission scope: a non-admin (e.g. a coordinator M&E officer) may only
        # see their own tree. Restrict the coordinators — and every org rolled up
        # under them — to the caller's allowed org scope, so figures grouped by
        # coordinator and the compliance matrix never surface another coordinator.
        if self.org_ids is not None:
            coord_ids = [cid for cid in coord_ids if cid in self.org_ids]
        mapping: dict = {}
        for cid in coord_ids:
            scope = resolve_organization_scope_with_project_hierarchy(
                cid, project=self.project,
            ) or {cid}
            for oid in scope:
                if self.org_ids is not None and oid not in self.org_ids:
                    continue
                mapping.setdefault(oid, cid)
            mapping[cid] = cid  # a coordinator always rolls up to itself
        self._coord_map_cache = mapping
        return mapping

    def _labels_for(self, dim, keys, label_by_indicator):
        if dim in (Dimension.ORGANIZATION, Dimension.COORDINATOR):
            names = dict(Organization.objects.filter(id__in=keys).values_list('id', 'name'))
            return [names.get(k, f'Org {k}') for k in keys]
        if dim == Dimension.INDICATOR:
            names = dict(Indicator.objects.filter(id__in=keys).values_list('id', 'name'))
            return [label_by_indicator.get(k) or names.get(k, f'Indicator {k}') for k in keys]
        if dim == Dimension.PERIOD:
            return [str(k) for k in keys]
        # sex / age / kvp are already the stored label strings.
        return [str(k) for k in keys]

    @staticmethod
    def _series_total_at(series, index):
        return sum(s['data'][index] for s in series if index < len(s['data']))

    # ── targets ────────────────────────────────────────────────────────────────
    def _targets_by_org(self, indicator_ids, org_keys):
        """Sum of quarterly (or annual) targets across mapped indicators, per org,
        aligned to ``org_keys``."""
        quarter_info = rw.quarter_of_period(self.period_start, self.period_end)
        pis = ProjectIndicator.objects.filter(
            project=self.project, indicator_id__in=indicator_ids,
        ).values_list('id', flat=True)
        rows = ProjectIndicatorOrganizationTarget.objects.filter(
            project_indicator_id__in=list(pis), organization_id__in=list(org_keys) or [0],
        ).values('organization_id', 'q1_target', 'q2_target', 'q3_target', 'q4_target', 'target_value')
        by_org: dict = defaultdict(float)
        for r in rows:
            if quarter_info is not None:
                q, _fy = quarter_info
                by_org[r['organization_id']] += _f(r[f'q{q}_target'])
            else:
                # Annual (or non-canonical window): prefer target_value, else sum q1..q4.
                annual = _f(r['target_value'])
                if annual == 0:
                    annual = sum(_f(r[f'q{i}_target']) for i in (1, 2, 3, 4))
                by_org[r['organization_id']] += annual
        return [round(by_org.get(k, 0.0), 2) for k in org_keys]

    # ── compliance (reporting submission status) ─────────────────────────────────
    def _compliance_result(self) -> dict:
        """Per-coordinator × quarter reporting-submission status (drills to one row
        per sub-organisation when a single coordinator is in scope). Sourced from raw
        ``Aggregate`` SUBMISSIONS (not AggregateFact, not indicators) checked
        against the admin ``ReportingPeriod`` window + the quarter-completion floor.
        Status per cell: submitted / late / not_submitted / not_opened / na."""
        from datetime import date
        from aggregates.models import Aggregate
        from aggregates import reporting_control as rc

        cmap = self._coordinator_map()  # {org_id -> coordinator_org_id}
        coord_orgs: dict = defaultdict(set)
        for org_id, coord_id in cmap.items():
            coord_orgs[coord_id].add(org_id)

        info = rw.quarter_of_period(self.period_start, self.period_end)
        fiscal_year = info[1] if info else (
            self.period_start.year if self.period_start.month >= 4 else self.period_start.year - 1)
        today = date.today()
        quarters = [1, 2, 3, 4]

        # Grouping follows scope. Drill the matrix down to one row per
        # sub-organisation when the scope has been EXPLICITLY restricted to at most a
        # single coordinator — i.e. a coordinator filter, an organisation filter, or
        # a non-admin limited to their own tree (org_ids is not None). When a
        # coordinator is in scope its whole subtree is enumerated; when the filter
        # targets sub-org(s) with no coordinator among them, fall back to the
        # requested orgs that actually belong to the project. An unrestricted call
        # (admin/funder, org_ids is None) always keeps the per-coordinator funder
        # view — even a single-coordinator project — so the export stays
        # coordinator-level.
        if self.org_ids is not None and len(coord_orgs) <= 1:
            scope_org_ids = set(cmap) or (
                set(self.org_ids) & set(self.project.organizations.values_list('id', flat=True)))
            row_units = [(oid, {oid}) for oid in scope_org_ids]
            grouping = Dimension.ORGANIZATION
        else:
            row_units = [(cid, orgs) for cid, orgs in coord_orgs.items()]
            grouping = Dimension.COORDINATOR

        unit_names = dict(
            Organization.objects.filter(
                id__in=[u for u, _ in row_units]).values_list('id', 'name'))

        rows = []
        for unit_id, org_set in sorted(row_units, key=lambda ru: (unit_names.get(ru[0]) or '')):
            cells = []
            for q in quarters:
                ps, pe = rw.quarter_period_range(q, fiscal_year)
                # Any submission whose period falls within the quarter counts —
                # covers both quarterly workbooks and monthly submissions.
                first = (
                    Aggregate.objects.filter(
                        project=self.project, organization_id__in=org_set,
                        period_start__gte=ps, period_end__lte=pe,
                    ).order_by('created_at').values_list('created_at', flat=True).first()
                )
                period = rc.get_reporting_period(self.project, ps, pe)
                elapsed = rw.period_has_fully_elapsed(pe, today)
                cells.append({'quarter': f'Q{q}',
                              'status': self._compliance_status(first, period, elapsed)})
            # Row label reuses the 'coordinator' key so the matrix renderer (header
            # "Coordinator / CSO") shows CSO names verbatim when drilled.
            rows.append({'coordinator': unit_names.get(unit_id, f'Org {unit_id}'),
                         'cells': cells})

        if not rows:
            self.warnings.append(
                'No coordinators are configured for this project, so reporting '
                'compliance cannot be shown.')
        reporting = sum(1 for r in rows if any(c['status'] in ('submitted', 'late') for c in r['cells']))
        return {
            'figure_id': self.figure.id, 'figure_number': self.figure.figure_number,
            'title': self.figure.title, 'description': self.figure.description,
            'chart_type': ChartType.COMPLIANCE,
            'grouping_dimension': grouping,
            'secondary_grouping_dimension': Dimension.PERIOD,
            'categories': [], 'series': [],  # keep chart/export consumers safe
            'compliance': {'quarters': [f'Q{q}' for q in quarters],
                           'fiscal_year': fiscal_year, 'rows': rows},
            'warnings': self.warnings,
            'totals': {'total': 0},
            'completeness': {'expected': len(rows), 'reporting': reporting,
                             'missing': len(rows) - reporting, 'missing_organization_ids': []},
            'narrative': self.figure.narrative_template or '',
            'applied_filters': {}, 'scope': {
                'unrestricted': self.org_ids is None,
                'organization_ids': sorted(self.org_ids) if self.org_ids is not None else None,
                'approved_only': not self.include_unapproved},
            'period_start': str(self.period_start), 'period_end': str(self.period_end),
        }

    @staticmethod
    def _compliance_status(first_submission, period, elapsed) -> str:
        if first_submission is not None:
            closes = getattr(period, 'submission_closes', None) if period else None
            return 'late' if (closes and first_submission > closes) else 'submitted'
        # Nothing submitted: distinguish "window never opened" from "missed it".
        opened = elapsed  # quarter-completion floor: a fully-elapsed quarter is open
        if period is not None:
            opened = period.status in ('open', 'closed')  # admin window overrides
        return 'not_submitted' if opened else 'not_opened'

    # ── ratio calc ───────────────────────────────────────────────────────────────
    def _ratio(self, mappings, base):
        num_ids = [m.indicator_id for m in mappings if m.role == MappingRole.NUMERATOR]
        den_ids = [m.indicator_id for m in mappings if m.role == MappingRole.DENOMINATOR]
        if not num_ids or not den_ids:
            self.warnings.append('Ratio calculation needs both numerator and denominator indicators.')
            return None
        num = _f(base.filter(canonical_indicator_id__in=num_ids).aggregate(s=Sum('value'))['s'])
        den = _f(base.filter(canonical_indicator_id__in=den_ids).aggregate(s=Sum('value'))['s'])
        return round(100 * num / den, 1) if den else None

    # ── completeness ─────────────────────────────────────────────────────────────
    def _completeness(self, indicator_ids):
        """Which eligible orgs reported for this figure's indicators this period."""
        if not indicator_ids:
            return {'expected': 0, 'reporting': 0, 'missing': 0, 'missing_organization_ids': []}
        expected = set(
            ProjectIndicatorAssignment.objects.filter(
                project_indicator__project=self.project,
                project_indicator__indicator_id__in=indicator_ids,
                is_active=True,
            ).values_list('organization_id', flat=True)
        )
        if self.org_ids is not None:
            expected &= self.org_ids
        reporting = set(
            self._base_facts(indicator_ids).values_list('organization_id', flat=True).distinct()
        )
        missing = expected - reporting
        if missing:
            self.warnings.append(f'{len(missing)} expected organisation(s) have not reported for this figure.')
        return {
            'expected': len(expected), 'reporting': len(reporting & expected),
            'missing': len(missing), 'missing_organization_ids': sorted(missing),
        }

    # ── narrative ─────────────────────────────────────────────────────────────────
    def _narrative(self, totals, categories, series):
        tmpl = self.figure.narrative_template
        if not tmpl:
            return ''
        top_org = ''
        if categories and series:
            idx = max(range(len(categories)), key=lambda i: self._series_total_at(series, i))
            top_org = categories[idx]
        try:
            return tmpl.format(
                total=totals.get('total', 0),
                target=totals.get('target', ''),
                achievement_percent=totals.get('achievement_percent', ''),
                top_org=top_org,
                org_count=len(categories),
            )
        except (KeyError, IndexError, ValueError):
            return tmpl


def generate_figure(figure, *, project, period_start, period_end, org_ids=None,
                    include_unapproved=False, filters=None, include_non_reporting=False) -> dict:
    return FigureGenerator(
        figure, project=project, period_start=period_start, period_end=period_end,
        org_ids=org_ids, include_unapproved=include_unapproved, filters=filters,
        include_non_reporting=include_non_reporting,
    ).build()
