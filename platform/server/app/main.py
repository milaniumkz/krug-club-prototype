import json
from functools import lru_cache
from typing import Literal
import io
import math
import os
import re
import secrets
import uuid
from urllib.parse import urlsplit
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError, TimeoutError as PoolTimeout
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from . import dashboard, cooperation
from . import schemas as S
from . import session_events, catalog_cache, catalog_db
from .member_import import read_members, template_bytes
from .middleware import Protection
from .catalog_db import get_catalog_db
from sqlalchemy.ext.asyncio import AsyncSession
from .notifications import offer_approved, moderation_reviewed, partner_blocked, announce_partner
from .db import PushDevice, Notification
from starlette.concurrency import run_in_threadpool
from .db import (Audit, Favorite, LoginAttempt, Organization, Partner, PartnerBlock, Resource,
                 Revision, Session, Ticket, User, Visit, get_db, now)
from .security import (COOKIE, DUMMY_HASH, PRODUCTION, admin, current_user, digest,
                       hash_password, issue_session, manager, member, new_password,
                       ready_user, user_json, verify_password, portal_role)

from .app_config import router as config_router, client_version_guard, read_settings, feature_enabled, require_feature

app = FastAPI(title='QMET+ API', version='1.0.0', dependencies=[Depends(client_version_guard)],
              docs_url=None if PRODUCTION else '/api/docs', redoc_url=None,
              openapi_url='/api/openapi.json')
app.include_router(config_router)
app.add_event_handler('startup', session_events.start)
app.add_event_handler('shutdown', session_events.stop)
app.add_event_handler('shutdown', catalog_db.stop)
if PRODUCTION and (not os.getenv('DATABASE_URL', '').startswith('postgresql') or not os.getenv('PUBLIC_ORIGIN', '').startswith('https://')):
    raise RuntimeError('Production requires PostgreSQL DATABASE_URL and HTTPS PUBLIC_ORIGIN')
UPLOADS = Path(os.getenv('UPLOAD_DIR', './uploads')).resolve()
UPLOADS.mkdir(parents=True, exist_ok=True)
WEB = Path(os.getenv('WEB_DIR', str(Path(__file__).resolve().parents[2] / 'web')))
ORIGIN = os.getenv('PUBLIC_ORIGIN', 'http://localhost:8000').rstrip('/')
TILE_URL = os.getenv('MAP_TILE_URL') or 'https://a.tile.openstreetmap.fr/osmfr/{z}/{x}/{y}.png'
TILE_ORIGIN = urlsplit(TILE_URL).scheme + '://' + urlsplit(TILE_URL).netloc.replace('{s}', '*')
if PRODUCTION and not TILE_URL.startswith('https://'):
    raise RuntimeError('Production map tiles must use HTTPS')
Image.MAX_IMAGE_PIXELS = 20_000_000
# Direct ASGI preserves streaming and avoids per-request task/stream allocation.
app.add_middleware(Protection, origin=ORIGIN, tile_origin=TILE_ORIGIN,
                   production=PRODUCTION, cookie=COOKIE)


@app.exception_handler(RequestValidationError)
async def validation_error(_request, exc):
    messages = '; '.join(e['msg'].removeprefix('Value error, ') for e in exc.errors()[:3]) if _request.url.path == '/api/admin/app-config' else 'Проверьте заполнение полей'
    # Never echo passwords, tokens or the submitted CSV/JSON back in error payloads.
    return JSONResponse(status_code=422, content={'detail': messages,
        'fields': [{'field': '.'.join(map(str, e['loc'])), 'type': e['type']} for e in exc.errors()]})


@app.exception_handler(PoolTimeout)
async def pool_busy(request, exc):
    return JSONResponse({'detail': 'Сервер занят. Повторите запрос'},
                        status_code=503, headers={'Retry-After': '2'})


@app.exception_handler(IntegrityError)
async def integrity_error(_request, _exc):
    return JSONResponse(status_code=409, content={'detail': 'Такие данные уже существуют. Обновите страницу'})


def audit(db, user, action, target, **details):
    db.add(Audit(actor_id=user.id if user else None, action=action,
                 target=str(target), detail=details))


def require(row, message='Объект не найден'):
    if row is None:
        raise HTTPException(404, message)
    return row


def scope(user, resource):
    if user.role != 'admin' and resource.partner_id != user.partner_id:
        raise HTTPException(404, 'Объект не найден')


def active_data(payload):
    if not payload:
        return False
    today = datetime.now(timezone(timedelta(hours=5))).date().isoformat()
    if payload.get('starts_on') and payload['starts_on'] > today:
        return False
    if payload.get('ends_on') and payload['ends_on'] < today:
        return False
    return True


def public_payload(data):
    return {k: v for k, v in data.items() if k != 'organization_ids'} if data else data


def resource_json(r, revision=None):
    result = dict(id=r.id, kind=r.kind, partner_id=r.partner_id, venue_id=r.venue_id,
                  data=public_payload(r.published), version=r.version, enabled=r.enabled, deleted=r.deleted)
    if revision:
        result['revision'] = revision_json(revision)
    return result


def privilege_json(resource):
    result = resource_json(resource)
    if resource.kind == 'venue':
        percent = resource.published.get('percent')
        result['kind'] = 'offer'
        result['data'] = {**result['data'], 'name': f'Клубная скидка {percent}%',
                          'name_kk': f'Клубтық жеңілдік {percent}%'}
    return result


def revision_json(r):
    return dict(id=r.id, resource_id=r.resource_id, author_id=r.author_id, data=public_payload(r.payload),
                agreement_status=('confirmed' if r.agreement.get('approved_at') else 'accepted') if r.agreement else None,
                action=r.action, base_version=r.base_version, status=r.status,
                reason=r.reason, created_at=r.created_at.isoformat()+'Z', reviewed_at=(r.reviewed_at.isoformat()+'Z') if r.reviewed_at else None)


def visit_json(v, private=False):
    data = dict(id=v.id, venue_id=v.venue_id, offer_id=v.offer_id,
                venue_name=v.venue_name, offer_name=v.offer_name, percent=v.percent,
                created_at=v.created_at.isoformat()+'Z')
    if private:
        data.update(user_id=v.user_id, organization_id=v.organization_id)
    return data


def blocked_partners(org_id):
    return select(PartnerBlock.partner_id).where(PartnerBlock.organization_id == org_id)


def shared_partners(org_id):
    return or_(Partner.fixture_org_id.is_(None), Partner.fixture_org_id == org_id)


def public_venues(db, user, venue_id=None, favorites_only=False, *, partner_id=None, include_blocked=False):
    org_id = user.organization_id
    rows = db.scalars(select(Resource).join(Partner, Partner.id == Resource.partner_id)
                      .where(Resource.kind == 'venue', Resource.published.is_not(None),
                             Resource.enabled.is_(True), Resource.deleted.is_(False),
                             Partner.active.is_(True), shared_partners(org_id),
                             *([Partner.id == partner_id] if partner_id else []),
                             *([] if include_blocked else [Resource.partner_id.not_in(blocked_partners(org_id))]),
                             *([Resource.id == venue_id] if venue_id else []),
                             *([Resource.id.in_(select(Favorite.venue_id).where(Favorite.user_id == user.id))]
                               if favorites_only else []))).all()
    return [r for r in rows if active_data(
        {k:v for k,v in r.published.items() if k not in ('starts_on','ends_on')}
        if r.published.get('percent') is not None else r.published)]


def offers_for(db, user, venue_id):
    venue = db.get(Resource, venue_id)
    if venue and venue.published and venue.published.get('percent') is not None:
        return [venue] if active_data(venue.published) else []
    return [r for r in db.scalars(select(Resource).where(
        Resource.kind == 'offer', Resource.venue_id == venue_id,
        Resource.enabled.is_(True), Resource.deleted.is_(False),
        Resource.published.is_not(None))).all() if active_data(r.published)]


@app.get('/api/health')
def health(db=Depends(get_db)):
    db.execute(text('SELECT 1'))
    return {'status': 'ok'}


@lru_cache(maxsize=2)
def localized_map_style(language):
    style = json.loads((Path(__file__).with_name('map_style.json')).read_text(encoding='utf-8'))
    for layer in style.get('layers', []):
        layout = layer.get('layout', {})
        if layer.get('type') == 'symbol' and 'text-field' in layout:
            layout['text-field'] = ['coalesce', ['get', 'name:'+language], ['get', 'name'], ['get', 'name:latin']]
    return style


