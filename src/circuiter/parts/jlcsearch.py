"""Free live JLCPCB/LCSC component search client backed by jlcsearch.tscircuit.com.

Why jlcsearch.tscircuit.com:
- Free, public JSON API with no API key required.
- Tracks live JLCPCB SMT stock, unit pricing, package names, and Basic/Preferred
  part tiers (preferring JLCPCB Basic parts avoids the $3/part extended feeder fee).
- Exposes cached EasyEDA component JSON at `/api/easyeda_components/{lcsc}` so we
  can extract exact real manufacturer pad layouts for KiCad 8 PCBs.
"""

from __future__ import annotations

import re
from typing import Any, Optional

import httpx
from pydantic import BaseModel, Field

from circuiter.ir.schema import PartSourcing

DEFAULT_BASE_URL = "https://jlcsearch.tscircuit.com"
DEFAULT_USER_AGENT = "circuiter/0.1 (+https://github.com/ArnavChhajed/circuiter)"


def normalize_lcsc_code(code: str | int) -> str:
    """Normalize numeric or C-prefixed LCSC part numbers to canonical 'C<digits>'."""
    raw = str(code).strip().upper()
    if raw.startswith("C"):
        raw = raw[1:]
    if not re.fullmatch(r"\d+", raw):
        raise ValueError(f"Invalid LCSC part number: {code!r}")
    return f"C{raw}"


class JLCPartCandidate(BaseModel):
    """A candidate component returned from JLCPCB/LCSC live search."""

    lcsc_part: str
    mpn: str = ""
    package: str = ""
    description: str = ""
    stock: int = 0
    unit_price_usd: Optional[float] = None
    is_basic: bool = False
    is_preferred: bool = False
    in_stock: bool = True
    datasheet_url: Optional[str] = None
    raw: dict[str, Any] = Field(default_factory=dict, repr=False)

    def to_part_sourcing(self) -> PartSourcing:
        return PartSourcing(
            lcsc_part=self.lcsc_part,
            mpn=self.mpn or None,
            jlcpcb_basic=self.is_basic,
            stock=self.stock,
            unit_price_usd=self.unit_price_usd,
            datasheet_url=self.datasheet_url,
        )


def _parse_price(raw_val: Any) -> Optional[float]:
    if raw_val is None or raw_val == "":
        return None
    try:
        val = float(raw_val)
        return val if val >= 0.0 else None
    except (TypeError, ValueError):
        return None


def _parse_candidate(item: dict[str, Any]) -> Optional[JLCPartCandidate]:
    lcsc_raw = item.get("lcsc")
    if lcsc_raw is None:
        return None
    try:
        lcsc_part = normalize_lcsc_code(lcsc_raw)
    except ValueError:
        return None

    stock_raw = item.get("stock")
    stock = int(stock_raw) if isinstance(stock_raw, (int, float)) and stock_raw >= 0 else 0
    price = _parse_price(item.get("price") if "price" in item else item.get("price1"))
    is_basic = bool(item.get("is_basic", False))
    is_preferred = bool(item.get("is_preferred", False))
    in_stock = bool(item.get("in_stock", stock > 0))

    return JLCPartCandidate(
        lcsc_part=lcsc_part,
        mpn=str(item.get("mfr") or ""),
        package=str(item.get("package") or ""),
        description=str(item.get("description") or ""),
        stock=stock,
        unit_price_usd=price,
        is_basic=is_basic,
        is_preferred=is_preferred,
        in_stock=in_stock,
        datasheet_url=item.get("datasheet") or None,
        raw=item,
    )


def _rank_candidates(
    candidates: list[JLCPartCandidate],
    *,
    prefer_basic: bool = True,
    min_stock: int = 10,
) -> list[JLCPartCandidate]:
    """Rank JLCPCB parts: in-stock -> meets min_stock -> Basic/Preferred -> low price -> high stock."""

    def _sort_key(c: JLCPartCandidate) -> tuple[int, int, int, int, float, int]:
        meets_stock = 1 if (c.in_stock and c.stock >= min_stock) else 0
        basic_score = 1 if (prefer_basic and c.is_basic) else 0
        pref_score = 1 if (prefer_basic and c.is_preferred) else 0
        price_val = c.unit_price_usd if c.unit_price_usd is not None else 1e9
        return (
            0 if c.in_stock else 1,
            0 if meets_stock else 1,
            0 if basic_score else 1,
            0 if pref_score else 1,
            price_val,
            -c.stock,
        )

    return sorted(candidates, key=_sort_key)


