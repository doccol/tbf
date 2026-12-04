"""Composable generic profiles, pairwise sweeps, and elaboration grouping."""

from .generics import GenericInfo, parse_entity_generics, validate
from .pairwise import pairwise, pairwise_report, product
from .plan import RunSpec, group_by_elab
from .profiles import Profiles, load_profiles

__all__ = [
    "GenericInfo",
    "Profiles",
    "RunSpec",
    "group_by_elab",
    "load_profiles",
    "pairwise",
    "pairwise_report",
    "parse_entity_generics",
    "product",
    "validate",
]
