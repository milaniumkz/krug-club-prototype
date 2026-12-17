from app.db import Resource
from conftest import login, PERSONAL


def test_directory_and_removal(world):
    c, factory, ids = world
    admin = login(c, 'admin')
    base = '/api/admin/organizations'
    org = c.post(base, headers=admin, json={'name': 'Second', 'code': 'NEW'}).json()
    with factory() as db:
        for partner, audience in [(ids['partner'], org['id']), (ids['other_partner'], ids['org'])]:
            db.add(Resource(kind='venue', partner_id=partner, published={'organization_ids': [audience]}))
        db.commit()
    result = c.post('/api/admin/accounts', headers=admin, json={
        'organization_id': org['id'], 'employee_number': '0002', 'name': 'Second member'})
    assert result.status_code == 201
    auth = dict(identifier=org['login'], password='123456', portal='admin')
    assert c.post('/api/auth/login', json=auth).status_code == 200
    path = '/api/organization/directory'
    assert c.get(path).status_code == 428
    assert c.post('/api/auth/password', json=dict(old_password='123456', new_password=PERSONAL)).status_code == 200
    assert c.get('/api/admin/accounts').status_code == 403
    assert c.delete(base+'/'+ids['org']).status_code == 403
    assert c.get(path, params={'organization_id': ids['org']}).json() == {
        'employees': [dict(name='Second member', number='0002', status='active')],
        'partners': [dict(name='Тестовый партнёр А'), dict(name='Тестовый партнёр Б')]}
    assert c.delete(base+'/'+org['id'], headers=admin).status_code == 200
    assert c.get(path).status_code == 401
    assert c.get('/api/admin/accounts?q=0002', headers=admin).json()['total'] == 0
    assert [o['id'] for o in c.get(base, headers=admin).json()] == [ids['org']]
    assert c.post(base+'/'+org['id']+'/access', headers=admin).status_code == 404
    assert c.post(base+'/'+ids['org']+'/access', headers=admin).json()['login']
    assert c.post(base+'/'+ids['org']+'/access', headers=admin).status_code == 409


def manager(c, admin, org_id):
    account = c.post('/api/admin/organizations/'+org_id+'/access', headers=admin).json()
    assert c.post('/api/auth/login', json=dict(identifier=account['login'], password='123456')).is_success
    response = c.post('/api/auth/password', json=dict(old_password='123456', new_password=PERSONAL))
    c.cookies.clear()
    return {'Authorization': 'Bearer '+response.json()['token']}


def test_local_partner_block_isolates_catalog_qr_and_notifications(world):
    import uuid
    from app.db import Organization, User, Notification
    from app.notifications import push_eligible
    from app.security import hash_password
    from conftest import TEMP
    from test_system import setup_catalog, submit, approve
    c, admin, partner, member, venue, _, qr = setup_catalog(world)
    _, factory, ids = world
    with factory() as db:
        org = Organization(name='Second', code='B2')
        db.add(org)
        db.flush()
        db.add(User(name='Other employee', organization_id=org.id, employee_number='2002',
                    password_hash=hash_password(TEMP)))
        row = db.get(Resource, venue['id'])
        row.published = {**row.published, 'organization_ids': [org.id, ids['org']]}
        db.add(Resource(kind='banner', partner_id=ids['partner'], venue_id=row.id, published={'name':'Banner'}))
        db.commit()
    second = login(c, '2002')
    owner = manager(c, admin, ids['org'])
    path = '/api/organization/partners/'+ids['partner']+'/block'
    for person in (member, second):
        assert c.get('/api/catalog', headers=person).json()['total'] == 1
        assert c.put('/api/me/favorites/'+venue['id'], headers=person).is_success
    assert c.put(path, headers=member, json={'blocked': True, 'reason': 'Нарушены условия договора'}).status_code == 403
    assert c.put(path, headers=owner, json={'blocked': True, 'reason': 'Нарушены условия договора', 'organization_id':org.id}).status_code == 422
    assert c.put(path.replace(ids['partner'], 'unknown'), headers=owner,
                 json={'blocked': True, 'reason': 'Нарушены условия договора'}).status_code == 404
    assert c.put(path, headers=owner, json={'blocked': True, 'reason': 'Нарушены условия договора'}).is_success
    assert c.get('/api/organization/directory?partners_only=true', headers=owner).json()['partners'][0]['blocked']
    assert c.get('/api/catalog/'+venue['id'], headers=member).status_code == 404
    assert c.get('/api/catalog', headers=member).json()['total'] == 0
    for endpoint in ['me/favorites', 'categories', 'banners', 'me/notifications']:
        assert c.get('/api/'+endpoint, headers=member).json() == []
    assert c.get('/api/catalog', headers=second).json()['total'] == 1
    assert c.get('/api/banners', headers=second).json()
    for person, status in [(member,409),(second,200)]:
        assert c.post('/api/scan', headers=person, json=dict(code=qr,request_id=str(uuid.uuid4()))).status_code == status
    with factory() as db:
        n = db.query(Notification).filter_by(kind='new_venue').first()
        assert not push_eligible(db, db.get(User, n.user_id), n)
    approve(c, admin, submit(c,partner,'offer',venue['id'],percent=25,terms='Меню'))
    assert c.put(path, headers=owner, json={'blocked': False}).is_success
    assert c.get('/api/catalog', headers=member).json()['total'] == 1
    assert c.get('/api/me/favorites', headers=member).json() == [venue['id']]
    assert not any(n['kind']=='new_offer' for n in c.get('/api/me/notifications',headers=member).json())
    assert any(n['kind']=='new_offer' for n in c.get('/api/me/notifications',headers=second).json())


