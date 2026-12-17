"""Retain historical references when an organization is removed."""
from alembic import op
import sqlalchemy as sa

revision = '0005'
down_revision = '0004'


def upgrade():
    op.add_column('organizations', sa.Column('deleted_at', sa.DateTime(), nullable=True))


def downgrade():
    op.drop_column('organizations', 'deleted_at')
