"""Platform account administration backed by the shared organization tables."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from . import accounts
from .store import db

router = APIRouter(prefix="/api/platform/accounts")
Role = Literal["admin", "reviewer", "member"]


def operator(req):
    who = accounts.admin(req)
    accounts.check(who.get("platform"), "仅平台管理员可管理全平台账户")
    return who


class OrganizationName(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class AccountState(BaseModel):
    enabled: bool


class AccountRole(BaseModel):
    role: Role


class NewAccount(AccountRole):
    name: str = Field(min_length=3, max_length=80)
    password: str = Field(min_length=8, max_length=512)


@router.get("")
def overview(req: Request):
    who = operator(req)
    org, member, user = accounts.Org, accounts.Member, accounts.User
    with Session(db) as s:
        rows = s.execute(
            select(org, func.count(user.id), func.count(user.id).filter(user.enabled, org.enabled))
            .outerjoin(member, and_(member.tenant == org.id, member.role.in_(accounts.roles)))
            .outerjoin(user, user.id == member.user)
            .group_by(org.id)
            .order_by(org.name, org.id)
        )
        orgs = [
            dict(id=row.id, name=row.name, enabled=row.enabled, policy=row.policy,
                 users=total, enabledUsers=enabled, canDisable=row.id != who["tenant"])
            for row, total, enabled in rows
        ]
        platform_users = [
            dict(name=row.name, enabled=row.enabled)
            for row in s.scalars(
                select(user).join(accounts.PlatformAdmin, accounts.PlatformAdmin.user == user.id).order_by(user.name)
            )
        ]
    return dict(organizations=orgs, organizationCount=len(orgs), userCount=sum(o["users"] for o in orgs),
                enabledUserCount=sum(o["enabledUsers"] for o in orgs), platformAccounts=platform_users)


@router.get("/organizations/{tenant}/users")
def users(tenant: str, req: Request, offset: int = Query(0, ge=0), q: str = Query("", max_length=80)):
    operator(req)
    member, user = accounts.Member, accounts.User
    with Session(db) as s:
        org = s.get(accounts.Org, tenant)
        if not org:
            raise HTTPException(404, "机构不存在")
        query = select(user, member).join(member, member.user == user.id).where(
            member.tenant == tenant, member.role.in_(accounts.roles)
        )
        if q.strip():
            query = query.where(func.lower(user.name).contains(q.strip().casefold(), autoescape=True))
        total = s.scalar(select(func.count()).select_from(query.subquery()))
        page_size = 50
        items = [dict(accounts.public_user(u, m), created=u.created, effectiveEnabled=u.enabled and org.enabled)
                 for u, m in s.execute(query.order_by(user.name, user.id).offset(offset).limit(page_size))]
    return dict(items=items, total=total, pageSize=page_size)


@router.post("/organizations", status_code=201)
def create_organization(data: OrganizationName, req: Request):
    return accounts.manage_account_action("org", data.model_dump(), operator(req))


@router.put("/organizations/{tenant}/name")
def rename_organization(tenant: str, data: OrganizationName, req: Request):
    return accounts.manage_account_action("org-name", dict(tenant=tenant, name=data.name), operator(req))


@router.put("/organizations/{tenant}/state")
def organization_state(tenant: str, data: AccountState, req: Request):
    return accounts.manage_account_action("org-state", dict(tenant=tenant, enabled=data.enabled), operator(req))


@router.post("/organizations/{tenant}/users", status_code=201)
def create_user(tenant: str, data: NewAccount, req: Request):
    return accounts.manage_account_action("create", dict(tenant=tenant, **data.model_dump()), operator(req))


@router.put("/organizations/{tenant}/users/{user}/role")
def change_role(tenant: str, user: str, data: AccountRole, req: Request):
    return accounts.manage_account_action("role", dict(tenant=tenant, id=user, role=data.role), operator(req))


@router.put("/organizations/{tenant}/users/{user}/state")
def user_state(tenant: str, user: str, data: AccountState, req: Request):
    return accounts.manage_account_action("user-state", dict(tenant=tenant, id=user, enabled=data.enabled), operator(req))


@router.post("/organizations/{tenant}/users/{user}/reset")
def reset_user(tenant: str, user: str, req: Request):
    return accounts.manage_account_action("reset", dict(tenant=tenant, id=user), operator(req))