def test_scoped_account_operations_and_filters(world):
    c, _, ids = world
    admin = login(c, 'admin')
    owner = manager(c, admin, ids['org'])
    other = c.post('/api/admin/organizations', headers=admin, json=dict(code='O2', name='Other')).json()
    path = '/api/organization/accounts'
    new = dict(name='Worker', employee_number='2000', organization_id=other['id'])
    foreign = c.post('/api/admin/accounts', headers=admin, json=new).json()['user']['id']
    assert c.post(path, headers=owner, json=new).status_code == 403
    new['organization_id'] = ids['org']
    assert c.post(path, headers=owner, json={**new,'role':'admin','username':'hack'}).status_code == 403
    for target in [foreign, c.get('/api/auth/me', headers=owner).json()['id']]:
        assert c.post(path+'/'+target+'/status',headers=owner,json=dict(status='blocked',reason='Test')).status_code==404
        assert c.post(path+'/'+target+'/reset-password',headers=owner).status_code==404
    uid = c.post(path, headers=owner, json=new).json()['user']['id']
    assert c.get(path, headers=owner, params={'organization_id':other['id']}).json()['total']==0
    assert c.get(path+'/import-template',headers=owner).is_success
    for org, status in [(other['id'],403),(ids['org'],200)]:
        res = c.post(path+'/import',params={'organization_id':org},headers=owner,
                     files={'file':('staff.csv',b'employee_number,name\n2001,Person\n')})
        assert res.status_code==status
    for status in ['blocked','active','dismissed']:
        assert c.post(path+'/'+uid+'/status',headers=owner,json=dict(status=status,reason='Test')).is_success
    assert c.post(path+'/'+uid+'/reset-password',headers=owner).is_success
    params=dict(organization_id=ids['org'],status='dismissed',role='member',q='work',password='temporary')
    for url,h in [(path,owner),('/api/admin/accounts',admin)]:
        result=c.get(url,headers=h,params=params).json()
        assert result['total']==1 and result['items'][0]['id']==uid
    assert c.get('/api/admin/filter-options',headers=owner).status_code==403
    assert ids['org'] in c.get('/api/admin/filter-options',headers=admin).json()['organization_id']
    assert len(c.get('/api/admin/audit',headers=admin,params=dict(
        organization_id=ids['org'],role='organization',action='account_status_changed')).json())==3


def test_admin_filter_combinations(world):
    c, _, ids = world
    admin, member = login(c, 'admin'), login(c, '1001')
    assert c.post('/api/tickets', headers=member, json=dict(subject='Payroll', message='Need help')).is_success
    params = dict(status='open', role='member', organization_id=ids['org'], q='pay')
    assert len(c.get('/api/tickets', headers=admin, params=params).json()) == 1
    params['status'] = 'closed'
    assert c.get('/api/tickets', headers=admin, params=params).json() == []
    assert c.get('/api/admin/accounts?start=2100-01-01', headers=admin).json()['total'] == 0
    assert c.get('/api/admin/accounts?start=2025-03-01&end=2025-02-01', headers=admin).status_code == 422
    assert c.get('/api/admin/accounts?role=partner&limit=1&offset=1', headers=admin).json()['total'] == 2
    assert c.get('/api/admin/accounts?q=%25', headers=admin).json()['total'] == 0
    assert c.get('/api/admin/organizations', headers=admin).json()[0]['employee_count'] == 1
    assert len(c.get('/api/admin/partners', headers=admin, params={'organization_id': ids['org']}).json()) == 2
    assert c.get('/api/auth/sessions?end=2000-01-01', headers=member).json() == []


