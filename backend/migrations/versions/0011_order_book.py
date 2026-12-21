"""The order book: stated order books (filings' text and results filings), each company's metrics (order book,
trailing and forward multiples, the verdict) and each order's branch and unexecuted share (govorders/orderbook.py).

Revision ID: 0011_order_book
Revises: 0010_financials
Create Date: 2026-12-21 18:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0011_order_book'
down_revision: Union[str, Sequence[str], None] = '0010_financials'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

METRICS = [
    ('mcap_inr', sa.BigInteger()), ('mcap_day', sa.Date()), ('fin_source', sa.String(length=8)),
    ('fin_basis', sa.String(length=16)), ('fin_end', sa.Date()), ('revenue_inr', sa.BigInteger()),
    ('pbt_inr', sa.BigInteger()), ('pat_inr', sa.BigInteger()), ('pat_owners', sa.Boolean()),
    ('ebitda_inr', sa.BigInteger()), ('bs_date', sa.Date()), ('book_value_inr', sa.BigInteger()),
    ('borrowings_inr', sa.BigInteger()), ('cash_inr', sa.BigInteger()), ('py_revenue_inr', sa.BigInteger()),
    ('py_fy_end', sa.Date()), ('ob_kind', sa.String(length=10)), ('ob_existing_inr', sa.BigInteger()),
    ('ob_existing_date', sa.Date()), ('ob_new_inr', sa.BigInteger()), ('ob_new_since', sa.Date()),
    ('ob_new_count', sa.Integer()), ('ob_total_inr', sa.BigInteger()), ('ob_gov_existing_inr', sa.BigInteger()),
    ('ob_gov_new_inr', sa.BigInteger()), ('ob_co_existing_inr', sa.BigInteger()), ('ob_co_new_inr', sa.BigInteger()),
    ('ob_years', sa.Float()), ('ob_assumed_pct', sa.Float()), ('n_gov_orders', sa.Integer()),
    ('n_co_orders', sa.Integer()), ('stated_inr', sa.BigInteger()), ('stated_as_on', sa.Date()),
    ('stated_source', sa.String(length=8)), ('stated_text', sa.String(length=400)), ('pe', sa.Float()),
    ('mcap_pbt', sa.Float()), ('ev_inr', sa.BigInteger()), ('ev_ebitda', sa.Float()), ('pb', sa.Float()),
    ('margin', sa.Float()), ('ob_x_revenue', sa.Float()), ('ob_x_mcap', sa.Float()),
    ('fwd_revenue_inr', sa.BigInteger()), ('fwd_pat_inr', sa.BigInteger()), ('fwd_pe', sa.Float()),
    ('fwd_pb', sa.Float()), ('verdict', sa.String(length=12)), ('verdict_missing', sa.JSON()),
]


def upgrade() -> None:
    op.create_table(
        'order_book_statements',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('company_id', sa.Integer(), nullable=False),
        sa.Column('as_on', sa.Date(), nullable=False),
        sa.Column('value_inr', sa.BigInteger(), nullable=False),
        sa.Column('kind', sa.String(length=8), nullable=False),
        sa.Column('source', sa.String(length=8), nullable=False),
        sa.Column('filed_on', sa.Date(), nullable=True),
        sa.Column('document_id', sa.Integer(), nullable=True),
        sa.Column('attachment', sa.String(length=200), nullable=True),
        sa.Column('text', sa.String(length=400), nullable=True),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_order_book_statements_company_id'), 'order_book_statements', ['company_id'],
                    unique=False)
    op.create_index(op.f('ix_order_book_statements_as_on'), 'order_book_statements', ['as_on'], unique=False)
    op.create_table(
        'company_metrics',
        sa.Column('company_id', sa.Integer(), nullable=False),
        sa.Column('as_of', sa.Date(), nullable=False),
        *[sa.Column(name, kind, nullable=True) for name, kind in METRICS],
        sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('company_id'),
    )
    op.add_column('order_events', sa.Column('ob_branch', sa.String(length=12), nullable=True))
    op.add_column('order_events', sa.Column('ob_remaining_pct', sa.Float(), nullable=True))
    op.add_column('order_events', sa.Column('ob_period_basis', sa.String(length=10), nullable=True))


def downgrade() -> None:
    for c in ('ob_period_basis', 'ob_remaining_pct', 'ob_branch'):
        op.drop_column('order_events', c)
    op.drop_table('company_metrics')
    op.drop_index(op.f('ix_order_book_statements_as_on'), table_name='order_book_statements')
    op.drop_index(op.f('ix_order_book_statements_company_id'), table_name='order_book_statements')
    op.drop_table('order_book_statements')
