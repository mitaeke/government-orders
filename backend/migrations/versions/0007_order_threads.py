"""Order threads: the filings that disclose one order over time (``order_events.thread_key``, ``thread_role``,
``first_disclosure``).

An L1, the Letter of Award and the contract of one order, or an award disclosed again "in continuation to our
intimation", are linked so the order's value counts once; a cancellation marks its order (see
govorders/pipeline/lifecycle.py).  The columns are rebuilt with the order events by the dedup stage.

Revision ID: 0007_order_threads
Revises: 0006_listing_status
Create Date: 2026-12-18 18:30:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0007_order_threads'
down_revision: Union[str, Sequence[str], None] = '0006_listing_status'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('order_events', sa.Column('thread_key', sa.String(length=64), nullable=True))
    op.add_column('order_events', sa.Column('thread_role', sa.String(length=16), nullable=True))
    op.add_column('order_events', sa.Column('first_disclosure', sa.Date(), nullable=True))
    op.create_index(op.f('ix_order_events_thread_key'), 'order_events', ['thread_key'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_order_events_thread_key'), table_name='order_events')
    op.drop_column('order_events', 'first_disclosure')
    op.drop_column('order_events', 'thread_role')
    op.drop_column('order_events', 'thread_key')