def test_block_reason_inbox_and_push(world, monkeypatch):
    from app.db import Audit, Notification, PushDelivery, PushDevice, User
    from app.notifications import push_eligible
    from app.push_worker import message_for
    from test_system import setup_catalog, submit, approve

    c, admin, partner, member, *_ = setup_catalog(world)
    _, factory, ids = world
    approve(c, admin, submit(c, partner, name='Второй филиал'))
    owner = manager(c, admin, ids['org'])
    other = login(c, 'other')
    c.post('/api/admin/accounts', headers=admin, json=dict(
        role='partner', partner_id=ids['partner'], username='second', name='Second')).raise_for_status()
    device = c.post('/api/me/push-devices', headers=partner, json=dict(
        platform='web', language='ru', token='test-partner-registration-token')).json()['id']
    path = '/api/organization/partners/'+ids['partner']+'/block'
    inbox = '/api/me/notifications?kind=partner_blocked'
    for invalid in [None, '', '  ', 'ab', 'x'*401]:
        body = {'blocked': True}
        if invalid is not None:
            body['reason'] = invalid
        assert c.put(path, headers=owner, json=body).status_code == 422
    assert c.get(inbox, headers=partner).json() == []
    assert c.get('/api/catalog', headers=member).json()['total'] == 2
    reason = 'Скидка не предоставлена по условиям договора'
    for _ in range(2):
        assert c.put(path, headers=owner, json=dict(blocked=True, reason='  '+reason+'  ')).is_success
    assert c.get('/api/organization/directory?partners_only=true',headers=owner).json()['partners'][0]['reason']==reason
    for account in [other, member, owner]:
        assert c.get(inbox, headers=account).json() == []
    first, = c.get(inbox, headers=partner).json()
    assert not first['read']
    assert 'Тестовая организация' in first['body'] and reason in first['body'] and reason in first['body_kk']
    monkeypatch.setenv('PARTNER_HOST', 'partners.example.org')
    with factory() as db:
        assert db.query(Notification).filter_by(kind='partner_blocked').count() == 2
        notice = db.get(Notification, first['id'])
        recipient = db.get(User, notice.user_id)
        assert db.query(PushDelivery).filter_by(notification_id=notice.id).one().device_id == device
        assert push_eligible(db, recipient, notice)
        message = message_for(notice, db.get(PushDevice, device), recipient)
        assert message['notification']['body'] == first['body']
        assert message['android']['notification']['channel_id']=='partner_updates'
        assert message['webpush']['fcm_options']['link'].endswith('?notification='+notice.id)
        assert db.query(Audit).filter_by(action='partner_blocked_local').one().detail['reason']==reason
    monkeypatch.delenv('PARTNER_HOST')
    assert c.put(path, headers=owner, json={'blocked':False}).is_success
    assert c.put(path, headers=owner, json=dict(blocked=True,reason='Другая причина')).is_success
    newest, previous = c.get(inbox, headers=partner).json()
    assert previous['id']==first['id'] and 'Другая причина' in newest['body']
    with factory() as db:
        assert not push_eligible(db, recipient, notice)
        assert push_eligible(db, recipient, db.get(Notification, newest['id']))


def test_new_partner_notification_profile_and_local_block(world, monkeypatch):
    from app.db import Notification, PushDelivery, PushDevice, User
    from app.push_worker import message_for
    from app.notifications import push_eligible

    c, factory, ids = world
    admin = login(c, 'admin')
    owner = manager(c, admin, ids['org'])
    c.post('/api/admin/organizations', headers=admin, json=dict(name='Second', code='NEW')).raise_for_status()
    c.post('/api/me/push-devices', headers=owner, json=dict(
        platform='web', language='ru', token='test-organization-registration-token')).raise_for_status()
    profile = dict(name='Восток', city='Семей', contacts='test@example.com', description='Кофейня')
    pid = c.post('/api/admin/partners', headers=admin, json=profile).json()['id']
    c.put('/api/admin/partners/'+pid, headers=admin, json=profile).raise_for_status()
    notice, = c.get('/api/me/notifications', headers=owner).json()
    assert notice['partner_id'] == pid and 'Семей' in notice['body'] and 'Восток' in notice['body']
    link = '/api/me/notifications/'+notice['id']+'/read'
    assert c.post(link, headers=admin).status_code == 404
    assert c.post(link, headers=owner).json()['partner_id'] == pid
    path = '/api/organization/partners/'+pid
    assert c.get(path, headers=admin).status_code == 403
    assert profile.items() <= c.get(path, headers=owner).json().items()
    with factory() as db, monkeypatch.context() as env:
        env.setenv('ADMIN_HOST', 'admin.example.org')
        assert db.query(Notification).filter_by(kind='new_partner').count() == 2
        assert db.query(PushDelivery).count() == 1
        n = db.get(Notification, notice['id'])
        user = db.get(User, n.user_id)
        assert push_eligible(db, user, n)
        message = message_for(n, db.query(PushDevice).one(), user)
        assert message['webpush']['fcm_options']['link'] == 'https://admin.example.org/?notification='+n.id
    c.put(path+'/block', headers=owner, json=dict(blocked=True, reason='Проверка условий')).raise_for_status()
    assert c.get(path, headers=owner).json()['blocked']
    with factory() as db:
        assert not push_eligible(db, user, n)