class JLCSearchClient:
    """Synchronous HTTP client for jlcsearch.tscircuit.com."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        timeout_s: float = 15.0,
        http_client: Optional[httpx.Client] = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(
            base_url=self.base_url,
            timeout=timeout_s,
            headers={"User-Agent": DEFAULT_USER_AGENT},
            follow_redirects=True,
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> JLCSearchClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _get_json(self, path: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        resp = self._client.get(path, params=params)
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict):
            raise ValueError(f"Unexpected JSON response from {path}: expected object")
        return data

    def search_parts(
        self,
        query: str,
        *,
        package: Optional[str] = None,
        limit: int = 10,
        prefer_basic: bool = True,
        min_stock: int = 10,
        in_stock_only: bool = True,
    ) -> list[JLCPartCandidate]:
        """Full-text search across JLCPCB parts with Basic-part and stock ranking."""
        params: dict[str, Any] = {
            "q": query,
            "limit": max(limit * 3, 25),
            "full": "true",
        }
        if package:
            params["package"] = package

        data = self._get_json("/api/search", params=params)
        items = data.get("components", [])
        candidates = [c for item in items if (c := _parse_candidate(item)) is not None]
        if in_stock_only:
            candidates = [c for c in candidates if c.in_stock and c.stock > 0]
        ranked = _rank_candidates(candidates, prefer_basic=prefer_basic, min_stock=min_stock)
        return ranked[:limit]

    def search_resistors(
        self,
        resistance: str,
        *,
        package: str = "0603",
        limit: int = 5,
        prefer_basic: bool = True,
        min_stock: int = 100,
    ) -> list[JLCPartCandidate]:
        """Search JLCPCB resistors by resistance value (e.g. '10k', '4.7k', '5.1k')."""
        params = {"resistance": resistance, "package": package}
        data = self._get_json("/resistors/list.json", params=params)
        items = data.get("resistors", [])
        candidates = [c for item in items if (c := _parse_candidate(item)) is not None]
        candidates = [c for c in candidates if c.in_stock and c.stock > 0]
        return _rank_candidates(candidates, prefer_basic=prefer_basic, min_stock=min_stock)[:limit]

    def search_capacitors(
        self,
        capacitance: str,
        *,
        package: str = "0603",
        limit: int = 5,
        prefer_basic: bool = True,
        min_stock: int = 100,
    ) -> list[JLCPartCandidate]:
        """Search JLCPCB capacitors by capacitance value (e.g. '100nF', '10uF')."""
        params = {"capacitance": capacitance, "package": package}
        data = self._get_json("/capacitors/list.json", params=params)
        items = data.get("capacitors", [])
        candidates = [c for item in items if (c := _parse_candidate(item)) is not None]
        candidates = [c for c in candidates if c.in_stock and c.stock > 0]
        return _rank_candidates(candidates, prefer_basic=prefer_basic, min_stock=min_stock)[:limit]

    def get_part_by_lcsc(self, lcsc_part: str | int) -> Optional[JLCPartCandidate]:
        """Look up a single JLCPCB part by LCSC number (e.g. 'C6186')."""
        canonical = normalize_lcsc_code(lcsc_part)
        results = self.search_parts(canonical, limit=10, prefer_basic=False, min_stock=0, in_stock_only=False)
        for cand in results:
            if cand.lcsc_part == canonical:
                return cand
        return results[0] if results else None

    def fetch_easyeda_component(self, lcsc_part: str | int) -> dict[str, Any]:
        """Fetch raw EasyEDA component JSON (including packageDetail pad geometry) for an LCSC part."""
        canonical = normalize_lcsc_code(lcsc_part)
        data = self._get_json(f"/api/easyeda_components/{canonical}")
        details = data.get("easyeda_component_details")
        if not isinstance(details, dict) or not isinstance(details.get("easyeda_json"), dict):
            raise ValueError(f"No EasyEDA component JSON returned for {canonical}")
        return details["easyeda_json"]
