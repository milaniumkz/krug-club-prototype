import io
import uuid
from datetime import timedelta

from PIL import Image
from sqlalchemy import select

from app.db import Resource, User, Visit, now
from conftest import PERSONAL, TEMP, login


def consent(client, headers, data, resource_id=None, kind='venue', venue_id=None):
    result = client.post('/api/workspace/agreement-preview', headers=headers,
                         json=dict(kind=kind, venue_id=venue_id, resource_id=resource_id, data=data))
    assert result.is_success, result.text
    return dict(accepted=True, version=result.json()['version'])


def submit(client, headers, kind='venue', venue_id=None, partner_id=None, **data):
    payload = {'name': 'Заведение', 'category': 'Ресторан', 'address': 'Адрес 1', **data}
    r = client.post('/api/workspace/resources', headers=headers,
                    json={'kind': kind, 'venue_id': venue_id, 'partner_id': partner_id, 'data': payload,
                          'consent': consent(client, headers, payload, kind=kind, venue_id=venue_id)})
    assert r.status_code == 201, r.text
    return r.json()


def approve(client, admin, row):
    r = client.post('/api/admin/moderation/' + row['revision']['id'], headers=admin,
                    json={'decision': 'approve'})
    assert r.status_code == 200, r.text


def setup_catalog(world):
    c, db, ids = world
    a, p, m = login(c, 'admin'), login(c, 'owner'), login(c, '1001')
    venue = submit(c, p, latitude=52.28, longitude=76.96)
    approve(c, a, venue)
    offer = submit(c, p, 'offer', venue['id'], percent=15, terms='На меню')
    approve(c, a, offer)
    qr = c.post(f'/api/workspace/resources/{venue["id"]}/qr', headers=p).json()['code']
    return c, a, p, m, venue, offer, qr


def test_temporary_password_gate_persistent_session_and_revocation(world):
    c, _, _ = world
    temp = login(c, '1001', change=False)
    assert c.get('/api/auth/me', headers=temp).json()['must_change_password']
    assert c.get('/api/catalog', headers=temp).status_code == 428
    r = c.post('/api/auth/password', headers=temp, json={'old_password': TEMP, 'new_password': PERSONAL})
    assert r.status_code == 200
    h = {'Authorization': 'Bearer ' + r.json()['token']}
    c.cookies.clear()
    assert c.get('/api/auth/me', headers=h).status_code == 200
    assert c.get('/api/auth/me', headers=temp).status_code == 401
    assert c.post('/api/auth/logout', headers=h).status_code == 200
    assert c.get('/api/auth/me', headers=h).status_code == 401


def test_member_cannot_manage_and_partner_is_isolated(world):
    c, _, _ = world
    m, p, other = login(c, '1001'), login(c, 'owner'), login(c, 'other')
    assert c.get('/api/admin/accounts', headers=p).status_code == 403
    assert c.get('/api/workspace/resources', headers=m).status_code == 403
    row = submit(c, p)
    assert c.get('/api/workspace/resources', headers=other).json() == []
    assert c.post(f'/api/workspace/resources/{row["id"]}/revisions', headers=other,
                  json={'data': {'name': 'Чужое'}}).status_code == 404


def test_moderation_reject_then_approve_and_keep_live_version(world):
    c, a, p, m, venue, _, _ = setup_catalog(world)
    body = {'data': {**venue['revision']['data'], 'name': 'Новое имя'}}
    body['consent'] = consent(c, p, body['data'], venue['id'])
    r = c.post(f'/api/workspace/resources/{venue["id"]}/revisions', headers=p, json=body)
    rev = r.json()['id']
    assert c.get('/api/catalog', headers=m).json()['items'][0]['data']['name'] == 'Заведение'
    assert c.post('/api/admin/moderation/'+rev, headers=p, json={'decision': 'approve'}).status_code == 403
    assert c.post('/api/admin/moderation/'+rev, headers=a, json={'decision': 'reject'}).status_code == 422
    assert c.post('/api/admin/moderation/'+rev, headers=a,
                  json={'decision': 'reject', 'reason': 'Нужно уточнить'}).status_code == 200
    r = c.post(f'/api/workspace/resources/{venue["id"]}/revisions', headers=p, json=body)
    rev = r.json()['id']
    assert c.post('/api/admin/moderation/'+rev, headers=a, json={'decision': 'approve'}).status_code == 200
    assert c.post('/api/admin/moderation/'+rev, headers=a, json={'decision': 'approve'}).status_code == 409
    assert c.get('/api/catalog', headers=m).json()['items'][0]['data']['name'] == 'Новое имя'