@app.get('/api/map-style')
def map_style(lang: Literal['ru', 'kk'] = 'ru', db=Depends(get_db)):
    if not feature_enabled(db, 'map'):
        raise HTTPException(503, 'Карта временно недоступна')
    try:
        return localized_map_style(lang)
    except (OSError, ValueError):
        return JSONResponse({'detail': 'Карта временно недоступна. Повторите попытку'}, status_code=503)


@app.get('/api/meta')
def meta(db=Depends(get_db)):
    return {'brand': read_settings(db)[0].brand_name, 'session_days': 30,
            'tiles': TILE_URL,
            'attribution': (os.getenv('MAP_ATTRIBUTION') or '© OpenStreetMap contributors · Tiles OSM France'), 'default_center': [52.287, 76.967], 'map_style': '/api/map-style', 'languages': ['ru', 'kk']}


@app.get('/api/push-config')
def push_config(request: Request, platform: Literal['android', 'ios', 'web'] = 'android', db=Depends(get_db)):
    if not feature_enabled(db, 'push'):
        return {'enabled': False}
    # Client metadata is public; never expose the server service-account document.
    role = portal_role(request) or 'member'
    # Organization web clients share the public Firebase web registration.
    if role == 'admin' and platform == 'web':
        role = 'partner'
    if role not in ('member', 'partner'):
        return {'enabled': False}
    try:
        value = json.loads(os.getenv('FIREBASE_CLIENT_CONFIG', '{}')).get(role, {}).get(platform, {})
    except (ValueError, AttributeError):
        return {'enabled': False}
    fields = ('apiKey', 'appId', 'messagingSenderId', 'projectId', 'storageBucket', 'iosBundleId', 'authDomain', 'measurementId')
    public = {key:value[key] for key in fields if isinstance(value.get(key), str)} if isinstance(value, dict) else {}
    if not all(public.get(key) for key in fields[:4]):
        return {'enabled': False}
    result = {'enabled': True, 'options': public}
    if platform == 'web':
        vapid = os.getenv('FIREBASE_WEB_VAPID_KEY', '')
        if not re.fullmatch(r'[A-Za-z0-9_-]{87}', vapid):
            return {'enabled': False}
        result['vapidKey'] = vapid
    return result


@app.get('/api/push-config.js')
def push_worker_config(request: Request, db=Depends(get_db)):
    config = push_config(request, 'web', db)
    # importScripts requires synchronous, same-origin configuration. Values are
    # JSON-encoded client metadata only, never the service-account document.
    script = 'self.QM_FIREBASE_CONFIG=' + json.dumps(config, ensure_ascii=True) + ';'
    return Response(script, media_type='application/javascript', headers={'Cache-Control': 'no-store'})


@app.post('/api/auth/login')
def login(body: S.Login, request: Request, response: Response, db=Depends(get_db)):
    ip = request.client.host if request.client else 'unknown'
    keys = [digest('login:' + ip + ':' + body.identifier.casefold()), digest('ip:' + ip)]
    db.execute(delete(LoginAttempt).where(LoginAttempt.created_at < now() - timedelta(days=1)))
    for key, threshold in zip(keys, (8, 80)):
        count = db.scalar(select(func.count()).select_from(LoginAttempt).where(
            LoginAttempt.key == key, LoginAttempt.created_at > now() - timedelta(minutes=15)))
        if count >= threshold:
            raise HTTPException(429, 'Слишком много попыток. Повторите через 15 минут', headers={'Retry-After': '900'})
    expected_role = portal_role(request)
    if expected_role and body.portal and body.portal != expected_role:
        raise HTTPException(403, 'Откройте адрес своего кабинета')
    role = expected_role or body.portal
    query = select(User).where(or_(
        (User.role == 'member') & (User.employee_number == body.identifier),
        (User.role != 'member') & (User.username == body.identifier.casefold())))
    query = query.where(visible_accounts())
    if role == 'admin':
        query = query.where(User.role.in_(['admin', 'organization']))
    elif role:
        query = query.where(User.role == role)
    if body.organization_code:
        org = db.scalar(select(Organization).where(Organization.code == body.organization_code))
        query = query.where(User.organization_id == (org.id if org else 'unknown'))
    users = db.scalars(query).all()
    user = users[0] if len(users) == 1 else None
    correct = verify_password(user.password_hash if user else DUMMY_HASH, body.password)
    if not user or not correct or user.status != 'active':
        for key in keys:
            db.add(LoginAttempt(key=key))
        db.commit()
        raise HTTPException(401, 'Неверные данные входа или доступ закрыт. Обратитесь к ответственному лицу профсоюза')
    if user.role == 'member' and user.member_until and user.member_until < now():
        raise HTTPException(403, 'Срок членства истёк. Обратитесь в профсоюз')
    if user.organization_id and not db.get(Organization, user.organization_id).active:
        raise HTTPException(403, 'Организация отключена')
    if user.partner_id and not db.get(Partner, user.partner_id).active:
        raise HTTPException(403, 'Доступ партнёра приостановлен')
    db.execute(delete(LoginAttempt).where(LoginAttempt.key == keys[0]))
    token = issue_session(db, user, response)
    audit(db, user, 'login', user.id)
    db.commit()
    return dict(user=user_json(user), token=token)


@app.post('/api/auth/watch')
async def watch_session(request: Request, user=Depends(current_user), db=Depends(get_db)):
    auth = request.headers.get('authorization', '')
    token = auth[7:] if auth.startswith('Bearer ') else request.cookies.get(COOKIE, '')
    scopes = ['session:'+digest(token), user.id, 'org:'+str(user.organization_id), 'partner:'+str(user.partner_id)]
    db.close()
    async def recheck():
        try:
            await run_in_threadpool(current_user, request, db)
        finally:
            db.close()
    active = await session_events.watch(scopes, recheck)
    return {'active': active}


@app.get('/api/auth/me')
def me(user=Depends(current_user), db=Depends(get_db)):
    result = user_json(user)
    result['organization_name'] = db.get(Organization, user.organization_id).name if user.organization_id else None
    result['partner_name'] = db.get(Partner, user.partner_id).name if user.partner_id else None
    return result


@app.post('/api/auth/password')
def change_password(body: S.Password, response: Response, user=Depends(current_user), db=Depends(get_db)):
    if not verify_password(user.password_hash, body.old_password):
        raise HTTPException(400, 'Неверный текущий пароль')
    if body.old_password == body.new_password:
        raise HTTPException(400, 'Новый пароль должен отличаться от временного')
    session_events.publish(db, user.id)
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    db.execute(delete(Session).where(Session.user_id == user.id))
    token = issue_session(db, user, response)
    audit(db, user, 'password_changed', user.id)
    db.commit()
    return dict(user=user_json(user), token=token)


@app.post('/api/auth/logout')
def logout(response: Response, user=Depends(current_user), db=Depends(get_db)):
    session_events.publish(db, user.id)
    for device in db.scalars(select(PushDevice).where(PushDevice.user_id == user.id)):
        device.active = False
    db.execute(delete(Session).where(Session.user_id == user.id))
    response.delete_cookie(COOKIE, path='/')
    db.commit()
    return {'ok': True}


@app.get('/api/auth/sessions')
def sessions(start: date | None = None, end: date | None = None,
             user=Depends(ready_user), db=Depends(get_db)):
    query = period(select(Session).where(Session.user_id == user.id, Session.expires_at > now()),
                   Session.created_at, start, end)
    return [dict(id=s.id, created_at=s.created_at.isoformat()+'Z', expires_at=s.expires_at.isoformat()+'Z')
            for s in db.scalars(query.order_by(Session.created_at.desc()))]


@app.delete('/api/auth/sessions/{session_id}')
def revoke_session(session_id: str, user=Depends(ready_user), db=Depends(get_db)):
    session = require(db.scalar(select(Session).where(Session.user_id == user.id, Session.id == session_id)))
    session_events.publish(db, 'session:'+session.id)
    db.delete(session)
    db.commit()
    return {'ok': True}


@app.get('/api/categories')
def categories(user=Depends(member), db=Depends(get_db)):
    return sorted({r.published.get('category', '').strip() for r in public_venues(db, user)} - {''})


