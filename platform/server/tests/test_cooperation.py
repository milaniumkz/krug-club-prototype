from app.db import Revision, Audit, AppSetting
from app.app_config import KEY
from conftest import login
from test_system import consent

base = '/api/workspace/resources'
mod = '/api/admin/moderation/'
data = dict(name='Кофейня', category='Кафе', address='Центр', percent=15, terms='На завтраки')


def test_partner_acceptance_is_bound_to_payload_and_both_parties(world):
    c, factory, _ = world
    owner, admin, other = (login(c, x) for x in ('owner', 'admin', 'other'))
    body = dict(kind='venue', data=data)
    assert c.post(base, headers=owner, json=body).status_code == 422
    proof = consent(c, owner, data)
    for invalid in [dict(proof, accepted=False), dict(proof, accepted='true')]:
        assert c.post(base, headers=owner, json=dict(body, consent=invalid)).status_code == 422
    body['consent'] = proof
    assert c.post(base, headers=other, json=body).status_code == 409
    assert c.post(base, headers=owner, json=dict(body, data=dict(data,percent=50))).status_code == 409
    row = c.post(base, headers=owner, json=body).json()
    link = base+'/'+row['id']+'/agreements'
    rev = row['revision']['id']
    assert c.get(link, headers=other).status_code == 404
    assert c.get(link, headers=login(c,'1001')).status_code == 403
    saved, = c.get(link, headers=admin).json()
    assert saved['accepted_at'] and 'approved_at' not in saved and saved['data']['percent']==15
    assert saved['terms'] and '21 рабочий день' in saved['text']
    assert c.post(mod+rev, headers=admin, json=dict(decision='approve')).is_success
    final, = c.get(link, headers=owner).json()
    assert final['status']=='approved' and final['admin_id']!=final['user_id']
    assert final['accepted_at']<=final['approved_at'] and final['version']==proof['version']
    assert c.post(mod+rev, headers=admin, json=dict(decision='approve')).status_code==409
    with factory() as db:
        assert db.query(Audit).filter_by(action='cooperation_confirmed').count()==1
        assert db.query(Revision).count()==1
        db.add(AppSetting(key=KEY,data={'terms_ru':'Изменённые условия'}))
        db.commit()
    assert c.get(link, headers=owner).json()==[final]
    assert c.post(base, headers=owner, json=body).status_code==409


def test_admin_cannot_accept_for_partner_and_rejection_is_not_confirmation(world):
    c, _, ids = world
    owner, admin, other = (login(c, x) for x in ('owner','admin','other'))
    body = dict(kind='venue',data=data,partner_id=ids['partner'])
    proof = consent(c,owner,data)
    assert c.post(base, headers=admin, json=dict(body,consent=proof)).status_code==403
    row=c.post(base, headers=admin, json=body).json()
    assert row['revision']['status']=='awaiting_partner'
    rev=row['revision']['id']
    link='/api/workspace/revisions/'+rev+'/consent'
    assert c.post(mod+rev,headers=admin,json=dict(decision='approve')).status_code==409
    assert c.post(link,headers=admin,json=proof).status_code==403
    assert c.get(link,headers=other).status_code==404
    proof['version']=c.get(link,headers=owner).json()['version']
    assert c.post(link,headers=owner,json=proof).json()['status']=='pending'
    assert c.post(link,headers=owner,json=proof).status_code==409
    assert c.post(mod+rev,headers=admin,json=dict(decision='reject',reason='Уточните условия')).is_success
    doc,=c.get(base+'/'+row['id']+'/agreements',headers=owner).json()
    assert doc['status']=='rejected' and 'approved_at' not in doc
    assert c.post(base+'/'+row['id']+'/revisions',headers=owner,json={'data':data}).status_code==422
