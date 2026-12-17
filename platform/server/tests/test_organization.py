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
        'partners': [dict(name='Тестовый партнёр А')]}
    assert c.delete(base+'/'+org['id'], headers=admin).status_code == 200
    assert c.get(path).status_code == 401
    assert c.get('/api/admin/accounts?q=0002', headers=admin).json()['total'] == 0
    assert [o['id'] for o in c.get(base, headers=admin).json()] == [ids['org']]
    assert c.post(base+'/'+org['id']+'/access', headers=admin).status_code == 404
    assert c.post(base+'/'+ids['org']+'/access', headers=admin).json()['login']
    assert c.post(base+'/'+ids['org']+'/access', headers=admin).status_code == 409
