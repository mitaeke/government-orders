"""Copy every table from one database to another (``govorders db copy``), e.g. a development SQLite
database into the Postgres of a Docker Compose deployment.

The target must be empty and at the current schema (``alembic upgrade head``; the command runs it
when the target has no tables).  Tables are copied in foreign-key order, in batches.  The one cycle
(an order event's primary item belongs to that event) is closed after both tables are filled, and
Postgres sequences are moved past the copied ids so new rows do not collide.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import Engine, create_engine, func, inspect, select, text, update

from govorders.db import models  # noqa: F401  (registers the tables)
from govorders.db.base import Base

log = logging.getLogger(__name__)
CYCLE = ("order_events", "primary_item_id")  # filled in after order_items exists
BACKEND_DIR = Path(__file__).resolve().parents[2]


def migrate_to_head(url: str) -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.attributes["configure_logger"] = False
    eng = create_engine(url)
    with eng.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    eng.dispose()


def copy_database(src_url: str, dst_url: str, *, batch: int = 2000,
                  progress: Callable[[str], None] | None = None) -> dict[str, int]:
    say = progress or log.info
    src: Engine = create_engine(src_url)
    if not inspect(create_engine(dst_url)).get_table_names():
        say("target is empty: creating the schema (alembic upgrade head)")
        migrate_to_head(dst_url)
    dst: Engine = create_engine(dst_url)
    have = set(inspect(src).get_table_names())
    counts: dict[str, int] = {}
    with dst.begin() as out:
        busy = [t.name for t in Base.metadata.sorted_tables
                if out.execute(select(func.count()).select_from(t)).scalar()]
        if busy:
            raise RuntimeError(f"target already has rows in {', '.join(busy)}; copy into an empty database")
    cycle_rows: list[dict] = []
    with src.connect() as inp, dst.begin() as out:
        for table in Base.metadata.sorted_tables:
            if table.name not in have:
                say(f"{table.name}: not in the source, skipped")
                continue
            src_cols = {c["name"] for c in inspect(src).get_columns(table.name)}
            cols = [c for c in table.columns if c.name in src_cols]
            n = 0
            result = inp.execute(select(*cols)).mappings()
            while chunk := result.fetchmany(batch):
                rows = [dict(r) for r in chunk]
                if table.name == CYCLE[0]:
                    cycle_rows += [{"_id": r["id"], "_v": r[CYCLE[1]]} for r in rows if r.get(CYCLE[1]) is not None]
                    for r in rows:
                        r[CYCLE[1]] = None
                out.execute(table.insert(), rows)
                n += len(rows)
            counts[table.name] = n
            say(f"{table.name}: {n} rows")
        if cycle_rows:
            from sqlalchemy import bindparam

            ev = Base.metadata.tables[CYCLE[0]]
            out.execute(update(ev).where(ev.c.id == bindparam("_id")).values({CYCLE[1]: bindparam("_v")}), cycle_rows)
        if dst.dialect.name == "postgresql":
            for table in Base.metadata.sorted_tables:
                pk = list(table.primary_key.columns)
                if len(pk) == 1 and pk[0].autoincrement in (True, "auto") and pk[0].type.python_type is int:
                    out.execute(text(f"SELECT setval(pg_get_serial_sequence('{table.name}', '{pk[0].name}'), "
                                     f"COALESCE((SELECT MAX({pk[0].name}) FROM {table.name}), 0) + 1, false)"))
    src.dispose()
    dst.dispose()
    return counts
