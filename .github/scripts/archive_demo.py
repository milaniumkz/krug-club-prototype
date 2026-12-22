"""Retire only verified seed accounts inside already archived organizations."""
import sys
import uuid
from sqlalchemy import delete, select, update
from app import session_events
from app.db import Audit, Organization, Partner, PushDevice, Resource, Session, SessionLocal, User, now


def review(label):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, 'qmet-store-review-2026/' + label))


def retire(db, include_store):
    users = list(db.scalars(select(User).where(User.id.in_(
        select(Audit.target).where(Audit.action=='demo_member_created'))).with_for_update()))
    for member in users:
        org = db.get(Organization, member.organization_id)
        if not (member.role == 'member' and member.employee_number in ('01', '02')
                and org and org.deleted_at and org.name == 'Демонстрационная организация · QAZAQMETAL'):
            raise ValueError('Unexpected demo ownership')
    if include_store:
        org = db.get(Organization, review('org'), with_for_update=True)
        partner = db.get(Partner, review('partner'), with_for_update=True)
        if not (org and org.deleted_at and partner and partner.fixture_org_id == org.id
                and partner.name.startswith('ДЕМО') and org.name.startswith('ДЕМО')):
            raise ValueError('Review organization is in use or changed')
        if db.scalar(select(Resource.id).where(Resource.partner_id == partner.id, Resource.deleted.is_(False))):
            raise ValueError('Review partner has nonarchived content')
        if db.scalar(select(User.id).where(User.partner_id == partner.id, User.id != review('partner-user'))):
            raise ValueError('Additional staff present')
        for role in ('partner', 'member'):
            u = db.get(User, review(role+'-user'), with_for_update=True)
            if not (u and u.role == role and u.name.startswith('ДЕМО') and
                    (u.partner_id == partner.id if role=='partner' else u.organization_id == org.id)):
                raise ValueError('Unexpected review account')
            users.append(u)
        if partner.deleted_at is None:
            partner.active = False
            partner.deleted_at = now()
            db.add(Audit(action='partner_deleted', target=partner.id, detail={'fixture': True}))
            session_events.publish(db, 'partner:'+partner.id)
            session_events.publish(db, 'catalog')
    changed = 0
    for u in users:
        target = 'dismissed' if u.role=='member' else 'blocked'
        if u.status != target:
            u.status = target
            u.status_reason = 'Тестовая запись удалена'
            db.add(Audit(action='account_status_changed', target=u.id, detail={'fixture':True,'status':target}))
            changed += 1
        db.execute(delete(Session).where(Session.user_id == u.id))
        db.execute(update(PushDevice).where(PushDevice.user_id == u.id).values(active=False))
        session_events.publish(db,u.id)
    return changed


if __name__ == '__main__':
    with SessionLocal.begin() as db:
        changed = retire(db, sys.argv[1]=='archive_all')
    print('Retired test accounts:', changed)