def test_qr_auto_detection_idempotency_cooldown_stats_and_rotation(world):
    c, a, p, m, venue, _, qr = setup_catalog(world)
    body = {'code': qr, 'request_id': str(uuid.uuid4())}
    r = c.post('/api/scan', headers=m, json=body)
    assert r.status_code == 200 and r.json()['percent'] == 15
    assert c.post('/api/scan', headers=m, json=body).json()['replay']
    body['request_id'] = str(uuid.uuid4())
    assert c.post('/api/scan', headers=m, json=body).json()['replay']
    assert len(c.get('/api/me/history', headers=m).json()) == 1
    stats = c.get('/api/workspace/stats', headers=p).json()
    assert stats['total_uses'] == 1
    assert 'user_id' not in stats['operations'][0]
    assert c.get('/api/workspace/stats', headers=login(c, 'other')).json()['total_uses'] == 0
    c.post(f'/api/workspace/resources/{venue["id"]}/qr', headers=p)
    body['request_id'] = str(uuid.uuid4())
    assert c.post('/api/scan', headers=m, json=body).status_code == 404
    assert c.post('/api/scan', headers=m, json={'code': 'https://example.com', 'request_id': str(uuid.uuid4())}).status_code == 400


def test_deleted_venue_hides_offers_and_qr(world):
    c, a, p, m, venue, _, qr = setup_catalog(world)
    r = c.post(f'/api/workspace/resources/{venue["id"]}/revisions', headers=p,
               json={'action': 'delete', 'data': venue['revision']['data']})
    assert r.status_code == 201
    assert c.get('/api/catalog', headers=m).json()['total'] == 1
    c.post('/api/admin/moderation/'+r.json()['id'], headers=a, json={'decision': 'approve'})
    assert c.get('/api/catalog', headers=m).json()['total'] == 0
    assert c.post('/api/scan', headers=m, json={'code': qr, 'request_id': str(uuid.uuid4())}).status_code == 404


def test_block_and_dismiss_revoke_sessions(world):
    c, a, _, m, _, _, qr = setup_catalog(world)
    account = c.get('/api/auth/me', headers=m).json()['id']
    r = c.post(f'/api/admin/accounts/{account}/status', headers=a,
               json={'status': 'blocked', 'reason': 'Нарушение правил'})
    assert r.status_code == 200
    assert c.get('/api/auth/me', headers=m).status_code == 401
    c.post(f'/api/admin/accounts/{account}/status', headers=a,
           json={'status': 'dismissed', 'reason': 'Увольнение'})
    r = c.post('/api/auth/login', json={'identifier': '1001', 'password': PERSONAL})
    assert r.status_code == 401


def test_expired_membership_no_history_created(world):
    c, _, _, m, _, _, qr = setup_catalog(world)
    with world[1]() as db:
        person = db.scalar(select(User).where(User.employee_number == '1001'))
        person.member_until = now() - timedelta(days=1); db.commit()
    assert c.post('/api/scan', headers=m, json={'code': qr, 'request_id': str(uuid.uuid4())}).status_code == 403
    assert c.get('/api/auth/me', headers=m).status_code == 403
    assert c.post('/api/auth/login', json={'identifier':'1001','password':PERSONAL}).status_code == 403
    with world[1]() as db:
        assert db.scalars(select(Visit)).all() == []