@app.get('/api/category-labels')
def category_labels(user=Depends(member), db=Depends(get_db)):
    return {r.published.get('category', ''): r.published['category_kk'] for r in public_venues(db, user) if r.published.get('category_kk')}


def catalog_page(q: str = '', category: str = '', favorites_only: bool = False, latitude: float | None = Query(None, ge=-90, le=90),
            longitude: float | None = Query(None, ge=-180, le=180),
            west: float | None = Query(None, ge=-180, le=180),
            south: float | None = Query(None, ge=-90, le=90),
            east: float | None = Query(None, ge=-180, le=180),
            north: float | None = Query(None, ge=-90, le=90),
            limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
            user=Depends(member), db=Depends(get_db)):
    # This endpoint has already executed member/current_user against the DB.
    # Never share personal favorites; public catalog pages are scoped by organization.
    cache_key = None
    generation = None
    if not favorites_only:
        local_day = datetime.now(timezone(timedelta(hours=5))).date().isoformat()
        cache_key = (db.get_bind(), user.organization_id, local_day, q, category,
                     latitude, longitude, west, south, east, north, limit, offset)
        cached, generation = catalog_cache.get(cache_key)
        if cached is not None:
            return Response(cached, media_type='application/json')
    rows = public_venues(db, user, favorites_only=favorites_only)
    results = []
    for r in rows:
        d = r.published
        if q.casefold() not in ' '.join(str(d.get(k, '')) for k in ('name', 'description', 'address', 'name_kk', 'description_kk', 'address_kk')).casefold():
            continue
        if category and category != d.get('category'):
            continue
        if all(v is not None for v in (west, south, east, north)):
            if r.latitude is None or not (south <= r.latitude <= north and west <= r.longitude <= east):
                continue
        result = resource_json(r)
        result['offers'] = [privilege_json(r)] if d.get('percent') is not None and active_data(d) else []
        result['distance_km'] = None
        if latitude is not None and longitude is not None and r.latitude is not None:
            lat1, lat2 = math.radians(latitude), math.radians(r.latitude)
            a = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin(math.radians(r.longitude-longitude)/2)**2
            result['distance_km'] = round(6371 * 2 * math.asin(min(1, math.sqrt(a))), 2)
        results.append(result)
    results.sort(key=lambda r: (r['distance_km'] if r['distance_km'] is not None else float('inf'), r['data']['name']))
    page = results[offset:offset+limit]
    by_id = {item['id']: item for item in page}
    if by_id:
        # One offer query per page, rather than one per venue.
        offers = db.scalars(select(Resource).where(
            Resource.kind == 'offer', Resource.venue_id.in_(by_id),
            Resource.enabled.is_(True), Resource.deleted.is_(False),
            Resource.published.is_not(None))).all()
        for offer in offers:
            if by_id[offer.venue_id]['data'].get('percent') is None and active_data(offer.published):
                by_id[offer.venue_id]['offers'].append(resource_json(offer))
    response = JSONResponse({'items': page, 'total': len(results)})
    if cache_key is not None:
        catalog_cache.put(cache_key, response.body, generation)
    return response


@app.get('/api/catalog')
async def catalog(request: Request, q: str = '', category: str = '', favorites_only: bool = False,
                  latitude: float | None = Query(None, ge=-90, le=90),
                  longitude: float | None = Query(None, ge=-180, le=180),
                  west: float | None = Query(None, ge=-180, le=180),
                  south: float | None = Query(None, ge=-90, le=90),
                  east: float | None = Query(None, ge=-180, le=180),
                  north: float | None = Query(None, ge=-90, le=90),
                  limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                  db=Depends(get_catalog_db)):
    async def run(function):
        if isinstance(db, AsyncSession):
            return await db.run_sync(function)
        return await run_in_threadpool(function, db)
    # Reuse the exact same live authorization checks as every other endpoint.
    user = await run(lambda session: current_user(request, session))
    await ready_user(user)
    await member(user)
    return await run(lambda session: catalog_page(q=q, category=category,
        favorites_only=favorites_only, latitude=latitude, longitude=longitude,
        west=west, south=south, east=east, north=north, limit=limit, offset=offset,
        user=user, db=session))


@app.get('/api/catalog/{resource_id}')
def catalog_detail(resource_id: str, user=Depends(member), db=Depends(get_db)):
    r = next(iter(public_venues(db, user, resource_id)), None)
    require(r)
    banners = db.scalars(select(Resource).where(Resource.kind == 'banner', Resource.venue_id == r.id,
        Resource.enabled.is_(True), Resource.deleted.is_(False), Resource.published.is_not(None))).all()
    banners_visible = feature_enabled(db, 'banners')
    return dict(**resource_json(r), offers=[privilege_json(o) for o in offers_for(db, user, r.id)],
        banners=[resource_json(b) for b in banners if banners_visible and active_data(b.published)])


@app.get('/api/banners')
def banners(user=Depends(member), db=Depends(get_db)):
    if not feature_enabled(db, 'banners'):
        return []
    venues = {r.id for r in public_venues(db, user)}
    return [resource_json(r) for r in db.scalars(select(Resource).where(
        Resource.kind == 'banner', Resource.enabled.is_(True), Resource.deleted.is_(False),
        Resource.published.is_not(None))).all()
        if r.venue_id in venues and active_data(r.published)]


@app.get('/api/me/favorites')
def favorites(user=Depends(member), db=Depends(get_db)):
    return list(db.scalars(select(Favorite.venue_id).join(Resource).where(
        Favorite.user_id == user.id, Resource.partner_id.not_in(blocked_partners(user.organization_id)))).all())


@app.put('/api/me/favorites/{venue_id}')
def add_favorite(venue_id: str, user=Depends(member), db=Depends(get_db)):
    if not any(r.id == venue_id for r in public_venues(db, user)):
        raise HTTPException(404, 'Заведение недоступно')
    insert = postgres_insert if db.get_bind().dialect.name == 'postgresql' else sqlite_insert
    db.execute(insert(Favorite).values(user_id=user.id, venue_id=venue_id)
               .on_conflict_do_nothing(index_elements=['user_id', 'venue_id']))
    db.commit()
    return {'ok': True}


@app.delete('/api/me/favorites/{venue_id}')
def remove_favorite(venue_id: str, user=Depends(member), db=Depends(get_db)):
    db.execute(delete(Favorite).where(Favorite.user_id == user.id, Favorite.venue_id == venue_id))
    db.commit()
    return {'ok': True}


@app.get('/api/me/history')
def history(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
            user=Depends(ready_user), db=Depends(get_db)):
    return [visit_json(v) for v in db.scalars(select(Visit).where(Visit.user_id == user.id)
                                            .order_by(Visit.created_at.desc()).offset(offset).limit(limit)).all()]


@app.post('/api/scan')
def scan(body: S.ScanIn, request: Request, user=Depends(member), db=Depends(get_db)):
    require_feature(db, 'qr', request.headers.get('accept-language', 'ru'))
    # Serialize scans and employment changes per member; PostgreSQL supplies row locks.
    user = db.scalar(select(User).where(User.id == user.id).with_for_update().execution_options(populate_existing=True))
    if user.status != 'active' or (user.member_until and user.member_until < now()):
        raise HTTPException(403, 'Членство недоступно')
    previous = db.scalar(select(Visit).where(Visit.user_id == user.id, Visit.request_id == body.request_id))
    if previous:
        return dict(**visit_json(previous), replay=True)
    match = re.fullmatch(r'QAZAQMETAL:1:([a-f0-9-]{36}):([A-Za-z0-9_-]{32,64})', body.code)
    if not match:
        raise HTTPException(400, 'Это не QR-код заведения QMET+. Ссылки не открываются')
    venue = db.scalar(select(Resource).where(Resource.id == match[1]).with_for_update(read=True))
    if not venue or venue.kind != 'venue' or not venue.qr_hash or not secrets.compare_digest(venue.qr_hash, digest(match[2])):
        raise HTTPException(404, 'QR-код неизвестен или заменён. Попросите актуальный код')
    if venue.id not in {v.id for v in public_venues(db, user, venue.id)}:
        raise HTTPException(409, 'Заведение временно недоступно')
    offers = offers_for(db, user, venue.id)
    if not offers:
        raise HTTPException(409, 'Сейчас нет доступной скидки для вашей организации')
    offer = max(offers, key=lambda o: o.published['percent'])
    last = db.scalar(select(Visit).where(Visit.user_id == user.id, Visit.venue_id == venue.id,
                                        Visit.created_at > now() - timedelta(seconds=60))
                     .order_by(Visit.created_at.desc()).limit(1))
    if last:
        return dict(**visit_json(last), replay=True)
    visit = Visit(request_id=body.request_id, user_id=user.id, organization_id=user.organization_id,
                  partner_id=venue.partner_id, venue_id=venue.id, offer_id=offer.id,
                  venue_name=venue.published['name'], offer_name=privilege_json(offer)['data']['name'],
                  percent=offer.published['percent'])
    db.add(visit)
    db.flush()
    audit(db, user, 'privilege_used', visit.id, venue_id=venue.id)
    db.commit()
    return dict(**visit_json(visit), replay=False)


