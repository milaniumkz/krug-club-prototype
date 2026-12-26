"""Keep the actual agreement accepted with each publication, never infer past consent."""
from alembic import op
import sqlalchemy as sa

revision = '0010'
down_revision = '0009'


def upgrade():
    op.add_column('revisions', sa.Column('agreement', sa.JSON(), nullable=True))
    op.execute("UPDATE revisions SET status='awaiting_partner' WHERE status='pending' AND action='publish'")


def downgrade():
    op.execute("UPDATE revisions SET status='pending' WHERE status='awaiting_partner'")
    op.drop_column('revisions', 'agreement')
