import os
import hmac
import hashlib
"""Company service credentials and registered routes to Defly organizations."""

import re
import secrets

from argon2.exceptions import VerificationError
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import ForeignKey, String, UniqueConstraint, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column as col

from .. import accounts
from ..store import Base, db, uid
from .access import digest


class Client(Base):
    __tablename__ = "defly_integration_clients"
    id: Mapped[str] = col(String(32), primary_key=True, default=uid)
    name: Mapped[str] = col(String(100), unique=True)
    key_hash: Mapped[str] = col(String(64), unique=True)
    password_hash: Mapped[str] = col(default="")
    enabled: Mapped[bool] = col(default=True)


class Tenant(Base):
    __tablename__ = "defly_integration_tenants"
    __table_args__ = (UniqueConstraint("client", "external_id"),)
    id: Mapped[str] = col(String(32), primary_key=True, default=uid)
    client: Mapped[str] = col(ForeignKey(Client.id), index=True)
    external_id: Mapped[str] = col(String(128))
    organization: Mapped[str] = col(ForeignKey(accounts.Org.id), index=True)
    enabled: Mapped[bool] = col(default=True)
    review: Mapped[bool] = col(default=False)


# Reserved binding for a single company service account; invalid as an external tenant ID.
COMPANY_ROUTE = "@company"
HEADERS = ("tenantid", "x-tenant-id", "tenant-id", "tenant_id")
TENANT_ID = r"[A-Za-z0-9_.-]{1,128}"


def selector(headers, form=()):
    values = {value.strip() for name in HEADERS for value in headers.getlist(name) if value.strip()}
    values.update(value.strip() for value in form if value.strip())
    if len(values) > 1 or any(not re.fullmatch(TENANT_ID, value) for value in values):
        raise PermissionError("租户标识冲突或无效")
    return next(iter(values), "")


class Directory:
    @staticmethod
    def principal(client):
        with Session(db) as s:
            row = s.get(Client, client)
            return bool(row and row.enabled)

    @staticmethod
    def key(value):
        with Session(db) as s:
            pinned = os.getenv("INTEGRATION_API_KEY", "").strip()
            if pinned and hmac.compare_digest(value, hashlib.sha256(pinned.encode()).hexdigest()):
                tenant_name = os.getenv("INTEGRATION_CLIENT_NAME", "").strip()
                if tenant_name:
                    return s.scalar(select(Client.id).where(Client.name == tenant_name, Client.enabled))
                return None  # A static credential requires one explicit client binding.
            return s.scalar(select(Client.id).where(Client.key_hash == value, Client.enabled))

    @staticmethod
    def login(request, name, password):
        accounts.attempt(request, "integration:" + name)
        with Session(db) as s:
            row = s.scalar(select(Client).where(Client.name == name, Client.enabled))
            try:
                return row.id if row and row.password_hash and accounts.ph.verify(row.password_hash, password) else None
            except VerificationError:
                return None

    @staticmethod
    def scope(client, external_id="", binding=None):
        with Session(db) as s:
            query = (
                select(Tenant).join(Client, Tenant.client == Client.id)
                .join(accounts.Org, Tenant.organization == accounts.Org.id)
                .where(Tenant.client == client, Client.enabled, Tenant.enabled, accounts.Org.enabled)
            )
            if external_id:
                # Only an explicitly provisioned company route accepts arbitrary routing tags.
                if external_id in (".","..") or not re.fullmatch(TENANT_ID, external_id):
                    raise PermissionError("Invalid tenant routing tag")
                query = query.where(Tenant.external_id.in_((external_id, COMPANY_ROUTE)))
            if binding:
                query = query.where(Tenant.id == binding)
            rows = list(s.scalars(query.limit(2)))
            if len(rows) != 1:
                raise PermissionError("请选择已授权租户")
            row = rows[0]
            external = external_id if row.external_id == COMPANY_ROUTE else row.external_id
            scope = dict(id=row.id, external=external, organization=row.organization, review=row.review)
            if row.external_id == COMPANY_ROUTE:
                scope["company"] = s.get(Client, client).name
            return scope