@app.get('/api/workspace/resources')
def workspace_resources(kind: str = '', organization_id: str = '', user=Depends(manager), db=Depends(get_db)):
    query = (select(Resource).join(Partner).where(Partner.deleted_at.is_(None))
             .order_by(Resource.created_at.desc()))
    if user.role == 'partner':
        query = query.where(Resource.partner_id == user.partner_id)
    elif organization_id:
        query = query.where(shared_partners(organization_id), Resource.partner_id.not_in(blocked_partners(organization_id)))
    if kind:
        query = query.where(Resource.kind == kind)
    resources = db.scalars(query).all()
    if not resources:
        return []
    ranked = select(Revision.id.label('id'), func.row_number().over(
        partition_by=Revision.resource_id,
        order_by=(Revision.created_at.desc(), Revision.id.desc())).label('rank'))\
        .where(Revision.resource_id.in_([r.id for r in resources])).subquery()
    revisions = db.scalars(select(Revision).join(ranked, Revision.id == ranked.c.id)
                            .where(ranked.c.rank == 1)).all()
    latest = {r.resource_id: r for r in revisions}
    return [resource_json(r, latest.get(r.id)) for r in resources]



def validate_payload(db, resource, payload):
    if resource.kind == 'venue':
        if not payload['address'] or not payload['category']:
            raise HTTPException(422, 'Для заведения нужны адрес и категория')
        if payload.get('percent') is not None and not payload.get('terms'):
            raise HTTPException(422, 'Укажите условия скидки')
    else:
        venue = require(db.get(Resource, resource.venue_id), 'Выберите заведение')
        if venue.kind != 'venue' or venue.partner_id != resource.partner_id:
            raise HTTPException(422, 'Неверное заведение')
        if resource.kind == 'offer' and venue.published and venue.published.get('percent') is not None:
            raise HTTPException(409, 'Скидку этого заведения нужно изменять в карточке заведения')
        if resource.kind == 'offer' and (not payload['percent'] or not payload['terms']):
            raise HTTPException(422, 'Для скидки нужны процент и условия')
        if resource.kind == 'banner' and not payload['image']:
            raise HTTPException(422, 'Загрузите изображение баннера')
    if payload['image'] and not (UPLOADS / Path(payload['image']).name).is_file():
        raise HTTPException(422, 'Изображение не найдено. Загрузите заново')


@app.post('/api/workspace/agreement-preview')
def preview_agreement(body: S.AgreementPreview, user=Depends(manager), db=Depends(get_db)):
    if body.resource_id:
        resource = require(db.get(Resource, body.resource_id))
        scope(user, resource)
    else:
        resource = Resource(kind=body.kind, partner_id=user.partner_id, venue_id=body.venue_id)
    if user.role != 'partner':
        raise HTTPException(403, 'Нужен кабинет партнёра')
    payload = body.data.model_dump(mode='json')
    validate_payload(db, resource, payload)
    return cooperation.document(db, user, resource, payload, body.resource_id)


def record_consent(db, user, resource, rev):
    audit(db, user, 'partner_agreement_accepted', resource.id, revision_id=rev.id,
          version=rev.agreement['version'], accepted_at=rev.agreement['accepted_at'])


def submit_publication(db, user, resource, rev, consent, target=None):
    if user.role == 'admin':
        if consent is not None:
            raise HTTPException(403, 'Нельзя дать согласие за партнёра')
        rev.status = 'awaiting_partner'
    else:
        cooperation.accept(db, user, resource, rev, consent, target)


@app.get('/api/workspace/resources/{resource_id}/agreements')
def agreements(resource_id: str, user=Depends(manager), db=Depends(get_db)):
    resource = require(db.get(Resource, resource_id))
    scope(user, resource)
    entries = db.scalars(select(Revision).where(Revision.resource_id == resource_id,
                         Revision.agreement.is_not(None)).order_by(Revision.created_at.desc()))
    return [dict(**r.agreement, revision_id=r.id, status=r.status, reason=r.reason) for r in entries]


@app.get('/api/workspace/revisions/{revision_id}/consent')
def preview_delegated(revision_id: str, user=Depends(manager), db=Depends(get_db)):
    rev = require(db.get(Revision, revision_id))
    resource = require(db.get(Resource, rev.resource_id))
    scope(user, resource)
    if rev.status != 'awaiting_partner':
        raise HTTPException(409, 'Заявка уже рассмотрена')
    return cooperation.document(db, user, resource, rev.payload, rev.id)


@app.post('/api/workspace/revisions/{revision_id}/consent')
def consent_delegated(revision_id: str, body: S.Acceptance, user=Depends(manager), db=Depends(get_db)):
    if user.role != 'partner':
        raise HTTPException(403, 'Нужен кабинет партнёра')
    rid = require(db.scalar(select(Revision.resource_id).where(Revision.id == revision_id)))
    resource = require(db.get(Resource, rid, with_for_update=True))
    scope(user, resource)
    rev = require(db.get(Revision, revision_id, with_for_update=True))
    if rev.status != 'awaiting_partner' or resource.deleted or resource.version != rev.base_version:
        raise HTTPException(409, 'Заявка уже рассмотрена или устарела')
    if body.accepted:
        validate_payload(db, resource, rev.payload)
        cooperation.accept(db, user, resource, rev, body, rev.id)
        record_consent(db, user, resource, rev)
    else:
        rev.status = 'rejected'
        rev.reason = 'Партнёр отклонил заявку'
        rev.reviewed_at = now()
        audit(db, user, 'partner_agreement_declined', resource.id, revision_id=rev.id)
    db.commit()
    return revision_json(rev)


@app.post('/api/workspace/resources', status_code=201)
def create_resource(body: S.ResourceIn, user=Depends(manager), db=Depends(get_db)):
    partner_id = user.partner_id if user.role == 'partner' else body.partner_id
    partner = live_partner(db, partner_id)
    if not partner.active:
        raise HTTPException(409, 'Партнёр отключён')
    if body.kind == 'venue' and body.venue_id:
        raise HTTPException(422, 'Заведение не может относиться к другому заведению')
    resource = Resource(kind=body.kind, partner_id=partner_id, venue_id=body.venue_id)
    payload = body.data.model_dump(mode='json')
    validate_payload(db, resource, payload)
    db.add(resource)
    db.flush()
    revision = Revision(resource_id=resource.id, author_id=user.id, payload=payload, base_version=0)
    submit_publication(db, user, resource, revision, body.consent)
    db.add(revision)
    db.flush()
    if revision.agreement:
        record_consent(db, user, resource, revision)
    audit(db, user, 'content_submitted', resource.id, revision_id=revision.id)
    db.commit()
    return resource_json(resource, revision)


@app.post('/api/workspace/resources/{resource_id}/revisions', status_code=201)
def revise_resource(resource_id: str, body: S.RevisionIn, user=Depends(manager), db=Depends(get_db)):
    resource = require(db.scalar(select(Resource).where(Resource.id == resource_id).with_for_update()))
    scope(user, resource)
    if resource.deleted:
        raise HTTPException(409, 'Объект удалён')
    if db.scalar(select(Revision.id).where(Revision.resource_id == resource_id, Revision.status.in_(['pending', 'awaiting_partner']))):
        raise HTTPException(409, 'Предыдущие изменения ещё на модерации')
    payload = body.data.model_dump(mode='json')
    if body.action == 'publish':
        validate_payload(db, resource, payload)
    revision = Revision(resource_id=resource.id, author_id=user.id, payload=payload,
                        action=body.action, base_version=resource.version)
    if body.action == 'publish':
        submit_publication(db, user, resource, revision, body.consent, resource.id)
    db.add(revision)
    db.flush()
    if revision.agreement:
        record_consent(db, user, resource, revision)
    audit(db, user, 'content_submitted', resource.id, revision_id=revision.id, action_type=body.action)
    db.commit()
    return revision_json(revision)


