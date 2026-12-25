"""Organization roll-up resolution.

Extracted from ``analysis.views`` into one cohesive object: canonicalise CSO
names, derive an organisation's *effective* type, walk a record up to the
coordinator it rolls up to, and build + cache the org metadata catalog the
dashboard/coordinator rollups consume.

Behavior-preserving move of the former module-level helpers
(``_canonicalize_organization_name`` / ``_is_bonaso_organization_name`` /
``_is_seed_coordinator_organization_name`` / ``_normalize_organization_type`` /
``_get_effective_organization_type`` / ``_is_coordinator_portfolio_organization`` /
``_resolve_coordinator_rollup_organization`` / ``_get_organization_rollup_catalog``).
The shared text normaliser stays in ``analysis.views`` (imported lazily to avoid a
load-time cycle).
"""
from __future__ import annotations

from django.core.cache import cache

from organizations.models import Organization


class OrganizationRollupResolver:
    """CSO name canonicalisation + coordinator roll-up resolution."""

    ALIASES = {
        'bonela': 'BONELA',
        'mbge': 'MBGE',
        'men boys': 'MBGE',
        'men and boys': 'MBGE',
        'men boys for gender equality': 'MBGE',
        'men and boys for gender equality': 'MBGE',
        'men boys for gender equality mbge': 'MBGE',
        'men and boys for gender equality mbge': 'MBGE',
        'gfc': 'Gende Fountain',
        'gender fountain': 'Gende Fountain',
        'gender fountain center': 'Gende Fountain',
        'gende fountain': 'Gende Fountain',
        'ovajua': 'Ovajuha',
        'ovajhuha': 'Ovajuha',
        'ovajuha': 'Ovajuha',
        'inspired horizons': 'Inpired Horizons',
        'inspired hozirons': 'Inpired Horizons',
        'inpired horizons': 'Inpired Horizons',
        'tebelopele': 'TEBELOPELE',
        'tebe lopele': 'TEBELOPELE',
        'bonepwa': 'BONEPWA',
        'bone pwa': 'BONEPWA',
        'makgabaneng': 'MAKGABANENG',
        'mak gabaneng': 'MAKGABANENG',
        'aheeme': 'AHEEME',
        'a he eme': 'AHEEME',
    }

    RECOGNIZED_PARENTS = {'BONELA', 'MBGE', 'TEBELOPELE', 'BONEPWA', 'MAKGABANENG'}

    CATALOG_CACHE_KEY = 'analysis:dashboard:organization_rollup_catalog:v1'
    CATALOG_CACHE_TTL_SECONDS = 10 * 60

    _LEGACY_TYPE_TO_CANONICAL = {
        'headquarters': 'senior_coordinator',
        'regional': 'coordinator',
        'district': 'coordinator',
        'partner': 'subgrantee',
        'ngo': 'senior_coordinator',
        'government': 'funder',
    }

    @staticmethod
    def _normalize(text):
        from .views import _normalize_dashboard_text

        return _normalize_dashboard_text(text)

    @classmethod
    def canonicalize_name(cls, name):
        normalized = cls._normalize(name)
        if normalized in cls.ALIASES:
            return cls.ALIASES[normalized]
        return str(name or '').strip()

    @classmethod
    def is_bonaso_name(cls, name):
        return cls.canonicalize_name(name) == 'BONASO'

    @classmethod
    def is_seed_coordinator_name(cls, name):
        canonical = cls.canonicalize_name(name)
        return canonical in cls.RECOGNIZED_PARENTS and canonical != 'BONASO'

    @classmethod
    def normalize_type(cls, org_type):
        normalized = str(org_type or '').strip().lower()
        if not normalized:
            return ''
        return cls._LEGACY_TYPE_TO_CANONICAL.get(normalized, normalized)

    @classmethod
    def effective_type(cls, name, org_type):
        if cls.is_bonaso_name(name):
            return 'senior_coordinator'
        if cls.is_seed_coordinator_name(name):
            return 'coordinator'
        return cls.normalize_type(org_type)

    @classmethod
    def is_coordinator_portfolio(cls, subject):
        return cls.effective_type(subject.get('name'), subject.get('type')) == 'coordinator'

    @classmethod
    def resolve_coordinator(cls, organization_id, fallback_label, organization_by_id, project_id=None):
        # Rep-1 / §8: under HIERARCHY_SOURCE='project' the coordinator an org rolls
        # up to is resolved from the PROJECT's own ProjectOrganizationHierarchy
        # (parent walk + POH-derived coordinator status), NOT from organisation
        # names or the global Organization.parent tree. Default 'global' keeps the
        # legacy name-based walk below byte-for-byte. Requires a concrete project.
        if organization_id and project_id is not None:
            from projects.derived_roles import hierarchy_source
            if hierarchy_source() == "project":
                from projects.hierarchy_service import get_project_rollup_coordinator
                coord_id = get_project_rollup_coordinator(project_id, organization_id)
                if coord_id:
                    label = str(
                        (organization_by_id.get(int(coord_id)) or {}).get('name')
                        or fallback_label or 'Unassigned org'
                    )
                    return {'key': str(coord_id), 'label': label}
                # No POH coordinator for this org -> fall through to the legacy path.

        if not organization_id:
            return {
                'key': f'name:{fallback_label or "Unassigned org"}',
                'label': fallback_label or 'Unassigned org',
            }

        current = organization_by_id.get(int(organization_id))
        last_known = current
        visited = set()

        while current:
            current_id = current.get('id')
            if not current_id or current_id in visited:
                break
            visited.add(current_id)
            last_known = current

            if cls.is_coordinator_portfolio(current):
                label = str(current.get('name') or fallback_label or 'Unassigned org')
                return {
                    'key': str(current_id),
                    'label': label,
                }

            parent_id = current.get('parent_id')
            if not parent_id:
                break
            current = organization_by_id.get(int(parent_id))

        if last_known:
            label = str(last_known.get('name') or fallback_label or 'Unassigned org')
            return {
                'key': str(last_known.get('id') or f'name:{label}'),
                'label': label,
            }

        return {
            'key': str(organization_id),
            'label': fallback_label or 'Unassigned org',
        }

    @classmethod
    def catalog(cls):
        cached = cache.get(cls.CATALOG_CACHE_KEY)
        if isinstance(cached, dict):
            return cached

        organization_by_id = {
            organization.id: {
                'id': organization.id,
                'name': organization.name,
                'type': organization.type,
                'parent_id': organization.parent_id,
            }
            for organization in Organization.objects.only('id', 'name', 'type', 'parent_id')
        }
        cache.set(
            cls.CATALOG_CACHE_KEY,
            organization_by_id,
            timeout=cls.CATALOG_CACHE_TTL_SECONDS,
        )
        return organization_by_id
