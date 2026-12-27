"""One validated personal plan shared by preview and dispatch."""

from decimal import ROUND_CEILING, Decimal
from math import ceil
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .agents import Settings, bailian, chat_endpoint

MODEL_ID = r"^[A-Za-z0-9_][A-Za-z0-9_.:/@+~-]{0,119}"

FLOW = "single-review"


class Strict(BaseModel):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, str_strip_whitespace=True
    )


class Limits(Strict):
    requests: int = Field(9, ge=1)
    tokens: int = Field(180000, ge=1)
    cost: float = Field(1, gt=0)
    seconds: int = Field(480, ge=1)


Capability = Literal["configured", "supported", "unsupported", "unknown"]


class Stage(Strict):
    jsonMode: Capability = "configured"
    imageJson: Capability = "configured"
    thinkingJson: Capability = "configured"
    imagePatch: int = Field(32, ge=8, le=128)
    inputPrice: float = Field(0, ge=0, le=10000)
    outputPrice: float = Field(0, ge=0, le=20000)
    model: str = Field("", max_length=120)
    contextWindow: int = Field(128000, gt=0)
    maxCompletion: int = Field(16384, gt=0)
    contextManual: bool = False
    completionManual: bool = False
    vision: bool = True
    thinking: bool = False
    reasoning: int = Field(0, ge=0)
    output: int = Field(4096, gt=0)
    outputLimit: int | None = Field(None, gt=0)
    timeout: int = Field(120, gt=0)


def initial():
    from .v4_contract import MODEL

    PLAN = {
        "通用": (1536, 180, 4096),
        "框架": (0, 180, 8192),
        "技术": (2048, 300, 12288),
        "核心": (0, 240, 12288),
        "结论": (1536, 180, 4096),
        "分级": (0, 180, 4096),
    }

    return {
        role: Stage(
            model=MODEL,
            thinking=bool(t),
            reasoning=t,
            timeout=timeout,
            output=out,
        )
        for role, (t, timeout, out) in PLAN.items()
    }


class Personal(Strict):
    profileName: str = "个人方案"
    url: str = Field("", max_length=360)
    key: str = Field("", max_length=1000)
    hasKey: bool = False
    provider: Literal["auto", "generic", "qwen"] = "auto"
    confirmedModel: str = Field("", max_length=120)
    model: str = Field(
        "qwen3.8-flash", pattern=MODEL_ID + "$", max_length=120, min_length=1
    )
    inputPrice: float = Field(0.7, gt=0, le=10000)
    outputPrice: float = Field(2.8, gt=0, le=20000)
    generalOnly: bool = False
    limits: Limits = Limits()
    stages: dict[str, Stage] = Field(default_factory=initial)

    @model_validator(mode="after")
    def complete(self):
        if self.stages.keys() != initial().keys():
            raise ValueError("阶段不完整，请重新加载方案")
        return self


class Options(Strict):
    execution: Literal["parallel"] = "parallel"
    autoSize: bool = False
    temporary: dict | None = None
    preset: Literal["standard", "general"] = "standard"
    generalOnly: bool = False
    images: bool = False  # Accepted for open tabs using the previous form.
    scope: list[str] = []
    documentRoles: list[str] = []
    limits: Limits


def saved_fields(data):
    """Project previous saved settings onto V5.1 without activating historical stages."""
    data = {k: v for k, v in data.items() if k in Personal.model_fields}
    if "limits" in data:
        data["limits"] = {
            k: v for k, v in data["limits"].items() if k in Limits.model_fields
        }
    if "stages" in data:
        if data["stages"].keys() == initial().keys():
            data["stages"] = {
                role: {k: v for k, v in stage.items() if k in Stage.model_fields}
                for role, stage in data["stages"].items()
            }
        else:
            data.pop("stages")
            data.pop("confirmedModel", None)
            data.pop("provider", None)
    return data