@app.get('/api/admin/moderation')
def moderation(organization_id: str = '', status: str = 'pending', start: date | None = None, end: date | None = None,
               user=Depends(admin), db=Depends(get_db)):
    entries = db.execute(period(select(Revision, Resource).join(Resource, Resource.id == Revision.resource_id)
                         .join(Partner, Partner.id == Resource.partner_id)
                         .where(Revision.status == status, Partner.deleted_at.is_(None),
                                *([shared_partners(organization_id), Resource.partner_id.not_in(
                                    blocked_partners(organization_id))] if organization_id else [])),
                         Revision.created_at, start, end).order_by(Revision.created_at)).all()
    return [dict(**revision_json(revision), resource=resource_json(resource))
            for revision, resource in entries]



@app.post('/api/admin/moderation/{revision_id}')
def review(revision_id: str, body: S.ReviewIn, user=Depends(admin), db=Depends(get_db)):
    # Take locks in the same order as partner deletion.
    resource_id = require(db.scalar(select(Revision.resource_id).where(Revision.id == revision_id)))
    resource = require(db.scalar(select(Resource).where(Resource.id == resource_id).with_for_update()))
    rev = require(db.scalar(select(Revision).where(Revision.id == revision_id).with_for_update()))
    if rev.status != 'pending' or resource.version != rev.base_version:
        raise HTTPException(409, 'Изменения уже рассмотрены или версия устарела')
    if body.decision == 'reject' and not body.reason:
        raise HTTPException(422, 'Укажите причину отклонения')
    rev.reviewed_at = now()
    previous = dict(resource.published) if resource.published else None
    if body.decision == 'approve':
        if rev.action == 'delete':
            resource.deleted = True
            resource.qr_hash = None
        else:
            cooperation.confirm(db, resource, rev, user)
            audit(db, user, 'cooperation_confirmed', resource.id, revision_id=rev.id,
                  version=rev.agreement['version'], approved_at=rev.agreement['approved_at'])
            validate_payload(db, resource, rev.payload)
            if resource.venue_id:
                parent = db.get(Resource, resource.venue_id)
                if not parent.published or parent.deleted:
                    raise HTTPException(409, 'Сначала одобрите заведение')
            resource.published = rev.payload
            resource.latitude = rev.payload.get('latitude')
            resource.longitude = rev.payload.get('longitude')
        resource.version += 1
        if rev.action == 'publish':
            offer_approved(db, resource, previous)
        rev.status = 'approved'
    else:
        rev.status = 'rejected'
    rev.reason = body.reason
    rev.moderator_id = user.id
    moderation_reviewed(db, resource, rev)
    session_events.publish(db, 'catalog')
    audit(db, user, 'moderation_' + rev.status, resource.id, revision_id=rev.id, reason=body.reason)
    db.commit()
    return revision_json(rev)


@app.post('/api/admin/resources/{resource_id}/visibility')
def visibility(resource_id: str, body: S.ToggleIn, user=Depends(admin), db=Depends(get_db)):
    resource = require(db.scalar(select(Resource).where(
        Resource.id == resource_id, Resource.deleted.is_(False)).with_for_update()))
    resource.enabled = body.enabled
    session_events.publish(db, 'catalog')
    audit(db, user, 'visibility_changed', resource_id, enabled=body.enabled, reason=body.reason)
    db.commit()
    return resource_json(resource)


@app.post('/api/workspace/resources/{resource_id}/qr')
def rotate_qr(resource_id: str, user=Depends(manager), db=Depends(get_db)):
    resource = require(db.scalar(select(Resource).where(Resource.id == resource_id).with_for_update()))
    scope(user, resource)
    if resource.kind != 'venue' or not resource.published or resource.deleted or not resource.enabled:
        raise HTTPException(409, 'QR можно выдать только опубликованному заведению')
    token = secrets.token_urlsafe(32)
    resource.qr_hash = digest(token)
    audit(db, user, 'qr_rotated', resource.id)
    db.commit()
    return {'code': f'QAZAQMETAL:1:{resource.id}:{token}',
            'warning': 'Сохраните или распечатайте код. Повторная выдача отменяет предыдущий'}


async def save_image(file: UploadFile, *, avatar=False):
    data = await file.read(8 * 1024 * 1024 + 1)
    if len(data) > 8 * 1024 * 1024:
        raise HTTPException(413, 'Изображение не больше 8 МБ')
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in ('JPEG', 'PNG', 'WEBP'):
                raise ValueError()
            image.load()
            image = ImageOps.exif_transpose(image).convert('RGB')
            image.thumbnail((640, 640) if avatar else (2400, 2400))
            name = uuid.uuid4().hex + '.webp'
            image.save(UPLOADS / name, 'WEBP', quality=85)
    except (UnidentifiedImageError, ValueError, OSError, Image.DecompressionBombError):
        raise HTTPException(422, 'Нужен корректный JPEG, PNG или WebP') from None
    return {'path': '/media/' + name}


@app.post('/api/media', status_code=201)
async def upload(file: UploadFile = File(...), user=Depends(manager)):
    return await save_image(file)


@app.post('/api/me/avatar', status_code=201)
async def set_avatar(file: UploadFile = File(...), user=Depends(ready_user), db=Depends(get_db)):
    result = await save_image(file, avatar=True)
    user.avatar_path = result['path']
    audit(db, user, 'profile_photo_updated', user.id)
    db.commit()
    return user_json(user)


@app.delete('/api/me/avatar')
def delete_avatar(user=Depends(ready_user), db=Depends(get_db)):
    user.avatar_path = None
    audit(db, user, 'profile_photo_removed', user.id)
    db.commit()
    return user_json(user)


@app.get('/media/{name}')
def media(name: str, user=Depends(ready_user)):
    if not re.fullmatch(r'[a-f0-9]{32}\.webp', name):
        raise HTTPException(404)
    path = UPLOADS / name
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type='image/webp', headers={'Cache-Control': 'private, max-age=3600'})


@app.get('/api/workspace/stats')
def stats(start: date | None = None, end: date | None = None, venue_id: str = '',
          organization_id: str = '', partner_id: str = '', user=Depends(manager), db=Depends(get_db)):
    if start and end and end < start:
        raise HTTPException(422, 'Дата окончания раньше начала')
    query = select(Visit)
    if user.role == 'partner':
        query = query.where(Visit.partner_id == user.partner_id)
    if user.role == 'admin':
        query = dashboard.club_visits(query)
    if partner_id and user.role == 'admin':
        query = query.where(Visit.partner_id == partner_id)
    if venue_id:
        query = query.where(Visit.venue_id == venue_id)
    if organization_id and user.role == 'admin':
        query = query.where(Visit.organization_id == organization_id)
    if start:
        query = query.where(Visit.created_at >= datetime.combine(start, time.min) - timedelta(hours=5))
    if end:
        query = query.where(Visit.created_at < datetime.combine(end + timedelta(days=1), time.min) - timedelta(hours=5))
    total, unique = db.execute(query.with_only_columns(
        func.count(Visit.id), func.count(func.distinct(Visit.user_id)))).one()
    venues = [dict(venue_id=venue_id, name=name, uses=uses)
              for venue_id, name, uses in db.execute(query.with_only_columns(
                  Visit.venue_id, func.max(Visit.venue_name), func.count(Visit.id))
                  .group_by(Visit.venue_id)).all()]
    local_day = (func.date(Visit.created_at, '+5 hours') if db.get_bind().dialect.name == 'sqlite'
                 else func.date(Visit.created_at + text("INTERVAL '5 hours'")))
    days = {str(day): count for day, count in db.execute(query.with_only_columns(
        local_day, func.count(Visit.id)).group_by(local_day)).all()}
    visits = db.scalars(query.order_by(Visit.created_at.desc()).limit(500)).all()
    extra = {}
    if user.role == 'admin':
        options = db.execute(select(Resource.id, Resource.partner_id, Resource.published['name'].as_string())
                             .join(Partner).where(Resource.kind == 'venue', *dashboard.real_partners())
                             .order_by(Resource.created_at.desc()))
        extra = dict(summary=dashboard.summary(db),
                     venue_options=[dict(id=i, partner_id=p, name=n) for i, p, n in options if n],
                     top_orgs=dashboard.leaders(db, query, Organization, Visit.organization_id),
                     top_partners=dashboard.leaders(db, query, Partner, Visit.partner_id))
    return {**extra, 'total_uses': total, 'unique_members': unique,
            'venues': venues, 'days': days,
            'operations': [visit_json(v, private=user.role == 'admin') for v in visits]}



