"""Live JLCPCB/LCSC part sourcing, EasyEDA footprint parsing, and verified pinout library."""

from circuiter.parts.easyeda import EasyEDAFootprint, fetch_and_parse_footprint, parse_easyeda_footprint
from circuiter.parts.jlcsearch import JLCPartCandidate, JLCSearchClient, normalize_lcsc_code
from circuiter.parts.verified_library import (
    VERIFIED_PARTS,
    VerifiedPartTemplate,
    get_verified_part,
    list_verified_parts,
    resolve_verified_part,
)

__all__ = [
    "EasyEDAFootprint",
    "JLCPartCandidate",
    "JLCSearchClient",
    "VERIFIED_PARTS",
    "VerifiedPartTemplate",
    "fetch_and_parse_footprint",
    "get_verified_part",
    "list_verified_parts",
    "normalize_lcsc_code",
    "parse_easyeda_footprint",
    "resolve_verified_part",
]
