"""Wider announcement category columns: BSE subcategory names run to 191 characters.

Revision ID: 0002_wider_categories
Revises: 0001_baseline
Create Date: 2026-12-10 18:40:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0002_wider_categories'
down_revision: Union[str, Sequence[str], None] = '0001_baseline'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('announcements') as batch:
        batch.alter_column('category', existing_type=sa.String(length=120), type_=sa.String(length=300),
                           existing_nullable=True)
        batch.alter_column('subcategory', existing_type=sa.String(length=160), type_=sa.String(length=300),
                           existing_nullable=True)


def downgrade() -> None:
    # values longer than the old limits are cut, as ClippedString would have cut them
    op.execute("UPDATE announcements SET category = substr(category, 1, 120) WHERE length(category) > 120")
    op.execute("UPDATE announcements SET subcategory = substr(subcategory, 1, 160) WHERE length(subcategory) > 160")
    with op.batch_alter_table('announcements') as batch:
        batch.alter_column('category', existing_type=sa.String(length=300), type_=sa.String(length=120),
                           existing_nullable=True)
        batch.alter_column('subcategory', existing_type=sa.String(length=300), type_=sa.String(length=160),
                           existing_nullable=True)