def stored(c):
    personal = c.runtime.get("personal", {})
    # Older V4 editors forced qwen on every saved provider.
    if (
        "confirmedModel" not in personal
        and "框架" in personal.get("stages", {})
        and personal.get("provider") == "qwen"
    ):
        personal = dict(personal, provider="auto")
    return Personal(
        url=c.url,
        model=c.model or "qwen3.8-flash",
        hasKey=bool(c.key),
        inputPrice=c.inputPrice,
        outputPrice=c.outputPrice,
        **saved_fields(personal),
    )


def current(d):
    from .v4_contract import MODEL
    from .v5_contract import TEXT_MODEL

    stages = initial()
    # The tested Beijing deployment supports both models on the same endpoint.
    host = urlsplit(d.url).hostname or ""
    mixed = auto_capacity(d) and (
        host == "dashscope.aliyuncs.com" or host.endswith(".cn-beijing.maas.aliyuncs.com")
    )
    thinking = d.provider == "qwen" or (
        d.provider == "auto" and d.model == MODEL and (not d.url or bailian(d.url))
    )
    for role, stage in stages.items():
        if mixed and role in ("结论", "分级"):
            stage.model = TEXT_MODEL
            # Conservative peak rates for estimates, independent of the primary model.
            stage.inputPrice, stage.outputPrice = 2, 8
        else:
            stage.model = d.model
        if not thinking:
            stage.thinking = False
            stage.reasoning = 0
        if role in d.stages and "框架" in d.stages:
            for field in (
                "contextWindow",
                "contextManual",
                "completionManual",
                "maxCompletion",
                "outputLimit",
                "imagePatch",
                "jsonMode",
                "imageJson",
                "thinkingJson",
                "vision",
            ):
                setattr(stage, field, getattr(d.stages[role], field))
        if d.model != MODEL:
            if d.confirmedModel != d.model:
                stage.vision = False
                stage.jsonMode = stage.imageJson = stage.thinkingJson = "unknown"
            for field in ("jsonMode", "imageJson", "thinkingJson"):
                if getattr(stage, field) == "configured":
                    setattr(stage, field, "unknown")
    return d.model_copy(update={"stages": stages})


def load(c):
    return current(stored(c))


def pack(d, key):
    return Settings(
        url=d.url.rstrip("/"),
        key=key,
        model=d.model,
        inputPrice=d.inputPrice,
        outputPrice=d.outputPrice,
        runtime={
            "personal": d.model_dump(
                exclude={"url", "key", "model", "hasKey", "inputPrice", "outputPrice"}
            )
        },
    )


def capability_source(stage):
    labels = {
        "configured": "随方案配置",
        "supported": "已声明支持",
        "unsupported": "已声明不支持",
        "unknown": "未知",
    }
    protocol = "百炼" if stage["supportsThinking"] else "通用"
    statuses = ["JSON " + labels[stage["jsonMode"]]]
    if stage["vision"] and stage["role"] in (
        "通用",
        "框架",
        "技术",
        "核心",
    ):
        statuses.append("图片组合 " + labels[stage["imageJson"]])
    if stage["thinking"]:
        statuses.append(
            "思考组合 " + labels[stage["thinkingJson"]]
            if stage["supportsThinking"]
            else "不发送思考参数"
        )
    return protocol + "协议 · " + "、".join(statuses) + "，未经在线实测"


def auto_capacity(d):
    """Only the native HTTPS chat endpoint may delegate default thresholds."""
    if d.model != "qwen3.8-flash" or d.provider == "generic" or not d.url:
        return False
    try:
        u = urlsplit(chat_endpoint(d.url))
        return (
            u.scheme == "https"
            and bailian(d.url)
            and u.port in (None, 443)
            and not (u.username or u.password or u.query or u.fragment)
            and u.path == "/compatible-mode/v1/chat/completions"
        )
    except ValueError:
        return False


