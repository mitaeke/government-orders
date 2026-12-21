"""What an order means for the stock: when the news came out, the gap at open, the price band, liquidity and
the run-up before the news (event_market); the order against the company's own record, and facts worth
checking (order_events).  All rebuilt by the enrich stage.

Revision ID: 0009_impact
Revises: 0008_annual_results
Create Date: 2026-12-19 04:30:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0009_impact'
down_revision: Union[str, Sequence[str], None] = '0008_annual_results'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MARKET = [('news_timing', sa.String(length=16)), ('gap_t0', sa.Float()), ('gap_ar_t0', sa.Float()),
          ('circuit_t0', sa.String(length=8)), ('turnover_cr', sa.Float()), ('runup_10', sa.Float())]
EVENTS = [('x_median', sa.Float()), ('prior_orders', sa.Integer()), ('prior_bigger', sa.Date()),
          ('nth_from_buyer', sa.Integer()), ('caution', sa.JSON())]


def upgrade() -> None:
    for name, kind in MARKET:
        op.add_column('event_market', sa.Column(name, kind, nullable=True))
    for name, kind in EVENTS:
        op.add_column('order_events', sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    for name, _ in reversed(EVENTS):
        op.drop_column('order_events', name)
    for name, _ in reversed(MARKET):
        op.drop_column('event_market', name)
