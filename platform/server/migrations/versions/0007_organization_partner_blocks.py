"""Local partner restrictions independent of global partner status."""
from alembic import op
import sqlalchemy as sa

revision = '0007'
down_revision = '0006'


def upgrade():
    op.create_table('organization_partner_blocks',
        sa.Column('organization_id', sa.String(36), sa.ForeignKey('organizations.id'), primary_key=True),
        sa.Column('partner_id', sa.String(36), sa.ForeignKey('partners.id'), primary_key=True))


def downgrade():
    op.drop_table('organization_partner_blocks')
