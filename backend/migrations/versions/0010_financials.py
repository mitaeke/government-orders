"""Financials for the order book's valuation: BSE's quarterly results, each company's TTM and balance sheet from its
results PDF (govorders/financials.py, govorders/resultspdf.py), and each order against TTM revenue.

Revision ID: 0010_financials
Revises: 0009_impact
Create Date: 2026-12-21 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0010_financials'
down_revision: Union[str, Sequence[str], None] = '0009_impact'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MONEY_Q = ['revenue_inr', 'other_income_inr', 'pbt_inr', 'pbt_before_exceptional_inr', 'net_profit_inr',
           'finance_costs_inr', 'depreciation_inr']
MONEY_F = ['revenue_inr', 'other_income_inr', 'pbt_inr', 'pbt_before_exceptional_inr', 'pat_inr', 'pat_owners_inr',
           'finance_costs_inr', 'depreciation_inr', 'book_value_inr', 'borrowings_inr', 'cash_inr',
           'total_assets_inr']


def upgrade() -> None:
    op.create_table(
        'quarterly_results',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('company_id', sa.Integer(), nullable=False),
        sa.Column('basis', sa.String(length=16), nullable=False),
        sa.Column('period_end', sa.Date(), nullable=False),
        sa.Column('status', sa.String(length=12), nullable=False),
        *[sa.Column(c, sa.BigInteger(), nullable=True) for c in MONEY_Q],
        sa.Column('filed_on', sa.Date(), nullable=True),
        sa.Column('fetched_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('company_id', 'basis', 'period_end'),
    )
    op.create_index(op.f('ix_quarterly_results_company_id'), 'quarterly_results', ['company_id'], unique=False)
    op.create_index(op.f('ix_quarterly_results_period_end'), 'quarterly_results', ['period_end'], unique=False)
    op.create_table(
        'company_financials',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('company_id', sa.Integer(), nullable=False),
        sa.Column('period_end', sa.Date(), nullable=False),
        sa.Column('status', sa.String(length=12), nullable=False),
        sa.Column('filed_at', sa.DateTime(), nullable=True),
        sa.Column('attachment', sa.String(length=200), nullable=True),
        sa.Column('unit', sa.String(length=10), nullable=True),
        sa.Column('pages', sa.String(length=40), nullable=True),
        sa.Column('ttm_basis', sa.String(length=16), nullable=True),
        sa.Column('ttm_source', sa.String(length=8), nullable=True),
        *[sa.Column(c, sa.BigInteger(), nullable=True) for c in MONEY_F[:8]],
        sa.Column('ttm_checked', sa.JSON(), nullable=True),
        sa.Column('bs_basis', sa.String(length=16), nullable=True),
        *[sa.Column(c, sa.BigInteger(), nullable=True) for c in MONEY_F[8:]],
        sa.Column('bs_notes', sa.JSON(), nullable=True),
        sa.Column('problems', sa.JSON(), nullable=True),
        sa.Column('fetched_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('company_id', 'period_end'),
    )
    op.create_index(op.f('ix_company_financials_company_id'), 'company_financials', ['company_id'], unique=False)
    op.create_index(op.f('ix_company_financials_period_end'), 'company_financials', ['period_end'], unique=False)
    op.add_column('order_events', sa.Column('ttm_revenue_pct', sa.Float(), nullable=True))
    op.add_column('order_events', sa.Column('ttm_revenue_inr', sa.BigInteger(), nullable=True))
    op.add_column('order_events', sa.Column('ttm_end', sa.Date(), nullable=True))
    op.add_column('order_events', sa.Column('ttm_basis', sa.String(length=16), nullable=True))


def downgrade() -> None:
    for c in ('ttm_basis', 'ttm_end', 'ttm_revenue_inr', 'ttm_revenue_pct'):
        op.drop_column('order_events', c)
    op.drop_index(op.f('ix_company_financials_period_end'), table_name='company_financials')
    op.drop_index(op.f('ix_company_financials_company_id'), table_name='company_financials')
    op.drop_table('company_financials')
    op.drop_index(op.f('ix_quarterly_results_period_end'), table_name='quarterly_results')
    op.drop_index(op.f('ix_quarterly_results_company_id'), table_name='quarterly_results')
    op.drop_table('quarterly_results')