def visible_accounts():
    archived = select(Organization.id).where(Organization.deleted_at.is_not(None))
    removed = select(Partner.id).where(Partner.deleted_at.is_not(None))
    return (or_(User.organization_id.is_(None), User.organization_id.not_in(archived)) &
            or_(User.partner_id.is_(None), User.partner_id.not_in(removed)))


def live_org(db, org_id):
    return require(db.scalar(select(Organization).where(
        Organization.id == org_id, Organization.deleted_at.is_(None)).with_for_update()),
        'Организация не найдена')


def provision_org(db, org, actor):
    # Keep the login unpredictable because the initial password is shared.
    login = 'org-' + secrets.token_hex(12)
    account = User(role='organization', name=org.name, organization_id=org.id,
                   username=login, password_hash=hash_password(new_password()), must_change_password=True)
    db.add(account)
    db.flush()
    audit(db, actor, 'account_created', account.id, role=account.role)
    return login


@app.get('/api/organization/directory')
def directory(partners_only: bool = False, user=Depends(ready_user), db=Depends(get_db)):
    if user.role != 'organization' or not user.organization_id:
        raise HTTPException(403, 'Нужен доступ организации')
    employees = [] if partners_only else db.scalars(select(User).where(User.role == 'member',
                           User.organization_id == user.organization_id).order_by(User.name))
    query = select(Partner).where(Partner.active.is_(True), shared_partners(user.organization_id)).order_by(Partner.name)
    partners = db.scalars(query)
    if partners_only:
        blocked = dict(db.execute(select(PartnerBlock.partner_id, PartnerBlock.reason).where(
            PartnerBlock.organization_id == user.organization_id)).all())
        return dict(partners=[dict(id=p.id, name=p.name, city=p.city, blocked=p.id in blocked,
                                   reason=blocked.get(p.id)) for p in partners])
    return dict(employees=[dict(name=u.name, number=u.employee_number, status=u.status) for u in employees],
                partners=[dict(name=p.name) for p in partners])


def partner_profile(p):
    return dict(id=p.id, name=p.name, active=p.active, city=p.city, contacts=p.contacts, description=p.description)


@app.get('/api/organization/partners/{partner_id}')
def organization_partner(partner_id: str, user=Depends(ready_user), db=Depends(get_db)):
    organization_manager(user)
    partner = require(db.scalar(select(Partner).where(Partner.id == partner_id, Partner.active.is_(True),
                      shared_partners(user.organization_id))), 'Партнёр больше недоступен')
    block = db.get(PartnerBlock, (user.organization_id, partner_id))
    venues = public_venues(db, user, partner_id=partner_id, include_blocked=True)
    result = []
    for venue in venues:
        data = dict(venue.published)
        data.pop('organization_ids', None)
        data['offers'] = [dict(name=o.published.get('name'), percent=o.published.get('percent'),
                               terms=o.published.get('terms'), starts_on=o.published.get('starts_on'),
                               ends_on=o.published.get('ends_on')) for o in offers_for(db, user, venue.id)]
        result.append(data)
    return dict(**partner_profile(partner), blocked=bool(block), reason=block.reason if block else None, venues=result)


@app.put('/api/organization/partners/{partner_id}/block')
def set_partner_block(partner_id: str, body: S.PartnerBlockIn, user=Depends(ready_user), db=Depends(get_db)):
    organization_manager(user)
    org_id = user.organization_id
    org = live_org(db, org_id)
    current = db.get(PartnerBlock, (org_id, partner_id))
    if body.blocked and not current:
        require(db.scalar(select(Partner.id).where(Partner.id == partner_id, Partner.active.is_(True),
                shared_partners(org_id))), 'Партнёр недоступен этой организации')
        block = PartnerBlock(organization_id=org_id, partner_id=partner_id, reason=body.reason,
                             event_key='partner_blocked:' + str(uuid.uuid4()))
        db.add(block)
        partner_blocked(db, block, org)
    elif not body.blocked and current:
        db.delete(current)
    else:
        return {'blocked': body.blocked}
    audit(db, user, 'partner_blocked_local' if body.blocked else 'partner_unblocked_local',
          partner_id, organization_id=org_id, reason=body.reason if body.blocked else None)
    session_events.publish(db, 'catalog')
    db.commit()
    return {'blocked': body.blocked}


@app.get('/api/admin/organizations')
def organizations(user=Depends(admin), db=Depends(get_db)):
    logins = dict(db.execute(select(User.organization_id, User.username).where(
        User.role == 'organization')).all())
    counts = dict(db.execute(select(User.organization_id, func.count()).where(
        User.role == 'member', User.status != 'dismissed').group_by(User.organization_id)).all())
    return [dict(id=r.id, code=r.code, name=r.name, active=r.active, login=logins.get(r.id),
                 employee_count=counts.get(r.id, 0))
            for r in db.scalars(select(Organization).where(
                Organization.deleted_at.is_(None)).order_by(Organization.name))]


@app.post('/api/admin/organizations/{org_id}/access')
def grant_org_access(org_id: str, user=Depends(admin), db=Depends(get_db)):
    org = live_org(db, org_id)
    if db.scalar(select(User.id).where(User.organization_id == org_id, User.role == 'organization')):
        raise HTTPException(409, 'Логин уже создан')
    login = provision_org(db, org, user)
    db.commit()
    return dict(login=login, temporary_password=new_password())


@app.delete('/api/admin/organizations/{org_id}')
def remove_org(org_id: str, user=Depends(admin), db=Depends(get_db)):
    org = live_org(db, org_id)
    org.active = False
    org.deleted_at = now()
    org.code = str(uuid.uuid4())
    ids = select(User.id).where(User.organization_id == org_id)
    db.execute(delete(Session).where(Session.user_id.in_(ids)))
    db.query(PushDevice).filter(PushDevice.user_id.in_(ids)).update({'active': False})
    session_events.publish(db, 'org:'+org_id)
    session_events.publish(db, 'catalog')
    audit(db, user, 'organization_deleted', org_id)
    db.commit()
    return {'ok': True}


@app.post('/api/admin/organizations', status_code=201)
def add_org(body: S.OrganizationIn, user=Depends(admin), db=Depends(get_db)):
    r = Organization(**body.model_dump())
    db.add(r)
    db.flush()
    login = provision_org(db, r, user)
    audit(db, user, 'organization_created', r.id)
    db.commit()
    return dict(id=r.id, code=r.code, name=r.name, active=r.active, login=login, temporary_password=new_password())


@app.put('/api/admin/organizations/{org_id}')
def edit_org(org_id: str, body: S.OrganizationIn, user=Depends(admin), db=Depends(get_db)):
    r = live_org(db, org_id)
    db.query(User).filter(User.organization_id == org_id, User.role == 'organization').update({'name': body.name})
    for k, value in body.model_dump().items():
        setattr(r, k, value)
    if not body.active:
        session_events.publish(db, 'org:'+org_id)
    session_events.publish(db, 'catalog')
    audit(db, user, 'organization_updated', org_id, active=body.active)
    db.commit()
    return {'ok': True}


def live_partner(db, partner_id):
    return require(db.scalar(select(Partner).where(
        Partner.id == partner_id, Partner.deleted_at.is_(None)).with_for_update()),
        'Партнёр не найден')


