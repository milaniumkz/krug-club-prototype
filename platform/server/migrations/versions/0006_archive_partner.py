"""Retain historical references when a partner is removed."""
from alembic import op
import sqlalchemy as sa

revision = '0006'
down_revision = '0005'


def upgrade():
    op.add_column('partners', sa.Column('deleted_at', sa.DateTime(), nullable=True))


def downgrade():
    op.drop_column('partners', 'deleted_at')
