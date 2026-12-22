"""Only counts leave the server. Names alone never identify records for deletion."""
import uuid
import re
from collections import Counter
from sqlalchemy import select, func
from app.db import SessionLocal, Organization, Partner, User, Resource, Audit

def review(key):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, 'qmet-store-review-2026/'+key))

def marked(name):
    return bool(re.search(r'демо|demo|тест|test|^qa\b|учебн', name, re.I))

with SessionLocal() as db:
    demo_users = set(db.scalars(select(Audit.target).where(Audit.action=='demo_member_created')))
    demo_resources = set(db.scalars(select(Audit.target).where(Audit.action=='demo_resource_approved')))
    demo_partners = set(db.scalars(select(Resource.partner_id).where(Resource.id.in_(demo_resources))))
    print('seed counts',len(demo_users),len(demo_resources),len(demo_partners))
    print('partners',Counter(('store' if p.id==review('partner') else 'seed' if p.id in demo_partners else 'marked' if marked(p.name) else 'other',bool(p.deleted_at),bool(p.fixture_org_id)) for p in db.scalars(select(Partner))))
    print('orgs',Counter(('store' if o.id==review('org') else 'demo' if o.name=='Демонстрационная организация · QAZAQMETAL' else 'marked' if marked(o.name) else 'other',bool(o.deleted_at)) for o in db.scalars(select(Organization))))
    print('members',Counter(('store' if uid==review('member-user') else 'seed' if uid in demo_users else 'marked' if marked(name) else 'other',status,archived is not None) for uid,name,status,archived in db.execute(select(User.id,User.name,User.status,Organization.deleted_at).join(Organization).where(User.role=='member'))))
    print('resources',Counter((r.kind,'seed' if r.id in demo_resources else 'store' if r.partner_id==review('partner') else 'marked' if marked((r.published or {}).get('name','')) else 'other',r.deleted) for r in db.scalars(select(Resource))))
