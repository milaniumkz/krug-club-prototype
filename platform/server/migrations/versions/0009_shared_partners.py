"""Partner profiles and partner-level notices independent of venues."""
import uuid
from alembic import op
import sqlalchemy as sa

revision = '0009'
down_revision = '0008'


def upgrade():
    bind = op.get_bind()
    for name, length in [('city', 120), ('description', 2000), ('contacts', 500)]:
        op.add_column('partners', sa.Column(name, sa.String(length), nullable=False, server_default=''))
    op.add_column('partners', sa.Column('fixture_org_id', sa.String(36), nullable=True))
    # Preserve internal store-review and demo fixtures only, never legacy audience choices.
    def fixture(name):
        return str(uuid.uuid5(uuid.NAMESPACE_URL, 'qmet-store-review-2026/' + name))
    bind.execute(sa.text('UPDATE partners SET fixture_org_id=:org WHERE id=:partner'),
                 {'org': fixture('org'), 'partner': fixture('partner')})
    resources = sa.table('resources', sa.column('id'), sa.column('partner_id'), sa.column('kind'),
                         sa.column('published', sa.JSON()))
    audit = sa.table('audit', sa.column('target'), sa.column('action'))
    demo = bind.execute(sa.select(resources.c.partner_id, resources.c.published)
                        .join(audit, audit.c.target == resources.c.id)
                        .where(audit.c.action == 'demo_resource_approved', resources.c.kind == 'venue')).all()
    for partner_id, data in demo:
        ids = (data or {}).get('organization_ids') or []
        if ids:
            bind.execute(sa.text('UPDATE partners SET fixture_org_id=:org WHERE id=:partner'),
                         {'org': ids[0], 'partner': partner_id})

    # Migration 0002 uses current model metadata for a fresh database.
    columns = {c['name']: c for c in sa.inspect(bind).get_columns('notifications')}
    if 'partner_id' in columns:
        return
    sqlite = bind.dialect.name == 'sqlite'
    if sqlite:
        # SQLite recreates notifications. Preserve dependent delivery rows across the swap.
        bind.exec_driver_sql('CREATE TEMP TABLE saved_deliveries AS SELECT * FROM push_deliveries')
        bind.exec_driver_sql('DELETE FROM push_deliveries')
    with op.batch_alter_table('notifications') as batch:
        batch.alter_column('venue_id', existing_type=sa.String(36), nullable=True)
        batch.add_column(sa.Column('partner_id', sa.String(36), nullable=True))
        batch.create_foreign_key('fk_notice_partner', 'partners', ['partner_id'], ['id'])
    if sqlite:
        bind.exec_driver_sql('INSERT INTO push_deliveries SELECT * FROM saved_deliveries')
        bind.exec_driver_sql('DROP TABLE saved_deliveries')


def downgrade():
    raise RuntimeError('Partner notifications have no venue. Restore the pre-upgrade backup to downgrade.')
