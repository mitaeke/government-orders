"""Copy every table from one database to another (``govorders db copy``), e.g. a development SQLite
database into the Postgres of a Docker Compose deployment.

The target must hold no rows. The command creates the schema, or brings an Alembic-managed one to
the current revision (``alembic upgrade head``).  Tables are copied in foreign-key order, in batches.  Two kinds of
reference cannot be filled in that order, so they are written after every table is copied: a table
that points at itself (an awarder's parent may come later in the table) and the one cycle between
tables (an order event's primary item belongs to that event).  Postgres checks every foreign key
row by row, and a SQLite target is made to do the same, so a copy that works into one works into
the other.  Postgres sequences are then moved past the copied ids so new rows do not collide.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import Engine, Table, bindparam, create_engine, event, func, inspect, select, text, update

from govorders.db import models  # noqa: F401  (registers the tables)
from govorders.db.base import Base

log = logging.getLogger(__name__)
BACKEND_DIR = Path(__file__).resolve().parents[2]


def deferred_columns() -> dict[str, list[str]]:
    """Foreign-key columns written after every table is copied: self-references and the use_alter cycle."""
    out: dict[str, list[str]] = {}
    for table in Base.metadata.sorted_tables:
        for fk in table.foreign_keys:
            if fk.column.table is table or fk.use_alter or fk.constraint.use_alter:
                out.setdefault(table.name, []).append(fk.parent.name)
    return out


def _enforce_sqlite_fks(engine: Engine) -> None:
    if engine.dialect.name == "sqlite":
        event.listen(engine, "connect", lambda conn, _rec: conn.execute("PRAGMA foreign_keys=ON"))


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
    tables = inspect(create_engine(dst_url)).get_table_names()
    if not tables or "alembic_version" in tables:  # new, or managed by Alembic: bring it to head
        say("bringing the target to the current schema (alembic upgrade head)")
        migrate_to_head(dst_url)
    dst: Engine = create_engine(dst_url)
    _enforce_sqlite_fks(dst)
    have = set(inspect(src).get_table_names())
    counts: dict[str, int] = {}
    with dst.begin() as out:
        busy = [t.name for t in Base.metadata.sorted_tables
                if out.execute(select(func.count()).select_from(t)).scalar()]
        if busy:
            raise RuntimeError(f"target already has rows in {', '.join(busy)}; copy into an empty database")
    deferred = deferred_columns()
    later: list[tuple[Table, str, list[dict]]] = []  # (table, column, [{_id, _v}])
    with src.connect() as inp, dst.begin() as out:
        for table in Base.metadata.sorted_tables:
            if table.name not in have:
                say(f"{table.name}: not in the source, skipped")
                continue
            src_cols = {c["name"] for c in inspect(src).get_columns(table.name)}
            cols = [c for c in table.columns if c.name in src_cols]
            pk = list(table.primary_key.columns)
            hold = [c for c in deferred.get(table.name, ()) if c in src_cols]
            if hold and len(pk) != 1:
                raise RuntimeError(f"{table.name}: deferred references need a single-column primary key")
            held: dict[str, list[dict]] = {c: [] for c in hold}
            n = 0
            result = inp.execute(select(*cols).order_by(*pk)).mappings()
            while chunk := result.fetchmany(batch):
                rows = [dict(r) for r in chunk]
                for c in hold:
                    held[c] += [{"_id": r[pk[0].name], "_v": r[c]} for r in rows if r.get(c) is not None]
                    for r in rows:
                        r[c] = None
                out.execute(table.insert(), rows)
                n += len(rows)
            counts[table.name] = n
            later += [(table, c, v) for c, v in held.items() if v]
            say(f"{table.name}: {n} rows")
        for table, col, values in later:
            key = next(iter(table.primary_key.columns))
            out.execute(update(table).where(key == bindparam("_id")).values({col: bindparam("_v")}), values)
            say(f"{table.name}.{col}: {len(values)} references restored")
        if dst.dialect.name == "postgresql":
            for table in Base.metadata.sorted_tables:
                pk = list(table.primary_key.columns)
                if len(pk) == 1 and pk[0].autoincrement in (True, "auto") and pk[0].type.python_type is int:
                    out.execute(text(f"SELECT setval(pg_get_serial_sequence('{table.name}', '{pk[0].name}'), "
                                     f"COALESCE((SELECT MAX({pk[0].name}) FROM {table.name}), 0) + 1, false)"))
    src.dispose()
    dst.dispose()
    return counts