def test_import_atomic_and_standard_temporary_password(world):
    c, _, ids = world
    a = login(c, 'admin')
    r = c.post('/api/admin/accounts/import', headers=a, params={'organization_id': ids['org']},
               files={'file': ('employees.csv', 'employee_number,name\n2001,Человек А\n2002,Человек Б\n'.encode())})
    assert r.status_code == 200, r.text
    creds = r.json()['credentials']
    assert len(creds) == 2
    assert all(row['temporary_password'] == '123456' for row in creds)
    r = c.post('/api/admin/accounts/import', headers=a, params={'organization_id': ids['org']},
               files={'file': ('bad.csv', b'employee_number,name\n3001,Name A\n3001,Name B\n')})
    assert r.json()['skipped'] == 1
    assert c.get('/api/admin/accounts?q=3001', headers=a).json()['total'] == 1


def test_media_validation_banner_moderation_and_favorites(world):
    c, a, p, m, venue, _, _ = setup_catalog(world)
    assert c.post('/api/media', headers=p, files={'file': ('bad.svg', b'<svg/>')}).status_code == 422
    image = Image.new('RGB', (80, 40)); stream = io.BytesIO(); image.save(stream, 'PNG')
    r = c.post('/api/media', headers=p, files={'file': ('image.png', stream.getvalue())})
    assert r.status_code == 201
    path = r.json()['path']
    assert c.get(path, headers=m).headers['content-type'] == 'image/webp'
    banner = submit(c, p, 'banner', venue['id'], image=path)
    assert c.get('/api/banners', headers=m).json() == []
    approve(c, a, banner)
    assert len(c.get('/api/banners', headers=m).json()) == 1
    assert c.put('/api/me/favorites/'+venue['id'], headers=m).status_code == 200
    assert c.get('/api/me/favorites', headers=m).json() == [venue['id']]
    c.delete('/api/me/favorites/'+venue['id'], headers=m)
    assert c.get('/api/me/favorites', headers=m).json() == []


def test_geo_filter_and_search(world):
    c, _, _, m, _, _, _ = setup_catalog(world)
    result = c.get('/api/catalog?latitude=52.28&longitude=76.96', headers=m).json()
    assert result['items'][0]['distance_km'] == 0
    assert c.get('/api/catalog?west=1&south=1&east=2&north=2', headers=m).json()['total'] == 0
    assert c.get('/api/catalog?q=absent', headers=m).json()['total'] == 0


def test_csrf_rate_limit_and_password_not_exposed(world):
    c, _, _ = world
    assert c.post('/api/auth/login', headers={'Origin': 'https://evil.invalid'},
                  json={'identifier': 'admin', 'password': TEMP}).status_code == 403
    for _ in range(8):
        assert c.post('/api/auth/login', json={'identifier': 'admin', 'password': 'wrong'}).status_code == 401
    assert c.post('/api/auth/login', json={'identifier': 'admin', 'password': TEMP}).status_code == 429


def test_ticket_reply_persists(world):
    c, _, _ = world
    m, a = login(c, '1001'), login(c, 'admin')
    r = c.post('/api/tickets', headers=m, json={'subject': 'Вопрос', 'message': 'Как получить скидку?'})
    tid = r.json()['id']
    assert c.post('/api/admin/tickets/'+tid, headers=a,
                  json={'status': 'closed', 'reply': 'Откройте QR в нижнем меню'}).status_code == 200
    assert c.get('/api/tickets', headers=m).json()[0]['reply'] == 'Откройте QR в нижнем меню'


