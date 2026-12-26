"""Create snapshots server-side. A client may confirm only the precise version it viewed."""
import hashlib
import json
from pathlib import Path

from fastapi import HTTPException
from .app_config import read_settings
from .db import Partner, Resource, now

TEXT = Path(__file__).with_name('cooperation.txt').read_text(encoding='utf-8').strip()
EDITION = '1.0'


def document(db, user, resource, payload, target=None):
    if user.role != 'partner' or user.partner_id != resource.partner_id:
        raise HTTPException(403, 'Подтвердить условия может только партнёр')
    partner = db.get(Partner, resource.partner_id)
    parent = db.get(Resource, resource.venue_id) if resource.venue_id else None
    if resource.venue_id and (not parent or parent.partner_id != user.partner_id or parent.deleted):
        raise HTTPException(409, 'Заведение недоступно')
    settings, _ = read_settings(db)
    snapshot = dict(target=target, edition=EDITION, text=TEXT, terms=settings.terms_ru, terms_kk=settings.terms_kk,
                    company=partner.name, partner_id=partner.id, representative=user.name, user_id=user.id,
                    kind=resource.kind, venue_id=resource.venue_id,
                    venue=(parent.published or {}).get('name', '') if parent else '',
                    data=payload)
    raw = json.dumps(snapshot, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return dict(**snapshot, version=hashlib.sha256(raw.encode()).hexdigest())


def accept(db, user, resource, revision, consent, target=None):
    if not consent or not consent.accepted:
        raise HTTPException(422, 'Подтвердите соглашение и условия приложения перед отправкой')
    doc = document(db, user, resource, revision.payload, target)
    if consent.version != doc['version']:
        raise HTTPException(409, 'Условия или заявка изменились. Откройте соглашение заново')
    revision.agreement = dict(**doc, accepted_at=now().isoformat()+'Z')
    revision.status = 'pending'


def confirm(db, resource, revision, user):
    doc = revision.agreement
    if not doc or not doc.get('accepted_at') or doc['partner_id'] != resource.partner_id:
        raise HTTPException(409, 'Сначала требуется согласие партнёра')
    if doc['user_id'] == user.id or doc['data'] != revision.payload:
        raise HTTPException(409, 'Необходимо повторное согласование заявки')
    partner = db.get(Partner, resource.partner_id)
    settings, _ = read_settings(db)
    if (not partner.active or partner.name != doc['company'] or TEXT != doc['text']
            or settings.terms_ru != doc['terms'] or settings.terms_kk != doc['terms_kk']):
        raise HTTPException(409, 'Условия изменились. Отклоните заявку для повторного согласования')
    revision.agreement = dict(**doc, admin_id=user.id, admin_name=user.name,
                              approved_at=revision.reviewed_at.isoformat()+'Z')
