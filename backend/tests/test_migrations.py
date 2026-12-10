"""The Alembic migrations build exactly the schema the models describe.

Runs on SQLite always; set ``GOVORDERS_TEST_PG_URL`` (e.g. postgresql+psycopg://u:p@host/db, an empty
database) to run the same check on Postgres.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from govorders.db import models  # noqa: F401
from govorders.db.base import Base

BACKEND = Path(__file__).resolve().parents[1]


def _upgrade_and_diff(url: str) -> list:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    cfg.attributes["configure_logger"] = False
    eng = create_engine(url)
    with eng.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    with eng.connect() as conn:
        mc = MigrationContext.configure(conn, opts={"compare_type": True})
        diff = compare_metadata(mc, Base.metadata)
        tables = set(inspect(conn).get_table_names())
    eng.dispose()
    assert set(Base.metadata.tables) <= tables
    return diff


def test_migrations_match_the_models_on_sqlite(tmp_path):
    assert _upgrade_and_diff(f"sqlite:///{tmp_path / 'm.db'}") == []


@pytest.mark.skipif(not os.environ.get("GOVORDERS_TEST_PG_URL"), reason="no Postgres test database configured")
def test_migrations_match_the_models_on_postgres():
    url = os.environ["GOVORDERS_TEST_PG_URL"]
    eng = create_engine(url)
    with eng.begin() as conn:  # start from an empty database
        conn.exec_driver_sql("DROP SCHEMA public CASCADE")
        conn.exec_driver_sql("CREATE SCHEMA public")
    eng.dispose()
    assert _upgrade_and_diff(url) == []


def test_copy_moves_every_row_and_closes_the_event_item_cycle(tmp_path):
    from datetime import date

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from govorders.db.base import get_engine, init_db
    from govorders.db.copy import copy_database
    from govorders.db.models import Announcement, Company, OrderEvent, OrderItem

    src = f"sqlite:///{tmp_path / 'src.db'}"
    eng = get_engine(src)
    init_db(eng)
    with Session(eng) as s:
        co = Company(name="Alpha Infra Ltd")
        s.add(co)
        s.flush()
        a = Announcement(exchange="BSE", source="bse_api", exch_id="1", company_id=co.id, company_name=co.name,
                         subject="Order", ist_date=date(2026, 12, 1), tier="order")
        s.add(a)
        s.flush()
        ev = OrderEvent(key="ev1", company_id=co.id, company_name=co.name, ist_date=date(2026, 12, 1),
                        fy="FY2026-27", fy_q="FY2026-27 Q3")
        s.add(ev)
        s.flush()
        it = OrderItem(announcement_id=a.id, item_index=0, company_id=co.id, event_id=ev.id, needs_review=False)
        s.add(it)
        s.flush()
        ev.primary_item_id = it.id
        s.commit()
    dst = f"sqlite:///{tmp_path / 'dst.db'}"
    counts = copy_database(src, dst, progress=lambda _m: None)
    assert counts["companies"] == counts["announcements"] == counts["order_events"] == counts["order_items"] == 1
    with Session(get_engine(dst)) as s:
        ev = s.scalar(select(OrderEvent))
        assert ev.primary_item_id == s.scalar(select(OrderItem.id))
    with pytest.raises(RuntimeError, match="empty database"):
        copy_database(src, dst, progress=lambda _m: None)
