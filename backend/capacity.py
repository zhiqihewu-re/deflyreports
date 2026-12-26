"""Organization capacity guidance. Never modify the caller's authorization."""

from fastapi import HTTPException
from pydantic import Field
from sqlalchemy import select

from . import accounts, recipes, studio
from .store import Settings, seal, unseal


class Tier(studio.Strict):
    enabled: bool = True
    tokens: int = Field(ge=1)
    requests: int = Field(ge=1)
    seconds: int = Field(ge=1)


class Policy(studio.Strict):
    images: Tier = Tier(tokens=900000, requests=18, seconds=1100)
    large: Tier = Tier(tokens=1800000, requests=24, seconds=1500)


NAMES = {"images": "带图卷", "large": "超大卷"}
AUDIENCE = "机构容量策略"


def current(s, who):
    payload = s.scalar(
        select(recipes.Recipe.payload)
        .where(
            recipes.Recipe.tenant == who["tenant"], recipes.Recipe.audience == AUDIENCE
        )
        .order_by(recipes.Recipe.created.desc())
        .limit(1)
    )
    if not payload:
        return Policy()
    return Policy.model_validate(
        {
            name: {k: v for k, v in tier.items() if k in Tier.model_fields}
            for name, tier in unseal(payload).runtime.items()
            if name in Policy.model_fields
        }
    )


def publish(s, who, policy):
    if who["role"] != "admin":
        raise HTTPException(403, "仅机构管理员可管理审查容量")
    row = recipes.Recipe(
        tenant=who["tenant"],
        owner=who["id"],
        audience=AUDIENCE,
        payload=seal(Settings(runtime=policy.model_dump())),
    )
    s.add(row)
    s.flush()
    accounts.note(s, who, "更新审查容量", row.id)
    return policy


def fit(c, info, pages):
    base = studio.estimate(c, info, pages)
    rt = c.runtime
    metrics = ("requests", "tokens", "seconds")
    if (
        rt.get("autoSize")
        and not base["exceeds"]
        and any(base[k] > rt["limits"][k] for k in metrics)
    ):
        policy = Policy.model_validate(rt.get("capacityPolicy", {}))
        for key in ("images", "large"):
            tier = getattr(policy, key)
            if tier.enabled and all(base[k] <= getattr(tier, k) for k in metrics):
                base["warnings"].append(f"可参考机构{NAMES[key]}容量，未变更授权")
                break
    return base
