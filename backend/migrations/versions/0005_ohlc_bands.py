"""Open, high and low prices with the close, and the days a stock hit its price band (``prices_daily.open``,
``high``, ``low``, ``band``; ``index_daily.open``, ``high``, ``low``).

The price reaction can then be read from the first price a buyer could get after the news (the open), and a
day a stock was locked at its upper circuit is known (its close understates the demand, and nobody could buy
at it).  NSE's daily bundle lists the band hits; BSE's files do not.  Existing rows keep nulls until their
day's files are loaded again (``govorders cloud-run --job history`` re-reads the market files of the days the
history walk has covered).

Revision ID: 0005_ohlc_bands
Revises: 0004_mcap_day_text_only
Create Date: 2026-12-18 10:30:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0005_ohlc_bands'
down_revision: Union[str, Sequence[str], None] = '0004_mcap_day_text_only'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    for col in ('open', 'high', 'low'):
        op.add_column('prices_daily', sa.Column(col, sa.Float(), nullable=True))
        op.add_column('index_daily', sa.Column(col, sa.Float(), nullable=True))
    op.add_column('prices_daily', sa.Column('band', sa.String(length=1), nullable=True))


def downgrade() -> None:
    op.drop_column('prices_daily', 'band')
    for col in ('open', 'high', 'low'):
        op.drop_column('index_daily', col)
        op.drop_column('prices_daily', col)