def test_pending_content_cannot_bypass_ownership_or_validation(world):
    c, _, ids = world
    p = login(c, 'owner')
    venue = submit(c, p, partner_id=ids['other_partner'])
    assert venue['partner_id'] == ids['partner']
    assert c.post('/api/workspace/resources', headers=p, json={
        'kind': 'offer', 'venue_id': venue['id'],
        'data': {'name': 'Invalid', 'percent': 101, 'terms': 'Terms'}}).status_code == 422
    assert c.post('/api/workspace/resources', headers=p, json={
        'kind': 'venue', 'data': {'name': 'Invalid', 'category': 'Shop', 'address': 'Street',
                                 'latitude': 120, 'longitude': 50}}).status_code == 422


def test_expired_offer_rejected_but_legacy_audience_ignored(world):
    c, _, _, m, venue, offer, qr = setup_catalog(world)
    with world[1]() as db:
        resource = db.get(Resource, offer['id'])
        resource.published = {**resource.published, 'ends_on': '2000-01-01'}
        db.commit()
    assert c.post('/api/scan', headers=m, json={'code': qr, 'request_id': str(uuid.uuid4())}).status_code == 409
    with world[1]() as db:
        resource = db.get(Resource, offer['id'])
        resource.published = {**resource.published, 'ends_on': None, 'organization_ids': ['other-organization']}
        db.commit()
    assert c.post('/api/scan', headers=m, json={'code': qr, 'request_id': str(uuid.uuid4())}).status_code == 200


def test_validation_never_echoes_password(world):
    c, _, _ = world
    h = login(c, '1001', change=False)
    secret = 'do-not-echo-this'
    r = c.post('/api/auth/password', headers=h, json={'old_password': secret, 'new_password': 'x7Q'})
    assert r.status_code == 422
    assert secret not in r.text and 'x7Q' not in r.text


def test_session_expiration(world):
    from app.db import Session
    c, factory, _ = world
    h = login(c, '1001')
    with factory() as db:
        for session in db.scalars(select(Session)).all():
            session.expires_at = now() - timedelta(seconds=1)
        db.commit()
    assert c.get('/api/auth/me', headers=h).status_code == 401


def test_concurrent_qr_only_one_visit_on_postgres(world):
    import pytest
    from concurrent.futures import ThreadPoolExecutor
    c, factory, _ = world
    with factory() as db:
        if db.bind.dialect.name != 'postgresql':
            pytest.skip('PostgreSQL row-lock integration test')
    c, _, _, m, _, _, qr = setup_catalog(world)
    def use(_):
        return c.post('/api/scan', headers=m, json={'code': qr, 'request_id': str(uuid.uuid4())})
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(use, range(4)))
    assert all(r.status_code == 200 for r in responses)
    assert len({r.json()['id'] for r in responses}) == 1
    assert len(c.get('/api/me/history', headers=m).json()) == 1


def test_catalog_query_budget_pagination_and_immediate_partner_disable(world):
    """Adding venues must not add one SQL query per venue or bypass fresh access rules."""
    from sqlalchemy import event
    from app.db import Partner
    c, a, p, m, venue, offer, _ = setup_catalog(world)
    _, factory, ids = world
    with factory() as db:
        for i in range(35):
            r = Resource(kind='venue', partner_id=ids['partner'], version=1,
                         published={**venue['revision']['data'], 'name': f'QA {i:03}'},
                         latitude=52.28, longitude=76.96)
            db.add(r); db.flush()
            db.add(Resource(kind='offer', partner_id=ids['partner'], venue_id=r.id,
                            version=1, published=offer['revision']['data']))
        db.commit()
    queries=[]
    engine=factory.kw['bind']
    def record(conn, cursor, statement, parameters, context, many):
        queries.append(statement)
    event.listen(engine, 'before_cursor_execute', record)
    try:
        result=c.get('/api/catalog?limit=10&offset=10', headers=m)
        assert result.status_code == 200
        body=result.json()
        assert body['total']==36 and len(body['items'])==10
        assert all(len(item['offers'])==1 for item in body['items'])
        assert len(queries)<=3, f'Catalog performed {len(queries)} SQL statements'
    finally:
        event.remove(engine, 'before_cursor_execute', record)
    with factory() as db:
        db.get(Partner, ids['partner']).active=False
        db.commit()
    assert c.get('/api/catalog', headers=m).json()['total']==0
    assert c.get('/api/catalog/'+venue['id'], headers=m).status_code==404
    assert c.get('/api/workspace/resources', headers=p).status_code==403


