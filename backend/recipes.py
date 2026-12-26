"""Versioned non-secret plans. Publishing never changes another user's endpoint."""

import time
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import Float, Text, or_, select
from sqlalchemy.orm import Mapped
from sqlalchemy.orm import mapped_column as col

from . import accounts, policy, studio
from .store import Base, Settings, seal, uid, unseal


class Recipe(Base):
    __tablename__ = "metra_review_recipes"
    id: Mapped[str] = col(primary_key=True, default=uid)
    tenant: Mapped[str] = col(index=True)
    owner: Mapped[str] = col(index=True)
    audience: Mapped[str]
    created: Mapped[float] = col(Float, default=time.time)
    payload: Mapped[str] = col(Text)


class Save(BaseModel):
    audience: Literal["草稿", "机构审核员", "全机构"]
    plan: studio.Personal


PRIVATE = {"url", "key", "hasKey", "provider"}


def export(d):
    return d.model_dump(exclude=PRIVATE)


def check(d):
    try:
        return policy.validate(studio.current(d))
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


def merge(c, plan):
    if "stages" in plan and (
        not isinstance(plan["stages"], dict)
        or plan["stages"].keys() != studio.initial().keys()
    ):
        raise HTTPException(409, "历史方案仅供查看")
    if plan.keys() - export(studio.Personal()).keys():
        raise HTTPException(422, "方案包含不支持的字段或服务凭据")
    try:
        d = studio.Personal.model_validate({**studio.load(c).model_dump(), **plan})
    except ValueError:
        raise HTTPException(422, "导入方案不完整或字段无效") from None
    return studio.pack(check(d), c.key)


def access(who):
    if who["role"] not in ("admin", "reviewer", "member"):
        raise HTTPException(403, "无个人方案权限")


def save(s, who, d, audience):
    access(who)
    if audience in ("机构审核员", "全机构") and who["role"] != "admin":
        raise HTTPException(403, "只有管理员可以发布机构方案")
    row = Recipe(
        tenant=who["tenant"],
        owner=who["id"],
        audience=audience,
        payload=seal(
            Settings(
                runtime=dict(export(d if audience in ("发布前", "切换前") else check(d)), contract="V5.1")
            )
        ),
    )
    s.add(row)
    s.flush()
    accounts.note(s, who, "审查方案 · " + audience, row.id)
    return row.id


def visible(s, who):
    public = ["全机构"]
    if who["role"] in ("admin", "reviewer"):
        public.append("机构审核员")
    rows = s.scalars(
        select(Recipe)
        .where(
            Recipe.tenant == who["tenant"],
            Recipe.audience != "机构容量策略",
            or_(Recipe.owner == who["id"], Recipe.audience.in_(public)),
        )
        .order_by(Recipe.created.desc())
    )
    versions = []
    for r in rows:
        data = unseal(r.payload).runtime
        legacy = data.get("contract") != "V5.1" or data.get("stages", {}).keys() != studio.initial().keys()
        if legacy:
            plan = {"profileName": data.get("profileName", "历史方案")}
        else:
            plan = export(studio.Personal.model_validate(studio.saved_fields({k:v for k,v in data.items() if k!="contract"})))
        versions.append(
            {
                "id": r.id,
                "created": r.created,
                "audience": r.audience,
                "plan": plan,
                "legacy": legacy,
            }
        )
    return versions


def preview(d):
    from .v5_contract import PROMPTS, parameters
    from .v5_transport import packet

    d = check(d)
    c = studio.compile_plan(
        studio.pack(d, ""), studio.Options(limits=d.limits, generalOnly=d.generalOnly)
    )
    out = {}
    for stage in c.runtime["stages"]:
        role = stage["role"]
        body, ip = packet(stage, {}, {}, {})
        out[role] = {
            "parameters": parameters(stage),
            "capabilitySource": stage["capabilitySource"],
            "system": body["messages"][0]["content"],
            "base": PROMPTS[role],
            "schema": body["response_format"]["json_schema"]["schema"],
            "protocol": "",
            "tokens": ip,
            "stage": stage,
            "items": [],
        }
    return {
        "stages": out,
        "tools": policy.V4_TOOLS,
        "skills": policy.V4_SKILLS,
        "defaults": export(studio.Personal()),
    }