def capacity_check(stage, need):
    """Classify each dimension independently. No change to usage or pricing."""
    hard, alerts = [], []
    for key, metric, name in (
        ("contextWindow", "tokens", "上下文"),
        ("maxCompletion", "output", "输出（含思考）"),
    ):
        if need[metric] > stage[key]:
            if key in stage.get("capacityAdvisory", ()):
                alerts.append(f"{name}估算超过参考值 {stage[key]}，由百炼校验")
            else:
                hard.append(name)
    return hard, alerts


def compile_plan(c, opt):
    d = load(c)
    only = (
        opt.generalOnly
        or opt.preset == "general"
        or (
            not {"generalOnly", "preset"}.intersection(opt.model_fields_set)
            and d.generalOnly
        )
    )
    stages = []
    direct = auto_capacity(d)
    for role, stage in d.stages.items():
        row = dict(
            stage.model_dump(),
            role=role,
            supportsThinking=d.provider == "qwen"
            or (d.provider == "auto" and bailian(d.url)),
            engine="V5.1",
        )
        row["capacityAdvisory"] = [
            key
            for key, manual in (
                ("contextWindow", stage.contextManual),
                ("maxCompletion", stage.completionManual),
            )
            if direct and not manual and row[key] == Stage.model_fields[key].default
        ]
        row.update(
            inputPrice=stage.inputPrice or d.inputPrice,
            outputPrice=stage.outputPrice or d.outputPrice,
            capabilitySource=capability_source(row),
        )
        stages.append(row)
    c.model = d.model
    c.runtime = {
        **opt.model_dump(exclude={"temporary", "images"}),
        "engine": "V5.1",
        "execution": "parallel",
        "generalOnly": only,
        "preset": "general" if only else "standard",
        "provider": "qwen" if d.stages["通用"].thinking else "generic",
        "stages": stages,
        "profileName": d.profileName,
    }
    return c


def cost(c, i, o, stage=None):
    stage = stage or {}
    price_in = Decimal(str(stage.get("inputPrice") or c.inputPrice))
    price_out = Decimal(str(stage.get("outputPrice") or c.outputPrice))
    return (
        int(
            ((price_in * i + price_out * o) * 1000).to_integral_value(
                rounding=ROUND_CEILING
            )
        )
        / 1e9
    )


def capability_errors(stage, images):
    needed = [("jsonMode", "JSON 输出", "请声明结构化输出能力或更换模型")]
    if images:
        needed.append(
            ("imageJson", "图片与 JSON 组合", "可明确关闭该阶段读图或更换模型")
        )
    if stage["thinking"] and stage["supportsThinking"]:
        needed.append(
            ("thinkingJson", "思考与 JSON 组合", "可明确关闭该阶段思考或更换模型")
        )
    for key, label, tip in needed:
        state = stage.get(key, "configured")
        if state not in ("configured", "supported"):
            yield (
                stage["role"]
                + " "
                + label
                + (" 不支持" if state == "unsupported" else " 能力未知")
                + "，"
                + tip
            )


def image_tokens(stage, dimensions=None):
    if not dimensions:
        return 1600
    w, h = dimensions
    patch = stage.get("imagePatch", 32)
    return ceil(w / patch) * ceil(h / patch) + 16


def token_estimate(text):
    return ceil(sum(1 if ord(ch) > 127 else 0.34 for ch in text)) + 128


def input_tokens(stage, system, content, images=(), dimensions=None):
    """Count each image once per request, including retransmissions in later batches."""
    return token_estimate(system + content) + sum(
        image_tokens(stage, (dimensions or {}).get(ref)) for ref in set(images)
    )


def can_image(rt, role):
    return (
        rt.get("engine") == "V5.1"
        and role in ("通用", "框架", "技术", "核心")
        and any(s["role"] == role and s["vision"] for s in rt["stages"])
    )


RESOURCES = ("requests", "tokens", "cost", "seconds")


def estimate(c, info, pages):
    from .v5_transport import estimate as estimate_v5

    if c.runtime.get("engine") != "V5.1":
        raise ValueError("请重新提交五板块方案")
    return estimate_v5(c, info, pages)
