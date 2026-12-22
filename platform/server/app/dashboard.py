"""Admin-only club totals, independent of the operation filters."""
import uuid
from datetime import datetime, timedelta
from sqlalchemy import func, or_, select, text
from .db import Audit, Organization, Partner, PartnerBlock, Resource, Revision, Ticket, User, Visit, now


def review_id(label):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, 'qmet-store-review-2026/' + label))


def real_members():
    return User.id.not_in(select(Audit.target).where(Audit.action == 'demo_member_created')), \
        User.id != review_id('member-user')


def real_partners():
    return Partner.fixture_org_id.is_(None), Partner.id != review_id('partner'), Partner.id.not_in(
        select(Resource.partner_id).join(Audit, Audit.target == Resource.id)
        .where(Audit.action == 'demo_resource_approved'))


def club_visits(query):
    return query.where(Visit.partner_id.in_(select(Partner.id).where(*real_partners())),
                       Visit.user_id.in_(select(User.id).where(*real_members())),
                       Visit.organization_id != review_id('org'))


def leaders(db, query, model, column):
    count = func.count(Visit.id)
    result = query.with_only_columns(model.name, count).select_from(Visit).join(model, model.id == column)
    return [dict(name=name, uses=uses) for name, uses in db.execute(
        result.group_by(model.id, model.name).order_by(count.desc(), model.name, model.id).limit(5))]


def summary(db):
    moment = now()
    today = (moment + timedelta(hours=5)).date().isoformat()
    orgs = (Organization.deleted_at.is_(None), Organization.id != review_id('org'))
    partners = (Partner.deleted_at.is_(None), *real_partners())
    members = select(User).join(Organization).where(*orgs, User.role == 'member', *real_members())
    present = User.status != 'dismissed'
    valid = or_(User.member_until.is_(None), User.member_until >= moment)
    access = (User.status == 'active') & Organization.active & valid

    def counts(query, **rules):
        return dict(db.execute(query.with_only_columns(*[
            func.count().filter(rule).label(key) for key, rule in rules.items()
        ], maintain_column_froms=True)).one()._mapping)

    result = counts(select(Organization).where(*orgs), organizations=True, org_active=Organization.active,
                    org_login=Organization.id.in_(select(User.organization_id).where(User.role == 'organization')))
    result.update(counts(select(Partner).where(*partners), partners=True, partner_active=Partner.active,
                         partner_login=Partner.id.in_(select(User.partner_id).where(
                             User.role == 'partner', User.status == 'active'))))
    result.update(counts(members, members=present, accessible=access, blocked=User.status == 'blocked',
                         dismissed=~present, expired=present & ~valid,
                         temporary=present & User.must_change_password,
                         new_month=present & (User.created_at >= moment - timedelta(days=30))))
    count = func.count(User.id)
    ranking = members.where(present).with_only_columns(Organization.name, count).select_from(User)
    result['largest'] = [dict(name=name, members=number) for name, number in db.execute(
        ranking.group_by(Organization.id, Organization.name).order_by(count.desc(), Organization.name).limit(5))]
    resources = select(Resource).join(Partner).where(*partners, Resource.deleted.is_(False))
    visible = Resource.enabled & Partner.active & Resource.published['name'].as_string().is_not(None)
    venue = Resource.kind == 'venue'
    result.update(counts(resources, venues=venue, published=venue & visible,
                         banners=Resource.kind == 'banner', enabled_banners=(Resource.kind == 'banner') & visible))
    result['moderation'] = db.scalar(select(func.count(Revision.id)).join(Resource).join(Partner)
                                     .where(*partners, Resource.deleted.is_(False), Revision.status == 'pending'))
    result['restrictions'] = db.scalar(select(func.count(PartnerBlock.partner_id)).join(Partner).join_from(
        PartnerBlock, Organization).where(*partners, *orgs))
    result.update(counts(select(Ticket).join(User).where(*real_members(), User.id != review_id('partner-user')),
                         tickets=Ticket.status != 'closed', closed=Ticket.status == 'closed'))
    result['today'] = today
    midnight = datetime.fromisoformat(today) - timedelta(hours=5)
    recent = club_visits(select(Visit)).where(Visit.created_at >= midnight - timedelta(days=29),
                                              Visit.created_at <= moment)
    local_day = (func.date(Visit.created_at, '+5 hours') if db.get_bind().dialect.name == 'sqlite'
                 else func.date(Visit.created_at + text("INTERVAL '5 hours'")))
    result['trend'] = {str(day): uses for day, uses in db.execute(
        recent.with_only_columns(local_day, func.count(Visit.id)).group_by(local_day))}
    result['unique_month'] = db.scalar(recent.with_only_columns(func.count(func.distinct(Visit.user_id))))
    return result
