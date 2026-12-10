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


def test_copy_restores_references_a_table_makes_to_itself(tmp_path):
    """An awarder's parent can sit later in the table (Postgres rejects that row by row)."""
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from govorders.db.base import get_engine, init_db
    from govorders.db.copy import copy_database, deferred_columns
    from govorders.db.models import Awarder

    assert deferred_columns() == {"awarders": ["parent_id"], "order_events": ["primary_item_id"]}
    src = f"sqlite:///{tmp_path / 'src.db'}"
    eng = get_engine(src)
    init_db(eng)
    with Session(eng) as s:
        child = Awarder(key="nr-zone", name="Northern Railway", kind="department", ownership="GOVERNMENT")
        s.add(child)
        s.flush()
        parent = Awarder(key="mor", name="Ministry of Railways", kind="ministry", ownership="GOVERNMENT")
        s.add(parent)
        s.flush()
        child.parent_id = parent.id  # the child's id is lower than its parent's
        s.commit()
    dst = f"sqlite:///{tmp_path / 'dst.db'}"
    copy_database(src, dst, progress=lambda _m: None)
    with Session(get_engine(dst)) as s:
        got = {a.key: a for a in s.scalars(select(Awarder))}
        assert got["nr-zone"].parent_id == got["mor"].id


def test_free_text_longer_than_its_column_is_cut_not_refused(tmp_path):
    """A 2,786-character "awarder name" (a held extraction) must not fail the write on Postgres."""
    from datetime import date

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from govorders.db.base import get_engine, init_db
    from govorders.db.models import Announcement, OrderItem

    eng = get_engine(f"sqlite:///{tmp_path / 'c.db'}")
    init_db(eng)
    with Session(eng) as s:
        a = Announcement(exchange="BSE", source="bse_api", exch_id="9", company_name="Alpha Ltd", subject="x",
                         ist_date=date(2026, 12, 1), tier="generic", subcategory="D" * 191)
        s.add(a)
        s.flush()
        s.add(OrderItem(announcement_id=a.id, item_index=0, awarder_name="w " * 1400, needs_review=True))
        s.commit()
    with Session(eng) as s:
        it = s.scalar(select(OrderItem))
        assert len(it.awarder_name) == 300 and it.awarder_name.endswith("…")
        assert len(s.scalar(select(Announcement.subcategory))) == 191  # fits the widened column


def test_a_missing_json_value_is_sql_null_everywhere(tmp_path):
    """IS NULL on a JSON column means the same on SQLite and Postgres, and survives a copy."""
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from govorders.db.base import get_engine, init_db
    from govorders.db.copy import copy_database
    from govorders.db.models import Document

    src = f"sqlite:///{tmp_path / 's.db'}"
    eng = get_engine(src)
    init_db(eng)
    with Session(eng) as s:
        s.add_all([Document(sha256="a" * 64, ext="pdf", size=1, path="a", ocr_pages=None),
                   Document(sha256="b" * 64, ext="pdf", size=1, path="b", ocr_pages=[2]),
                   Document(sha256="c" * 64, ext="pdf", size=1, path="c")])
        s.commit()
    dst = f"sqlite:///{tmp_path / 'd.db'}"
    copy_database(src, dst, progress=lambda _m: None)
    for url in (src, dst):
        with Session(get_engine(url)) as s:
            assert s.scalars(select(Document.path).where(Document.ocr_pages.is_not(None))).all() == ["b"], url


def test_nse_daily_file_xbrl_rows_are_flagged_on_upgrade(tmp_path):
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    cfg.attributes["configure_logger"] = False
    eng = create_engine(f"sqlite:///{tmp_path / 'x.db'}")

    def to(rev: str, *, down: bool = False) -> None:
        with eng.begin() as conn:
            cfg.attributes["connection"] = conn
            (command.downgrade if down else command.upgrade)(cfg, rev)

    to("0002_wider_categories")
    subjects = ["Bagging/Receiving of orders/contracts (Sub-para 4-Para B)", "Trading Window-XBRL",
                "Bagging/Receiving of orders/contracts"]
    with eng.begin() as conn:
        for i, subject in enumerate(subjects, 1):
            conn.exec_driver_sql(
                "INSERT INTO announcements (id, exchange, source, exch_id, company_name, ist_date, subject, "
                "headline, is_xbrl, tier, status, created_at) VALUES (?, 'NSE', 'nse_pr', ?, 'X Ltd', "
                "'2026-12-08', ?, '', ?, 'order', 'new', '2026-12-08 10:00:00')", (i, f"pr{i}", subject, i == 2))
    def flags() -> list[int]:
        with eng.connect() as conn:
            return [r[0] for r in conn.exec_driver_sql("SELECT is_xbrl FROM announcements ORDER BY id")]

    to("0003_nse_pr_xbrl_flags")
    assert flags() == [1, 1, 0]
    to("0002_wider_categories", down=True)
    assert flags() == [0, 1, 0]
    eng.dispose()
