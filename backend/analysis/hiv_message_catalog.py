"""HIV-prevention message indicator catalog.

Extracted from ``analysis.views`` into one cohesive object: classify which
indicators are HIV-prevention "message" indicators, map each to a message-type
label, and build + cache the ``{indicator_id: message_type}`` catalog the
dashboard's message analytics consume.

Behavior-preserving move of the former module-level helpers
(``_is_hiv_prevention_message_indicator`` / ``_get_hiv_prevention_message_type``
/ ``_build_hiv_message_indicator_catalog`` / ``_get_hiv_message_indicator_catalog``).
The shared text normaliser still lives in ``analysis.views`` and is imported
lazily here to avoid a load-time import cycle.
"""
from __future__ import annotations

from django.core.cache import cache
from django.db import models

from indicators.models import Indicator


class HivMessageCatalog:
    """Classifier + cached catalog of HIV-prevention message indicators."""

    EXPLICIT_IDS = {321, 322, 323, 324, 325, 326, 327, 328, 329, 330, 522, 523}
    CACHE_KEY = "analysis:dashboard:hiv_message_indicator_catalog:v1"
    CACHE_TTL_SECONDS = 30 * 60

    @staticmethod
    def _normalize(text):
        # Lazy import: the normaliser is a views-local util; importing it at call
        # time avoids a load-time cycle (views imports this module at top level).
        from .views import _normalize_dashboard_text

        return _normalize_dashboard_text(text)

    @classmethod
    def is_message_indicator(cls, indicator_id, indicator_name, indicator_code):
        if indicator_id in cls.EXPLICIT_IDS:
            return True

        match_text = cls._normalize(f'{indicator_code or ""} {indicator_name or ""}')
        has_messaging_token = (
            "message" in match_text
            or "reached" in match_text
            or "sensitized" in match_text
            or "sensitised" in match_text
            or "engaged" in match_text
        )
        has_hiv_program_token = any(
            token in match_text
            for token in ["hiv", "prep", "pep", "gbv", "condom", "arv", "emtct", "stigma"]
        )
        return has_messaging_token and has_hiv_program_token

    @classmethod
    def message_type(cls, indicator_name, indicator_code):
        match_text = cls._normalize(f'{indicator_code or ""} {indicator_name or ""}')

        if "prep" in match_text:
            return "PrEP"
        if "pep" in match_text:
            return "PEP"
        if "gbv" in match_text:
            return "GBV"
        if "emtct" in match_text:
            return "EMTCT"
        if "condom" in match_text:
            return "Condom Use"
        if "treatment" in match_text:
            return "HIV Treatment"
        if "arv" in match_text:
            return "ARV Based Prevention"
        if "stigma" in match_text:
            return "Stigma Reduction"
        if "testing" in match_text:
            return "HIV Testing"
        if "hiv" in match_text:
            return "HIV Messages"

        label = str(indicator_name or "").strip()
        return label or "Other HIV Messaging"

    @classmethod
    def build(cls):
        name_filter = models.Q(name__icontains="message") & (
            models.Q(name__icontains="hiv")
            | models.Q(name__icontains="prep")
            | models.Q(name__icontains="pep")
            | models.Q(name__icontains="gbv")
            | models.Q(name__icontains="arv")
            | models.Q(name__icontains="emtct")
            | models.Q(name__icontains="stigma")
        )
        indicator_rows = Indicator.objects.filter(
            models.Q(id__in=cls.EXPLICIT_IDS) | name_filter
        ).values_list("id", "name", "code")

        catalog = {}
        for indicator_id, indicator_name, indicator_code in indicator_rows.iterator(chunk_size=500):
            parsed_indicator_id = int(indicator_id or 0)
            if parsed_indicator_id <= 0:
                continue
            if not cls.is_message_indicator(parsed_indicator_id, indicator_name, indicator_code):
                continue
            catalog[parsed_indicator_id] = cls.message_type(indicator_name, indicator_code)
        return catalog

    @classmethod
    def get(cls):
        cached = cache.get(cls.CACHE_KEY)
        if isinstance(cached, dict):
            return cached
        catalog = cls.build()
        cache.set(cls.CACHE_KEY, catalog, timeout=cls.CACHE_TTL_SECONDS)
        return catalog
