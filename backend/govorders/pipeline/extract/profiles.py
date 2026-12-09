"""Company format profiles: hand-reviewed YAML (value bands, unit conventions, label quirks)."""

from __future__ import annotations

from functools import lru_cache

import yaml

from govorders.config import PACKAGE_DATA_DIR

PROFILE_DIR = PACKAGE_DATA_DIR / "company_profiles"


@lru_cache
def _profiles() -> tuple[dict[str, dict], dict[int, dict]]:
    by_symbol: dict[str, dict] = {}
    by_scrip: dict[int, dict] = {}
    for path in sorted(PROFILE_DIR.glob("*.yaml")):
        prof = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        match = prof.get("match") or {}
        if match.get("nse_symbol"):
            by_symbol[str(match["nse_symbol"]).upper()] = prof
        if match.get("bse_scrip"):
            by_scrip[int(match["bse_scrip"])] = prof
    return by_symbol, by_scrip


def profile_for(*, nse_symbol: str | None = None, bse_scrip: int | None = None) -> dict:
    by_symbol, by_scrip = _profiles()
    if nse_symbol and nse_symbol.upper() in by_symbol:
        return by_symbol[nse_symbol.upper()]
    if bse_scrip and bse_scrip in by_scrip:
        return by_scrip[bse_scrip]
    return {}
