"""FX conversion: the rate of the day asked for, never a stale cached one when online."""
from datetime import date
from decimal import Decimal

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from govorders.db.base import Base
from govorders.db.models import FxRate
from govorders.enrich.fx import FxConverter


class _Resp:
    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


class _Client:
    def __init__(self, rates: dict[str, tuple[str, float]]):
        self.rates = rates
        self.calls: list[str] = []

    def get(self, url, params=None):
        day = url.rsplit("/", 1)[-1]
        self.calls.append(day)
        published, rate = self.rates[day]
        return _Resp({"date": published, "rates": {"INR": rate}})


def _session() -> Session:
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    return Session(eng)


def test_online_fetches_the_day_instead_of_an_older_cached_rate():
    s = _session()
    s.add(FxRate(day=date(2026, 11, 18), currency="USD", inr_per_unit=93.44, source="ecb/frankfurter"))
    s.flush()
    client = _Client({"2026-11-24": ("2026-11-24", 92.31)})
    fx = FxConverter(s, client)
    assert fx.inr_per_unit("USD", date(2026, 11, 24)) == Decimal("92.31")
    assert client.calls == ["2026-11-24"]
    # cached under the day asked for, with the publication day in the source
    row = s.query(FxRate).filter_by(day=date(2026, 11, 24), currency="USD").one()
    assert row.source == "ecb/frankfurter:2026-11-24"
    # a second converter reads the cache without calling out
    client2 = _Client({})
    assert FxConverter(s, client2).inr_per_unit("USD", date(2026, 11, 24)) == Decimal("92.31")
    assert client2.calls == []


def test_weekend_day_gets_the_last_published_rate():
    s = _session()
    client = _Client({"2026-11-14": ("2026-11-13", 94.25)})  # a Saturday
    assert FxConverter(s, client).inr_per_unit("USD", date(2026, 11, 14)) == Decimal("94.25")
    assert s.query(FxRate).filter_by(day=date(2026, 11, 14)).one().source == "ecb/frankfurter:2026-11-13"


def test_offline_falls_back_to_the_latest_rate_within_a_week():
    s = _session()
    s.add(FxRate(day=date(2026, 11, 18), currency="USD", inr_per_unit=93.44, source="ecb/frankfurter"))
    s.flush()
    off = FxConverter(s, offline=True)
    assert off.inr_per_unit("USD", date(2026, 11, 20)) == Decimal("93.44")
    assert off.inr_per_unit("USD", date(2026, 12, 1)) is None  # nothing within six days


def test_pegged_currency_follows_usd():
    s = _session()
    s.add(FxRate(day=date(2026, 11, 24), currency="USD", inr_per_unit=92.31, source="t"))
    s.flush()
    aed = FxConverter(s, offline=True).inr_per_unit("AED", date(2026, 11, 24))
    assert aed is not None and abs(aed - Decimal("92.31") / Decimal("3.6725")) < Decimal("0.0001")