router = APIRouter(prefix="/api/admin/integration")


def operator(req):
    who = accounts.admin(req)
    accounts.check(who.get("platform"), "仅平台管理员可管理跨机构接入")
    return who


class NewClient(BaseModel):
    name: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,100}$")
    password: str | None = Field(None, min_length=12, max_length=128)


class Binding(BaseModel):
    external_id: str = Field(pattern="^" + TENANT_ID + "$")
    organization: str = Field(min_length=1, max_length=90)
    enabled: bool = True
    review: bool = True


class ClientState(BaseModel):
    enabled: bool


@router.get("/clients")
def clients(req: Request):
    operator(req)
    with Session(db) as s:
        return [dict(id=row.id, name=row.name, enabled=row.enabled, tenants=[
            dict(binding_id=item.id, external_id=item.external_id, organization=item.organization, enabled=item.enabled, review=item.review)
            for item in s.scalars(select(Tenant).where(Tenant.client == row.id).order_by(Tenant.external_id))
        ]) for row in s.scalars(select(Client).order_by(Client.name))]


@router.post("/clients", status_code=201)
def create(data: NewClient, req: Request):
    who = operator(req)
    key = secrets.token_urlsafe(32)
    with Session(db) as s, s.begin():
        # Serialize provisioning by the platform organization, including duplicate-name checks.
        s.get(accounts.Org, "local", with_for_update=True)
        if s.scalar(select(Client.id).where(Client.name == data.name)):
            raise HTTPException(409, "接入应用已存在")
        row = Client(name=data.name, key_hash=digest(key), password_hash=accounts.ph.hash(data.password) if data.password else "")
        s.add(row)
        s.flush()
        accounts.note(s, who, "建立公司接入应用", row.id)
        return {"id": row.id, "api_key": key}


@router.put("/clients/{client}/tenants")
def bind(client: str, data: Binding, req: Request):
    who = operator(req)
    with Session(db) as s, s.begin():
        if not s.get(Client, client, with_for_update=True) or not s.get(accounts.Org, data.organization, with_for_update=True):
            raise HTTPException(404, "应用或机构不存在")
        if s.scalar(select(Tenant.id).where(Tenant.client == client, Tenant.external_id == COMPANY_ROUTE)):
            raise HTTPException(409, "Company accounts use one institution; TenantId is supplied per task.")
        row = s.scalar(select(Tenant).where(Tenant.client == client, Tenant.external_id == data.external_id))
        if row and row.organization != data.organization:
            raise HTTPException(409, "既有租户归属不可重绑")
        occupied = s.scalar(select(Tenant.id).where(
            Tenant.organization == data.organization,
            (Tenant.client != client) | (Tenant.external_id != data.external_id),
        ).limit(1))
        if occupied:
            raise HTTPException(409, "该机构已绑定另一 SaaS 租户")
        if not row:
            row = Tenant(client=client, external_id=data.external_id, organization=data.organization)
            s.add(row)
        row.enabled, row.review = data.enabled, data.review
        try:
            s.flush()
        except IntegrityError as exc:
            raise HTTPException(409, "该租户或机构已存在绑定") from exc
        accounts.note(s, dict(who, tenant=row.organization), "更新集成租户授权", row.id)
        return {"id": row.id}


@router.put("/clients/{client}")
def set_state(client: str, data: ClientState, req: Request):
    who = operator(req)
    with Session(db) as s, s.begin():
        row = s.get(Client, client, with_for_update=True)
        if not row:
            raise HTTPException(404, "接入应用不存在")
        row.enabled = data.enabled
        accounts.note(s, who, "启停公司接入应用", row.id)
    return {"enabled": data.enabled}


@router.post("/clients/{client}/rotate")
def rotate(client: str, req: Request):
    who = operator(req)
    key = secrets.token_urlsafe(32)
    with Session(db) as s, s.begin():
        row = s.get(Client, client, with_for_update=True)
        if not row:
            raise HTTPException(404, "接入应用不存在")
        row.key_hash = digest(key)
        accounts.note(s, who, "轮换公司接入密钥", row.id)
    return {"api_key": key}
