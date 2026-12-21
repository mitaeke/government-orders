"""Materiality and share-price reaction of an order event (pure functions; see ``stage``).

* **Reaction day (T0)**: the session in which the market could first react: the
  dissemination day when the news came out before the 15:30 IST close on a trading day,
  otherwise the next trading day.  The **reference day** is the last close before T0; the
  market cap there is the pre-news value the order is compared with (materiality).
* **Returns**: ``close / prev_close - 1`` with the exchange's own previous close (adjusted
  on ex-dates).  A session the stock did not trade in counts as a zero return.
* **Abnormal return** = stock return - benchmark return (market-adjusted model: Nifty 500,
  or Nifty SME Emerge for SME stocks).  ``ar_t0``, ``ar_t1`` and ``car_0_5`` (T0..T+5);
  ``complete`` is false while T+5 is still in the future or data are missing.
* **Volume ratio**: T0 volume over the average of the 20 sessions before it.
* **When the news came out** (``news_timing``): before the 09:15 open, during the session, after the 15:30 close,
  or on a day the market was shut.
* **Gap at open**: T0's open over the previous close, less the benchmark's; for news out before the open it is
  the first price that could be traded on it.
* **Price band**: the stock hit its upper or lower price band (circuit) on T0 (NSE's list of band hits): an upper
  circuit means sellers were few and buying at that price was hardly possible.
* **Liquidity**: the median value traded in the 20 sessions before T0 (close × volume), in ₹ crore.
* **Run-up**: the abnormal returns of the ten sessions before T0, added up.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
MARKET_OPEN = time(9, 15)
MARKET_CLOSE = time(15, 30)
PATH_OFFSETS = range(-5, 6)
RUNUP_OFFSETS = range(-10, 0)
CAR_OFFSETS = range(6)
VOLUME_LOOKBACK = 20
MIN_VOLUME_HISTORY = 10
EXTREME_RETURN = 0.35  # a one-day move this large is checked against corporate actions

# order value / market cap, in percent: the bands the Reaction page and the typical reactions use
MATERIALITY_BUCKETS: tuple[tuple[str, str, float, float | None], ...] = (
    ("lt1", "< 1%", 0.0, 1.0),
    ("1-5", "1–5%", 1.0, 5.0),
    ("5-20", "5–20%", 5.0, 20.0),
    ("ge20", "≥ 20%", 20.0, None),
)

BENCH_MAIN = "Nifty 500"
BENCH_SME = "Nifty SME Emerge"


@dataclass(frozen=True)
class Bar:
    close: float
    prev_close: float | None
    volume: int | None
    open: float | None = None
    band: str | None = None  # "U" / "L": hit its upper / lower price band that day


class Calendar:
    """Trading days (from the benchmark index series)."""

    def __init__(self, days: list[date]) -> None:
        self.days = sorted(set(days))
        self._pos = {d: i for i, d in enumerate(self.days)}

    def __contains__(self, d: date) -> bool:
        return d in self._pos

    def __bool__(self) -> bool:
        return bool(self.days)

    def index(self, d: date) -> int | None:
        return self._pos.get(d)

    def last_before(self, d: date) -> date | None:
        i = bisect.bisect_left(self.days, d)
        return self.days[i - 1] if i > 0 else None

    def last_on_or_before(self, d: date) -> date | None:
        i = bisect.bisect_right(self.days, d)
        return self.days[i - 1] if i > 0 else None

    def first_after(self, d: date) -> date | None:
        i = bisect.bisect_right(self.days, d)
        return self.days[i] if i < len(self.days) else None


def news_days(disseminated: datetime | None, ist_date: date,
              cal: Calendar) -> tuple[date | None, date | None, list[str]]:
    """``(reference day, T0, flags)`` for news disseminated at ``disseminated`` (IST date ``ist_date``)."""
    flags: list[str] = []
    if disseminated is not None:
        local = disseminated.astimezone(IST)
        day, before_close = local.date(), local.time() < MARKET_CLOSE
    else:
        day, before_close = ist_date, True
        flags.append("time_unknown")
    if day in cal and before_close:
        return cal.last_before(day), day, flags
    return cal.last_on_or_before(day), cal.first_after(day), flags


def news_timing(disseminated: datetime | None, cal: Calendar) -> str | None:
    """pre_open | market_hours | after_close | closed_day (None: the time, or the market's days, unknown)."""
    if disseminated is None or not cal:
        return None
    local = disseminated.astimezone(IST)
    if local.date() > cal.days[-1]:
        return None
    if local.date() not in cal:
        return "closed_day"
    t = local.time()
    return "pre_open" if t < MARKET_OPEN else "market_hours" if t < MARKET_CLOSE else "after_close"


@dataclass
class Reaction:
    t0: date | None = None
    ret_t0: float | None = None
    ar_t0: float | None = None
    ar_t1: float | None = None
    car_0_5: float | None = None
    vol_ratio: float | None = None
    gap_t0: float | None = None  # T0's open / the previous close - 1
    gap_ar_t0: float | None = None  # less the benchmark's
    circuit_t0: str | None = None  # upper | lower
    turnover_cr: float | None = None  # median value traded a session, the 20 before T0
    runup_10: float | None = None  # abnormal returns of T-10..T-1, added up
    complete: bool = False
    flags: list[str] = field(default_factory=list)
    path: list[list] = field(default_factory=list)  # [offset, day, return, benchmark, abnormal]


def _ret(bar: Bar | None) -> float | None:
    if bar is None or not bar.prev_close:
        return None
    return bar.close / bar.prev_close - 1.0


def price_reaction(t0: date, cal: Calendar, bars: dict[date, Bar], bench: dict[date, Bar],
                   actions: list[date] | None = None) -> Reaction:
    """Abnormal returns around ``t0`` from one exchange's bars and the benchmark's."""
    out = Reaction(t0=t0)
    i0 = cal.index(t0)
    if i0 is None:
        out.flags.append("t0_not_trading_day")
        return out
    traded = sorted(bars)
    first_bar, last_bar = (traded[0], traded[-1]) if traded else (None, None)
    if first_bar is None or first_bar > t0:
        out.flags.append("no_prices")
        return out
    ars: dict[int, float] = {}
    no_trade = False
    for k in PATH_OFFSETS:
        i = i0 + k
        if i < 0 or i >= len(cal.days):
            continue
        d = cal.days[i]
        b = bench.get(d)
        m = _ret(b)
        if d in bars:
            r = _ret(bars[d])
        elif first_bar < d <= (last_bar or d):
            r, no_trade = 0.0, True  # no trade that session: the price did not move
        else:
            r = None
        ar = (r - m) if (r is not None and m is not None) else None
        out.path.append([k, d.isoformat(), _round(r), _round(m), _round(ar)])
        if ar is not None:
            ars[k] = ar
            if abs(r) >= EXTREME_RETURN:
                out.flags.append("extreme_return")
    if no_trade:
        out.flags.append("no_trade_sessions")
    run: list[float] = []
    for k in RUNUP_OFFSETS:
        i = i0 + k
        d = cal.days[i] if i >= 0 else None
        m = _ret(bench.get(d)) if d else None
        r = _ret(bars[d]) if d in bars else (0.0 if d and first_bar < d <= (last_bar or d) else None)
        if r is None or m is None:
            run = []
            break
        run.append(r - m)
    out.runup_10 = _round(sum(run)) if len(run) == len(RUNUP_OFFSETS) else None
    b0 = bars.get(t0)
    if b0 is not None and b0.open and b0.prev_close:
        out.gap_t0 = _round(b0.open / b0.prev_close - 1)
        bb = bench.get(t0)
        if bb is not None and bb.open and bb.prev_close:
            out.gap_ar_t0 = _round(out.gap_t0 - (bb.open / bb.prev_close - 1))
    out.circuit_t0 = {"U": "upper", "L": "lower"}.get(b0.band or "") if b0 is not None else None
    out.ret_t0 = _round(_ret(bars.get(t0))) if t0 in bars else (0.0 if 0 in ars else None)
    out.ar_t0 = _round(ars.get(0))
    out.ar_t1 = _round(ars.get(1))
    car = [ars[k] for k in CAR_OFFSETS if k in ars]
    out.car_0_5 = _round(sum(car)) if car else None
    out.complete = all(k in ars for k in CAR_OFFSETS)
    if not out.complete:
        out.flags.append("window_incomplete")
    if actions:
        lo = cal.days[max(i0 - VOLUME_LOOKBACK, 0)]
        hi = cal.days[min(i0 + max(CAR_OFFSETS), len(cal.days) - 1)]
        if any(lo <= a <= hi for a in actions):
            out.flags.append("corporate_action_in_window")
    # volume against the 20 sessions before T0 (no trade = 0 shares)
    hist_days = [cal.days[i] for i in range(max(i0 - VOLUME_LOOKBACK, 0), i0) if cal.days[i] >= first_bar]
    if t0 in bars and bars[t0].volume is not None and len(hist_days) >= MIN_VOLUME_HISTORY:
        vols = [(bars[d].volume or 0) if d in bars else 0 for d in hist_days]
        avg = sum(vols) / len(vols)
        out.vol_ratio = round(bars[t0].volume / avg, 2) if avg > 0 else None
    elif len(hist_days) < MIN_VOLUME_HISTORY:
        out.flags.append("short_history")
    if len(hist_days) >= MIN_VOLUME_HISTORY and all(bars[d].volume is not None for d in hist_days if d in bars):
        traded_value = sorted((bars[d].close * bars[d].volume) if d in bars else 0.0 for d in hist_days)
        mid = len(traded_value) // 2
        med = traded_value[mid] if len(traded_value) % 2 else (traded_value[mid - 1] + traded_value[mid]) / 2
        out.turnover_cr = round(med / 1e7, 3)
    out.flags = sorted(set(out.flags))
    return out


def _round(x: float | None) -> float | None:
    return None if x is None else round(x, 5)


def materiality_pct(value_inr: int | None, mcap_inr: int | None) -> float | None:
    if not value_inr or not mcap_inr or mcap_inr <= 0:
        return None
    return round(value_inr / mcap_inr * 100.0, 3)


def materiality_bucket(pct: float | None) -> str:
    if pct is None:
        return "unknown"
    for bid, _, lo, hi in MATERIALITY_BUCKETS:
        if pct >= lo and (hi is None or pct < hi):
            return bid
    return "unknown"
