"""A company's listing status (``companies.listing_status``: active, suspended or delisted).

BSE's scrip master is read for delisted scrips too, so orders of companies that later delisted or merged keep
their company's name and ISIN in history, and statistics over the past do not count only the survivors.

Revision ID: 0006_listing_status
Revises: 0005_ohlc_bands
Create Date: 2026-12-18 17:40:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0006_listing_status'
down_revision: Union[str, Sequence[str], None] = '0005_ohlc_bands'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('companies', sa.Column('listing_status', sa.String(length=16), nullable=True))


def downgrade() -> None:
    op.drop_column('companies', 'listing_status')
