from app.db import User, Partner, Organization
from test_system import setup_catalog
import uuid


def test_admin_overview(world):
    c, admin, partner, member, _, _, qr = setup_catalog(world)
    with world[1]() as db:
        db.add(Partner(name='Fixture', fixture_org_id=world[2]['org']))
        db.add(Organization(name='Another',code='SECOND',active=False))
        for status in ['blocked','dismissed']:
            db.add(User(name=status,role='member',status=status,organization_id=world[2]['org'],password_hash='x'))
        db.commit()
    path='/api/workspace/stats'
    assert c.get(path,headers=member).status_code==403
    assert 'summary' not in c.get(path, headers=partner).json()
    c.post('/api/scan', headers=member, json={'code':qr,'request_id':str(uuid.uuid4())}).raise_for_status()
    data=c.get(path,headers=admin).json()
    s=data['summary']
    assert (s['organizations'],s['org_active'],s['partners'],s['published'])==(2,1,2,1)
    assert (s['members'],s['accessible'],s['dismissed'],s['blocked'])==(2,1,1,1)
    assert s['largest'][0]['members']==2
    assert data['top_orgs'][0]['uses']==data['top_partners'][0]['uses']==1
    empty=c.get(path+'?end=2020-01-01',headers=admin).json()
    assert empty['total_uses']==0 and empty['summary']==s and not empty['top_orgs']
