"""Foreign-exchange conversion to INR on the order's date.

* Pegged currencies are derived from USD: AED, SAR, QAR, OMR, BHD (USD pegs), NPR (fixed to INR),
  BTN (at par with INR).
* Others: ECB reference rates via Frankfurter (``api.frankfurter.dev``), cached in ``fx_rates``;
  the rate of the order date or the last published rate before it.
* No rate (e.g. KWD, LKR, BDT, KES): ``None`` — the company's own stated INR figure is used when
  it gives one, otherwise the value goes to review.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from govorders.db.models import FxRate

log = logging.getLogger(__name__)

FRANKFURTER = "https://api.frankfurter.dev/v1"
USD_PEGS = {"AED": Decimal("3.6725"), "SAR": Decimal("3.75"), "QAR": Decimal("3.64"), "OMR": Decimal("0.3845"),
            "BHD": Decimal("0.376")}
INR_FIXED = {"INR": Decimal(1), "BTN": Decimal(1), "NPR": Decimal(1) / Decimal("1.6")}
ECB_CURRENCIES = {"USD", "EUR", "GBP", "JPY", "AUD", "CAD", "CHF", "CNY", "SGD", "MYR", "IDR", "THB", "PHP", "KRW",
                  "ZAR", "NZD", "HKD", "BRL", "MXN", "TRY", "SEK", "NOK", "DKK", "PLN", "CZK", "HUF", "RON", "ISK",
                  "ILS"}


class FxConverter:
    def __init__(self, session: Session, client=None, *, offline: bool = False) -> None:
        self.session = session
        self.client = client
        self.offline = offline
        self._mem: dict[tuple[date, str], Decimal | None] = {}

    def inr_per_unit(self, currency: str, day: date) -> Decimal | None:
        cur = (currency or "").upper()
        if cur in INR_FIXED:
            return INR_FIXED[cur]
        if cur in USD_PEGS:
            usd = self.inr_per_unit("USD", day)
            return usd / USD_PEGS[cur] if usd is not None else None
        if cur not in ECB_CURRENCIES:
            return None
        key = (day, cur)
        if key not in self._mem:
            self._mem[key] = self._lookup(cur, day)
        return self._mem[key]

    def _lookup(self, cur: str, day: date) -> Decimal | None:
        # The cache is keyed by the day asked for: a rate cached for an earlier day is not the
        # rate of this day (the ECB publishes every working day), so it is used only offline.
        row = self.session.scalar(select(FxRate).where(FxRate.currency == cur, FxRate.day == day))
        if row is not None:
            return Decimal(str(row.inr_per_unit))
        if self.offline or self.client is None:
            row = self.session.scalar(select(FxRate).where(FxRate.currency == cur, FxRate.day < day,
                                                           FxRate.day >= day - timedelta(days=6))
                                      .order_by(FxRate.day.desc()))
            return Decimal(str(row.inr_per_unit)) if row is not None else None
        try:
            resp = self.client.get(f"{FRANKFURTER}/{day.isoformat()}", params={"base": cur, "symbols": "INR"})
            data = resp.json()
            rate = Decimal(str(data["rates"]["INR"]))
            published = date.fromisoformat(data.get("date") or day.isoformat())
        except Exception as exc:  # network or format problem: no rate, value goes to review
            log.warning("FX %s %s unavailable: %s", cur, day, exc)
            return None
        # stored under the day asked for; the source names the ECB publication day it carries
        self.session.add(FxRate(day=day, currency=cur, inr_per_unit=float(rate),
                                source=f"ecb/frankfurter:{published.isoformat()}"))
        self.session.flush()
        return rate