@app.delete('/api/admin/partners/{partner_id}')
def remove_partner(partner_id: str, user=Depends(admin), db=Depends(get_db)):
    partner = live_partner(db, partner_id)
    partner.active = False
    partner.deleted_at = now()
    resources = select(Resource.id).where(Resource.partner_id == partner_id)
    accounts = select(User.id).where(User.partner_id == partner_id)

    # Retain foreign keys for prior visits and audit records.
    db.execute(update(Resource).where(Resource.partner_id == partner_id).values(
        deleted=True, enabled=False, qr_hash=None, version=Resource.version + 1))
    db.execute(update(Revision).where(Revision.resource_id.in_(resources),
               Revision.status.in_(['pending', 'awaiting_partner'])).values(status='rejected', reason='Партнёр удалён',
               moderator_id=user.id, reviewed_at=partner.deleted_at))
    db.execute(delete(Favorite).where(Favorite.venue_id.in_(resources)))
    db.execute(delete(Session).where(Session.user_id.in_(accounts)))
    db.execute(update(PushDevice).where(PushDevice.user_id.in_(accounts)).values(active=False))
    db.execute(update(User).where(User.partner_id == partner_id, User.role == 'partner').values(
        username=None, status='blocked', status_reason='Партнёр удалён'))
    session_events.publish(db, 'partner:'+partner_id)
    session_events.publish(db, 'catalog')
    audit(db, user, 'partner_deleted', partner_id, name=partner.name)
    db.commit()
    return {'ok': True}


@app.get('/api/admin/partners')
def partners(organization_id: str = '', user=Depends(admin), db=Depends(get_db)):
    query = select(Partner).where(Partner.deleted_at.is_(None))
    blocked = set()
    if organization_id:
        org = require(db.get(Organization, organization_id))
        blocked = set(db.scalars(blocked_partners(organization_id)))
        query = query.where(shared_partners(org.id), Partner.active.is_(True))
    venues = dict(db.execute(select(Resource.partner_id, func.count()).where(
        Resource.kind == 'venue', Resource.deleted.is_(False)).group_by(Resource.partner_id)).all())
    accounts = set(db.scalars(select(User.partner_id).where(User.role == 'partner', User.status == 'active')))
    return [dict(**partner_profile(r), blocked=r.id in blocked,
                 venue_count=venues.get(r.id, 0), has_access=r.id in accounts)
            for r in db.scalars(query.order_by(Partner.name))]


@app.post('/api/admin/partners', status_code=201)
def add_partner(body: S.PartnerIn, user=Depends(admin), db=Depends(get_db)):
    r = Partner(**body.model_dump())
    db.add(r)
    db.flush()
    announce_partner(db, r)
    audit(db, user, 'partner_created', r.id)
    db.commit()
    return partner_profile(r)


@app.put('/api/admin/partners/{partner_id}')
def edit_partner(partner_id: str, body: S.PartnerIn, user=Depends(admin), db=Depends(get_db)):
    r = live_partner(db, partner_id)
    was_active = r.active
    r.name, r.active = body.name, body.active
    for field in ('city', 'description', 'contacts'):
        if field in body.model_fields_set:
            setattr(r, field, getattr(body, field))
    if r.active and not was_active:
        announce_partner(db, r)
    if not body.active:
        session_events.publish(db, 'partner:'+partner_id)
    session_events.publish(db, 'catalog')
    audit(db, user, 'partner_updated', partner_id, active=body.active)
    db.commit()
    return {'ok': True}


def create_account(db, body, actor):
    if body.organization_id:
        live_org(db, body.organization_id)
    if body.partner_id:
        live_partner(db, body.partner_id)
    password = new_password()
    values = body.model_dump()
    values['username'] = values['username'].casefold() if values['username'] else None
    if values['member_until']:
        values['member_until'] = datetime.combine(values['member_until'], time.max) - timedelta(hours=5)
    account = User(**values, password_hash=hash_password(password), must_change_password=True)
    db.add(account)
    db.flush()
    audit(db, actor, 'account_created', account.id, role=account.role)
    return account, password


def matches(q, *columns):
    return or_(*(col.icontains(q.strip(), autoescape=True) for col in columns))


def period(query, column, start, end):
    if start and end and start > end:
        raise HTTPException(422, 'Дата окончания раньше начала')
    if start:
        query = query.where(column >= datetime.combine(start, time.min) - timedelta(hours=5))
    if end:
        query = query.where(column <= datetime.combine(end, time.max) - timedelta(hours=5))
    return query


@app.get('/api/admin/filter-options')
def filter_options(user=Depends(admin), db=Depends(get_db)):
    orgs = db.execute(select(Organization.id, Organization.name, Organization.code).where(
        Organization.deleted_at.is_(None)).order_by(Organization.name))
    partners = db.execute(select(Partner.id, Partner.name).where(
        Partner.deleted_at.is_(None)).order_by(Partner.name))
    return dict(organization_id={i: f'{name} · {code}' for i, name, code in orgs},
                partner_id=dict(partners.all()),
                action=list(db.scalars(select(Audit.action).distinct().order_by(Audit.action))))


def organization_manager(user=Depends(ready_user)):
    if user.role != 'organization' or not user.organization_id:
        raise HTTPException(403, 'Нужен доступ организации')


def managed_accounts(user):
    query = select(User).where(visible_accounts())
    if user.role == 'organization':
        query = query.where(User.organization_id == user.organization_id, User.role == 'member')
    return query


account_routes = APIRouter()


@account_routes.get('')
def accounts(q: str = '', organization_id: str = '', status: str = '',
             role: str = '', partner_id: str = '', password: str = '', membership: str = '',
             start: date | None = None, end: date | None = None, sort: str = '',
             limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
             user=Depends(ready_user), db=Depends(get_db)):
    query = period(managed_accounts(user), User.created_at, start, end)
    if q:
        query = query.where(matches(q, User.name, User.employee_number, User.phone, User.username))
    if role:
        query = query.where(User.role == role)
    if partner_id:
        query = query.where(User.partner_id == partner_id)
    if password:
        query = query.where(User.must_change_password.is_(password == 'temporary'))
    if membership:
        query = query.where(User.role == 'member')
        if membership == 'expired':
            query = query.where(User.member_until < now())
        elif membership == 'unlimited':
            query = query.where(User.member_until.is_(None))
        else:
            query = query.where(User.member_until >= now())
    if organization_id:
        query = query.where(User.organization_id == organization_id)
    if status:
        query = query.where(User.status == status)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    order = {'name': User.name, 'number': User.employee_number, 'oldest': User.created_at}
    page = query.order_by(order.get(sort, User.created_at.desc()), User.id).offset(offset).limit(limit)
    records = db.execute(page.add_columns(Organization.name, Partner.name)
                         .outerjoin(Organization, Organization.id == User.organization_id)
                         .outerjoin(Partner, Partner.id == User.partner_id))
    return {'items': [dict(user_json(u), username=u.username, organization_name=org, partner_name=partner)
                      for u, org, partner in records], 'total': total}


@account_routes.post('', status_code=201)
def add_account(body: S.AccountIn, user=Depends(ready_user), db=Depends(get_db)):
    if user.role == 'organization' and (body.organization_id != user.organization_id or
            body.role != 'member' or body.partner_id or body.username):
        raise HTTPException(403, 'Можно добавлять только сотрудников своей организации')
    account, password = create_account(db, body, user)
    db.commit()
    return {'user': user_json(account), 'temporary_password': password}


