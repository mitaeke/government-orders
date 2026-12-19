"""Annual results (revenue and profit) for each company's financial year, from BSE's results data
(govorders/fundamentals.py), and each order's size against that revenue.

Revision ID: 0008_annual_results
Revises: 0007_order_threads
Create Date: 2026-12-19 03:30:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0008_annual_results'
down_revision: Union[str, Sequence[str], None] = '0007_order_threads'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'annual_results',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('company_id', sa.Integer(), nullable=False),
        sa.Column('fy_end', sa.Date(), nullable=False),
        sa.Column('fy_begin', sa.Date(), nullable=True),
        sa.Column('status', sa.String(length=12), nullable=False),
        sa.Column('basis', sa.String(length=16), nullable=True),
        sa.Column('audited', sa.Boolean(), nullable=True),
        sa.Column('revenue_inr', sa.BigInteger(), nullable=True),
        sa.Column('other_income_inr', sa.BigInteger(), nullable=True),
        sa.Column('total_income_inr', sa.BigInteger(), nullable=True),
        sa.Column('net_profit_inr', sa.BigInteger(), nullable=True),
        sa.Column('period_code', sa.String(length=12), nullable=True),
        sa.Column('note', sa.String(length=300), nullable=True),
        sa.Column('fetched_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('company_id', 'fy_end'),
    )
    op.create_index(op.f('ix_annual_results_company_id'), 'annual_results', ['company_id'], unique=False)
    op.create_index(op.f('ix_annual_results_fy_end'), 'annual_results', ['fy_end'], unique=False)
    op.add_column('companies', sa.Column('fy_end_month', sa.Integer(), nullable=True))
    op.add_column('order_events', sa.Column('revenue_pct', sa.Float(), nullable=True))
    op.add_column('order_events', sa.Column('revenue_inr', sa.BigInteger(), nullable=True))
    op.add_column('order_events', sa.Column('revenue_fy_end', sa.Date(), nullable=True))
    op.add_column('order_events', sa.Column('revenue_basis', sa.String(length=16), nullable=True))


def downgrade() -> None:
    op.drop_column('order_events', 'revenue_basis')
    op.drop_column('order_events', 'revenue_fy_end')
    op.drop_column('order_events', 'revenue_inr')
    op.drop_column('order_events', 'revenue_pct')
    op.drop_column('companies', 'fy_end_month')
    op.drop_index(op.f('ix_annual_results_fy_end'), table_name='annual_results')
    op.drop_index(op.f('ix_annual_results_company_id'), table_name='annual_results')
    op.drop_table('annual_results')
