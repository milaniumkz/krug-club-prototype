"""Preserve existing blocks without inventing reasons or notifying retroactively."""
from alembic import op
import sqlalchemy as sa

revision = '0008'
down_revision = '0007'


def upgrade():
    op.add_column('organization_partner_blocks', sa.Column('reason', sa.String(400), nullable=True))
    op.add_column('organization_partner_blocks', sa.Column('event_key', sa.String(100), nullable=True))


def downgrade():
    op.drop_column('organization_partner_blocks', 'event_key')
    op.drop_column('organization_partner_blocks', 'reason')