@account_routes.get('/import-template')
def import_template(user=Depends(ready_user)):
    return Response(template_bytes(), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition': 'attachment; filename="QMETplus_employees.xlsx"'})


@account_routes.post('/import')
def import_accounts(organization_id: str, file: UploadFile = File(...),
                    user=Depends(ready_user), db=Depends(get_db)):
    if user.role == 'organization' and organization_id != user.organization_id:
        raise HTTPException(403, 'Импорт доступен только для своей организации')
    raw = file.file.read(8 * 1024 * 1024 + 1)
    if len(raw) > 8 * 1024 * 1024:
        raise HTTPException(413, 'Файл не больше 8 МБ')
    try:
        rows = read_members(raw, file.filename)
    except ValueError as exc:
        raise HTTPException(422, str(exc)[:1000]) from None
    live_org(db, organization_id)
    seen = set(db.scalars(select(User.employee_number).where(User.organization_id == organization_id)))
    credentials = []
    password = new_password()
    # Only the public bootstrap password is common to this batch.
    # Personal passwords are independently salted on mandatory first change.
    initial_hash = hash_password(password)
    for row in rows:
        number = row.get('employee_number', '')
        if number and number in seen:
            continue
        if 'name' not in row:
            if not row.get('last') or not row.get('first'):
                raise HTTPException(422, f"Заполните фамилию и имя в строке {row['_line']}")
            row['name'] = ' '.join(row.get(k, '') for k in ('last', 'first', 'middle')).strip()
        try:
            account = S.AccountIn(name=row['name'], employee_number=number,
                                  phone=row.get('phone') or None, organization_id=organization_id)
        except ValueError:
            raise HTTPException(422, f"Проверьте данные в строке {row['_line']}") from None
        seen.add(number)
        person = User(**account.model_dump(), id=str(uuid.uuid4()), password_hash=initial_hash,
                      must_change_password=True)
        db.add(person)
        audit(db, user, 'account_created', person.id, role=person.role)
        credentials.append({'employee_number': number, 'temporary_password': password})
        if len(credentials) % 500 == 0:
            db.flush()
    db.commit()
    return {'count': len(credentials), 'skipped': len(rows) - len(credentials), 'credentials': credentials}


@account_routes.post('/{account_id}/status')
def account_status(account_id: str, body: S.StatusIn, user=Depends(ready_user), db=Depends(get_db)):
    person = require(db.scalar(managed_accounts(user).where(User.id == account_id).with_for_update()))
    if person.id == user.id:
        raise HTTPException(409, 'Нельзя закрыть собственный доступ')
    if body.status == 'dismissed' and person.role != 'member':
        raise HTTPException(422, 'Увольнение относится к участникам')
    session_events.publish(db, person.id)
    if body.status != 'active':
        for device in db.scalars(select(PushDevice).where(PushDevice.user_id == person.id)):
            device.active = False
    person.status, person.status_reason = body.status, body.reason
    db.execute(delete(Session).where(Session.user_id == person.id))
    audit(db, user, 'account_status_changed', person.id, status=body.status, reason=body.reason)
    db.commit()
    return user_json(person)


@account_routes.post('/{account_id}/reset-password')
def reset_password(account_id: str, user=Depends(ready_user), db=Depends(get_db)):
    person = require(db.scalar(managed_accounts(user).where(User.id == account_id).with_for_update()))
    if person.id == user.id:
        raise HTTPException(409, 'Свой пароль меняйте в профиле')
    session_events.publish(db, person.id)
    password = new_password()
    person.password_hash, person.must_change_password = hash_password(password), True
    db.execute(delete(Session).where(Session.user_id == person.id))
    audit(db, user, 'password_reset', person.id)
    db.commit()
    return {'temporary_password': password}


app.include_router(account_routes, prefix='/api/admin/accounts', dependencies=[Depends(admin)])
app.include_router(account_routes, prefix='/api/organization/accounts', dependencies=[Depends(organization_manager)])


@app.get('/api/tickets')
def tickets(q: str = '', status: str = '', organization_id: str = '', role: str = '',
            start: date | None = None, end: date | None = None,
            offset: int = Query(0, ge=0), limit: int = Query(500, ge=1, le=500),
            user=Depends(ready_user), db=Depends(get_db)):
    query = period(select(Ticket, User).join(User), Ticket.created_at, start, end)
    if status:
        query = query.where(Ticket.status == status)
    if q:
        query = query.where(matches(q, Ticket.subject, Ticket.message, Ticket.reply, User.name))
    if organization_id:
        query = query.where(User.organization_id == organization_id)
    if role:
        query = query.where(User.role == role)
    query = query.order_by(Ticket.created_at.desc(), Ticket.id).offset(offset).limit(limit)
    if user.role != 'admin':
        query = query.where(Ticket.user_id == user.id)
    return [dict(id=t.id, author=u.name, role=u.role, subject=t.subject, message=t.message, reply=t.reply,
                 status=t.status, created_at=t.created_at.isoformat()+'Z') for t, u in db.execute(query)]


@app.post('/api/tickets', status_code=201)
def add_ticket(body: S.TicketIn, user=Depends(ready_user), db=Depends(get_db)):
    ticket = Ticket(user_id=user.id, **body.model_dump())
    db.add(ticket)
    db.flush()
    audit(db, user, 'ticket_created', ticket.id)
    db.commit()
    return {'id': ticket.id}


@app.post('/api/admin/tickets/{ticket_id}')
def reply(ticket_id: str, body: S.ReplyIn, user=Depends(admin), db=Depends(get_db)):
    ticket = require(db.get(Ticket, ticket_id))
    ticket.status, ticket.reply = body.status, body.reply
    audit(db, user, 'ticket_replied', ticket.id, status=body.status)
    db.commit()
    return {'ok': True}


@app.get('/api/admin/audit')
def audit_log(limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
              q: str = '', action: str = '', role: str = '', organization_id: str = '',
              start: date | None = None, end: date | None = None, user=Depends(admin), db=Depends(get_db)):
    query = period(select(Audit, User.name).outerjoin(User), Audit.created_at, start, end)
    if q:
        query = query.where(matches(q, Audit.target, Audit.action, User.name, User.username, Audit.actor_id))
    if role:
        query = query.where(User.role == role)
    if action:
        query = query.where(Audit.action == action)
    if organization_id:
        query = query.where(User.organization_id == organization_id)
    query = query.order_by(Audit.created_at.desc(), Audit.id).offset(offset).limit(limit)
    return [dict(id=a.id, actor_id=a.actor_id, actor=name, action=a.action, target=a.target,
                 detail=a.detail, created_at=a.created_at.isoformat()+'Z')
            for a, name in db.execute(query)]


@app.get('/api/workspace/options')
def workspace_options(user=Depends(manager), db=Depends(get_db)):
    partners = select(Partner).where(Partner.active.is_(True))
    if user.role == 'partner':
        partners = partners.where(Partner.id == user.partner_id)
    return {'partners': [dict(id=p.id, name=p.name) for p in db.scalars(partners).all()],
            'organizations': [] if user.role == 'partner' else [dict(id=o.id, name=o.name) for o in db.scalars(select(Organization).where(Organization.active.is_(True))).all()]}





@app.post('/api/me/push-devices', status_code=201)
def register_push_device(body: S.PushDeviceIn, user=Depends(ready_user), db=Depends(get_db)):
    hashed = digest(body.token)
    device = db.scalar(select(PushDevice).where(PushDevice.token_hash == hashed).with_for_update())
    if device is None:
        device = PushDevice(user_id=user.id, token_hash=hashed, token=body.token, platform=body.platform, language=body.language)
        db.add(device)
    else:
        device.user_id, device.platform, device.language, device.active = user.id, body.platform, body.language, True
    db.commit()
    return {'id': device.id}


@app.delete('/api/me/push-devices/{device_id}')
def unregister_push_device(device_id: str, user=Depends(ready_user), db=Depends(get_db)):
    device = require(db.scalar(select(PushDevice).where(PushDevice.id == device_id, PushDevice.user_id == user.id)))
    device.active = False
    db.commit()
    return {'ok': True}


@app.get('/api/me/notifications')
def notifications(q: str = '', kind: str = '', read: bool | None = None,
                  start: date | None = None, end: date | None = None,
                  offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=100), user=Depends(ready_user), db=Depends(get_db)):
    query = select(Notification).where(Notification.user_id == user.id, Notification.created_at <= now())
    if user.role == 'member':
        query = query.where(Notification.venue_id.not_in(select(Resource.id).where(
            Resource.partner_id.in_(blocked_partners(user.organization_id)))))
    query = period(query, Notification.created_at, start, end)
    if q:
        query = query.where(matches(q, Notification.title, Notification.body, Notification.title_kk, Notification.body_kk))
    if kind:
        query = query.where(Notification.kind == kind)
    if read is not None:
        query = query.where(Notification.read_at.is_not(None) if read else Notification.read_at.is_(None))
    query = query.order_by(Notification.created_at.desc(), Notification.id).offset(offset).limit(limit)
    return [dict(id=n.id, venue_id=n.venue_id, partner_id=n.partner_id, kind=n.kind, title=n.title, title_kk=n.title_kk,
        body=n.body, body_kk=n.body_kk, read=n.read_at is not None, created_at=n.created_at.isoformat()+'Z') for n in db.scalars(query)]


@app.post('/api/me/notifications/{notification_id}/read')
def read_notification(notification_id: str, user=Depends(ready_user), db=Depends(get_db)):
    notification = require(db.scalar(select(Notification).where(Notification.id == notification_id, Notification.user_id == user.id)))
    notification.read_at = now()
    db.commit()
    return {'ok': True, 'kind': notification.kind, 'partner_id': notification.partner_id}


if WEB.is_dir():
    app.mount('/', StaticFiles(directory=WEB, html=True), name='web')
