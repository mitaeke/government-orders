"""Flag the XBRL rows of NSE's daily announcements file that end in "(Sub-para N-Para B)".

The loader used to recognise only subjects ending in "-XBRL", so the XBRL copies of Para B events
("Bagging/Receiving of orders/contracts (Sub-para 4-Para B)") were stored as PDF filings.  Data only:
the schema does not change.

Revision ID: 0003_nse_pr_xbrl_flags
Revises: 0002_wider_categories
Create Date: 2026-12-10 20:30:00

"""
import re
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0003_nse_pr_xbrl_flags'
down_revision: Union[str, Sequence[str], None] = '0002_wider_categories'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# the same test as govorders.sources.nse.subject_is_xbrl, frozen here as of this revision
_XBRL_SUBJECT_RE = re.compile(r"(?:-\s*XBRL|\(\s*Sub-para\s*\d+\s*-\s*Para\s*[A-Z]\s*\))\s*$", re.I)

ann = sa.table('announcements', sa.column('id', sa.Integer), sa.column('source', sa.String),
               sa.column('subject', sa.Text), sa.column('is_xbrl', sa.Boolean))


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(sa.select(ann.c.id, ann.c.subject).where(
        ann.c.source == 'nse_pr', ann.c.is_xbrl.is_(False))).all()
    ids = [i for i, subject in rows if subject and _XBRL_SUBJECT_RE.search(subject)]
    for k in range(0, len(ids), 500):
        conn.execute(sa.update(ann).where(ann.c.id.in_(ids[k:k + 500])).values(is_xbrl=True))


def downgrade() -> None:
    # back to the old loader's reading: only a "-XBRL" subject is an XBRL filing
    conn = op.get_bind()
    rows = conn.execute(sa.select(ann.c.id, ann.c.subject).where(
        ann.c.source == 'nse_pr', ann.c.is_xbrl.is_(True))).all()
    ids = [i for i, subject in rows if not (subject or '').upper().endswith('-XBRL')]
    for k in range(0, len(ids), 500):
        conn.execute(sa.update(ann).where(ann.c.id.in_(ids[k:k + 500])).values(is_xbrl=False))