def test_administration_accounts_reset_sessions_options_and_audit(world):
    c, _, _=world
    a=login(c,'admin')
    org=c.post('/api/admin/organizations',headers=a,json={'code':'QA2','name':'Вторая организация'}).json()
    assert any(o['id']==org['id'] for o in c.get('/api/admin/organizations',headers=a).json())
    assert c.put('/api/admin/organizations/'+org['id'],headers=a,json={'code':'QA2','name':'Новое название','active':True}).status_code==200
    partner=c.post('/api/admin/partners',headers=a,json={'name':'Новый партнёр'}).json()
    assert any(p['id']==partner['id'] for p in c.get('/api/admin/partners',headers=a).json())
    assert c.put('/api/admin/partners/'+partner['id'],headers=a,json={'name':'Партнёр 2','active':False}).status_code==200
    r=c.post('/api/admin/accounts',headers=a,json={'name':'Работник QA','organization_id':org['id'],'employee_number':'QA-999','phone':'+77000000000'})
    assert r.status_code==201
    data=r.json();uid=data['user']['id'];temporary=data['temporary_password']
    assert temporary == '123456'
    r=c.post('/api/auth/login',json={'identifier':'QA-999','password':temporary})
    assert r.status_code==200
    h={'Authorization':'Bearer '+r.json()['token']};c.cookies.clear()
    assert c.get('/api/catalog',headers=h).status_code==428
    assert c.post('/api/auth/password',headers=h,json={'old_password':temporary,'new_password':PERSONAL}).status_code==200
    c.cookies.clear()
    r=c.post('/api/auth/login',json={'identifier':'+77000000000','password':PERSONAL})
    assert r.status_code==401
    r=c.post('/api/auth/login',json={'identifier':'QA-999','password':PERSONAL})
    assert r.status_code==200
    h={'Authorization':'Bearer '+r.json()['token']};c.cookies.clear()
    sessions=c.get('/api/auth/sessions',headers=h).json()
    assert len(sessions)>=1
    assert c.delete('/api/auth/sessions/'+sessions[-1]['id'],headers=h).status_code==200
    reset=c.post('/api/admin/accounts/'+uid+'/reset-password',headers=a)
    assert reset.status_code==200
    assert reset.json()['temporary_password'] == '123456'
    assert c.get('/api/auth/me',headers=h).status_code==401
    assert c.post('/api/auth/login',json={'identifier':'QA-999','password':PERSONAL}).status_code==401
    c.cookies.clear()
    assert c.get('/api/admin/accounts?q=QA-999&organization_id='+org['id'],headers=a).json()['total']==1
    assert c.get('/api/workspace/options',headers=a).status_code==200
    assert c.get('/api/admin/audit',headers=a).status_code==200
    assert c.post('/api/admin/accounts/'+uid+'/status',headers=a,json={'status':'dismissed','reason':'Уволен из организации'}).status_code==200
    assert c.post('/api/auth/login',json={'identifier':'QA-999','password':reset.json()['temporary_password']}).status_code==401


def test_all_protected_routes_reject_anonymous_access(world):
    from app.main import app
    from fastapi.routing import APIRoute
    c,_,_=world
    for route in app.routes:
        if not isinstance(route,APIRoute) or not route.path.startswith('/api/'):
            continue
        if route.path in ('/api/auth/login','/api/health','/api/meta','/api/map-style','/api/push-config','/api/push-config.js','/api/app-config','/privacy','/terms'):
            continue
        path=route.path
        for parameter in route.param_convertors:
            path=path.replace('{'+parameter+'}','00000000-0000-0000-0000-000000000000')
        for method in route.methods:
            response=c.request(method,path,json={})
            assert response.status_code==401,(method,path,response.status_code)


