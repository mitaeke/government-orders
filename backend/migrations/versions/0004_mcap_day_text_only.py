"""The day each order's market cap is as of (``event_market.mcap_day``), and orders held only because
their value or awarder was read from the filing's prose (``order_events.text_only``).

The market cap an order is compared with is the one at the last close before the news when a
market-cap file or price of that day exists, and otherwise the scrip master's figure, which is as of
the day the master was fetched.  The page now says which day it is.  Historical orders, filed before
the standard annexure, mostly state their value and buyer in prose: the Historical orders tab shows
those as "read from text", apart from the verified ones.  Both columns are filled by the next
deduplication (which enriches).

Revision ID: 0004_mcap_day_text_only
Revises: 0003_nse_pr_xbrl_flags
Create Date: 2026-12-16 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0004_mcap_day_text_only'
down_revision: Union[str, Sequence[str], None] = '0003_nse_pr_xbrl_flags'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('event_market', sa.Column('mcap_day', sa.Date(), nullable=True))
    op.add_column('order_events', sa.Column('text_only', sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column('order_events', 'text_only')
    op.drop_column('event_market', 'mcap_day')
