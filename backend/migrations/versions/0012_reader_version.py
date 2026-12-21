"""The results-PDF reader's version on each company's financials, so a company read only in part by an older reader
is read again (govorders/financials.py READER).

Revision ID: 0012_reader_version
Revises: 0011_order_book
Create Date: 2026-12-21 20:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0012_reader_version'
down_revision: Union[str, Sequence[str], None] = '0011_order_book'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('company_financials', sa.Column('reader', sa.String(length=8), nullable=True))


def downgrade() -> None:
    op.drop_column('company_financials', 'reader')