def test_favorites_catalog_is_paginated_private_and_uses_live_visibility(world):
    from app.db import Favorite
    c,a,p,m,venue,_,_=setup_catalog(world)
    assert c.put('/api/me/favorites/'+venue['id'],headers=m).status_code==200
    assert c.put('/api/me/favorites/'+venue['id'],headers=m).status_code==200
    result=c.get('/api/catalog?favorites_only=true&limit=1',headers=m)
    assert result.status_code==200 and result.json()['total']==1
    assert result.json()['items'][0]['id']==venue['id']
    assert c.get('/api/catalog?favorites_only=true&offset=1',headers=m).json()['items']==[]
    assert c.get('/api/catalog?favorites_only=true&q=ABSENT',headers=m).json()['total']==0
    with world[1]() as db:
        assert len(db.scalars(select(Favorite)).all())==1
    assert c.post('/api/admin/resources/'+venue['id']+'/visibility',headers=a,
                  json={'enabled':False,'reason':'Проверка скрытия'}).status_code==200
    assert c.get('/api/catalog?favorites_only=true',headers=m).json()['total']==0
    assert c.delete('/api/me/favorites/'+venue['id'],headers=m).status_code==200


def test_workspace_latest_revisions_have_constant_query_count(world):
    from app.db import Revision
    from sqlalchemy import event
    c,_,p,_,venue,_,_=setup_catalog(world)
    with world[1]() as db:
        for i in range(35):
            item=Resource(kind='venue',partner_id=world[2]['partner'])
            db.add(item);db.flush()
            db.add(Revision(resource_id=item.id,author_id=db.scalar(select(User.id).where(User.username=='owner')),
                payload={**venue['revision']['data'],'name':f'QA latest {i}'},base_version=0,status='pending'))
        db.commit()
    engine=world[1].kw['bind'];queries=[]
    def record(*args):queries.append(args[2])
    event.listen(engine,'before_cursor_execute',record)
    try:
        result=c.get('/api/workspace/resources?kind=venue',headers=p)
        assert result.status_code==200 and len(result.json())==36
        assert len(queries)<=3, f'{len(queries)} queries for workspace'
        assert all(row.get('revision') for row in result.json())
    finally:event.remove(engine,'before_cursor_execute',record)


def test_moderation_queue_reads_resources_without_n_plus_one(world):
    from sqlalchemy import event
    c,_,_=world;a,p=login(c,'admin'),login(c,'owner')
    for i in range(8):submit(c,p,name=f'QA pending {i}')
    engine=world[1].kw['bind'];queries=[]
    def record(*args):queries.append(args[2])
    event.listen(engine,'before_cursor_execute',record)
    try:
        response=c.get('/api/admin/moderation',headers=a)
        assert response.status_code==200 and len(response.json())==8
        assert len(queries)<=2
        assert all(row['resource']['kind']=='venue' for row in response.json())
    finally:event.remove(engine,'before_cursor_execute',record)


def test_csp_supports_local_browser_file_selection_without_opening_remote_origins(world):
    c,_,_=world
    response=c.get('/api/health')
    assert response.status_code==200
    policy=response.headers['content-security-policy']
    assert "connect-src 'self' blob:" in policy
    assert "frame-ancestors 'none'" in policy
    assert "object-src 'none'" in policy


def test_statistics_filter_and_group_on_kazakhstan_calendar_days(world):
    from datetime import datetime
    c,a,p,m,venue,offer,_=setup_catalog(world)
    with world[1]() as db:
        member=db.scalar(select(User).where(User.employee_number=='1001'))
        for moment in ['2026-11-17T18:59:00','2026-11-17T19:01:00','2026-11-18T18:59:00','2026-11-18T19:01:00']:
            db.add(Visit(request_id=str(uuid.uuid4()),user_id=member.id,organization_id=member.organization_id,
                partner_id=venue['partner_id'],venue_id=venue['id'],offer_id=offer['id'],
                venue_name='QA',offer_name='QA discount',percent=15,created_at=datetime.fromisoformat(moment)))
        db.commit()
    result=c.get('/api/workspace/stats?start=2026-11-18&end=2026-11-18',headers=p)
    assert result.status_code==200
    assert result.json()['total_uses']==2
    assert result.json()['days']=={'2026-11-18':2}
    assert len(result.json()['operations'])==2
    assert c.get('/api/workspace/stats?start=2026-11-19&end=2026-11-18',headers=a).status_code==422


def test_optional_membership_expiry_is_end_of_day_in_kazakhstan(world):
    from datetime import datetime,timezone
    c,_,ids=world;a=login(c,'admin')
    result=c.post('/api/admin/accounts',headers=a,json={'name':'QA member','organization_id':ids['org'],
        'employee_number':'KZ-001','member_until':'2027-01-31'})
    assert result.status_code==201
    until=datetime.fromisoformat(result.json()['user']['member_until'].replace('Z','+00:00'))
    local=until.astimezone(timezone(timedelta(hours=5)))
    assert local.date().isoformat()=='2027-01-31' and local.hour==23 and local.minute==59


def test_partner_removal_cascades_only_to_owned_content(world):
    c, admin, owner, member, venue, _, qr = setup_catalog(world)
    _, factory, ids = world
    other = login(c, 'other')
    pending = submit(c, owner)
    kept = submit(c, other, name='Другой партнёр')
    path = '/api/admin/partners/' + ids['partner']
    for headers in [owner, other, member]:
        assert c.delete(path, headers=headers).status_code == 403
    assert c.put('/api/me/favorites/'+venue['id'], headers=member).status_code == 200
    assert c.get('/api/catalog', headers=member).json()['total'] == 1
    assert c.post('/api/scan', headers=member, json=dict(code=qr, request_id=str(uuid.uuid4()))).is_success
    assert c.delete(path, headers=admin).status_code == 200
    assert c.delete(path, headers=admin).status_code == 404
    assert c.put(path, headers=admin, json={'name': 'Restore'}).status_code == 404
    assert c.get('/api/auth/me', headers=owner).status_code == 401
    assert c.get('/api/auth/me', headers=other).status_code == 200
    assert c.get('/api/me/favorites', headers=member).json() == []
    assert c.get('/api/catalog', headers=member).json()['total'] == 0
    assert len(c.get('/api/me/history', headers=member).json()) == 1
    assert c.get('/api/workspace/stats', headers=admin).json()['total_uses'] == 1
    assert [p['id'] for p in c.get('/api/admin/partners', headers=admin).json()] == [ids['other_partner']]
    assert [p['id'] for p in c.get('/api/workspace/options', headers=admin).json()['partners']] == [ids['other_partner']]
    assert [r['id'] for r in c.get('/api/workspace/resources', headers=admin).json()] == [kept['id']]
    assert [r['id'] for r in c.get('/api/admin/moderation', headers=admin).json()] == [kept['revision']['id']]
    assert c.post('/api/admin/moderation/'+pending['revision']['id'], headers=admin,
                  json={'decision': 'approve'}).status_code == 409
    assert c.get('/api/admin/accounts?q=owner', headers=admin).json()['total'] == 0
    assert c.post('/api/admin/accounts', headers=admin, json=dict(
        name='Новый', username='owner', role='partner', partner_id=ids['partner'])).status_code == 404
    assert c.post('/api/admin/accounts', headers=admin, json=dict(
        name='Новый', username='owner', role='partner', partner_id=ids['other_partner'])).status_code == 201
    with factory() as db:
        rows = db.scalars(select(Resource).where(Resource.partner_id == ids['partner'])).all()
        assert len(rows) == 3 and all(r.deleted and not r.enabled and not r.qr_hash for r in rows)
