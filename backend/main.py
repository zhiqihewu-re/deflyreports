import asyncio
import time
from contextlib import asynccontextmanager
from hashlib import sha256
from pathlib import Path
from typing import Literal

import httpx
from fastapi import Depends, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import (
    accounts,
    capacity,
    delivery,
    display, business,
    intake,
    issues,
    knowledge,
    model_directory,
    recipes,
    rectify,
    standards,
    studio,
)
from .agents import compact, validate_url
from .integration import registry
from . import platform_accounts
from .calc import Formula, calculate
from .config import BGE, MIL, MINER, ROOT, env
from .jobs import dispatcher
from .migrate import upgrade
from .numeric_tools import OutlierCheck, Rounding, round_value, screen
from .store import Event, Job, OrganizationModel, PlatformModel, Settings, db, effective_model, resolve, seal, uid, unseal

# Capture once at import so an old process cannot report a later on-disk build.
BUILD_ID = sha256(
    b"".join(
        p.name.encode() + sha256(p.read_bytes()).digest()
        for p in sorted([*Path(__file__).parent.glob("*.py"), Path(__file__).with_name("v51_prompts.json")])
    )
).hexdigest()


@asynccontextmanager
async def lifecycle(app):
    await asyncio.to_thread(upgrade, db)
    with Session(db) as s, s.begin():
        accounts.setup(s)
    task = asyncio.create_task(dispatcher())
    yield
    task.cancel()


def identity(req: Request):
    return req.state.identity


def require_admin(req: Request):
    if identity(req)["role"] != "admin":
        raise HTTPException(403, "仅管理员有此权限")


app = FastAPI(
    title="Defly · 工业检测审查", lifespan=lifecycle, docs_url=None, redoc_url=None
)
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=env("METRA_HOSTS", "localhost,127.0.0.1,testserver").split(","),
)
app.include_router(accounts.router)
app.include_router(rectify.router)
app.include_router(issues.router)
app.include_router(knowledge.router)
app.include_router(registry.router)
app.include_router(platform_accounts.router)


@app.exception_handler(RequestValidationError)
async def invalid_request(req, exc):
    # Never echo submitted credentials or dossier content on validation failure.
    return JSONResponse(
        {"detail": [{"loc": x["loc"], "msg": x["msg"]} for x in exc.errors()]}, 422
    )


@app.middleware("http")
async def guard(req: Request, call_next):
    if req.url.path.startswith("/api/"):
        if req.method != "GET" and req.headers.get("X-Metra") != "1":
            return Response(status_code=403)
        if req.headers.get("origin") and req.headers["origin"].split("://")[
            -1
        ] != req.headers.get("host"):
            return Response(status_code=403)
        if not req.url.path.startswith("/api/auth/"):
            record = await asyncio.to_thread(accounts.authenticate, req)
            if not record:
                return Response(status_code=401)
            req.state.identity = record
    resp = await call_next(req)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    if req.url.path.startswith("/api"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


def session():
    with Session(db, expire_on_commit=False) as s, s.begin():
        yield s


DB = Depends(session, scope="function")
WHO = Depends(identity)


def get(s, who, id, lock=False):
    q = select(Job).where(Job.id == id, Job.tenant == who["tenant"])
    j = s.scalar(q.with_for_update() if lock else q)
    if not j or not accounts.can_view(s, who, j):
        raise HTTPException(404, "任务不存在")
    return j


@app.post("/api/compute/round")
def compute_round(spec: Rounding):
    return round_value(spec)


@app.post("/api/compute/outliers")
def compute_outliers(spec: OutlierCheck):
    return screen(spec)


@app.post("/api/compute")
def compute(f: Formula):
    try:
        return calculate(f)
    except Exception:
        raise HTTPException(422, "计算参数无效")


@app.get("/api/standards")
def search(q: str):
    try:
        return standards.search(q[:90])
    except Exception:
        raise HTTPException(503, "标准库暂不可用")


@app.get("/api/clauses")
def details(code: str, q: str = ""):
    try:
        rows = standards.lookup(code, q[:60])
    except Exception:
        raise HTTPException(503, "结构化标准查询失败")
    try:
        return dict(
            data=rows, hits=standards.retrieve(code, q[:60] or "试验方法 技术要求")
        )
    except Exception:
        return dict(data=rows, hits=[], error="语义检索暂不可用")


@app.get("/api/health")
async def health():
    async def check(url):
        try:
            async with httpx.AsyncClient(timeout=3, trust_env=False) as c:
                r = await c.get(url)
                return r.is_success
        except Exception:
            return False

    a, b, c = await asyncio.gather(
        check(MINER + "/health"),
        check(BGE + "/healthz"),
        check(MIL.replace(":19530", ":9091") + "/healthz"),
    )

    def app_db():
        with db.connect() as conn:
            return conn.scalar(select(1)) == 1

    d, e = await asyncio.gather(
        asyncio.to_thread(standards.search, ""),
        asyncio.to_thread(app_db),
        return_exceptions=True,
    )
    return {
        "标准 PostgreSQL": not isinstance(d, Exception) and bool(d),
        "BGE-M3": b,
        "Milvus": c,
        "MinerU": a,
        "任务库": e is True,
    }


@app.get("/api/jobs")
def jobs(s=DB, who=WHO, offset: int = 0):
    index = delivery.legacy_index(s, accounts.visible(who))
    return [
        dict(delivery.public_summary(j, index),businessId=display.number(j))
        for j in s.scalars(
            select(Job)
            .where(accounts.visible(who))
            .order_by(Job.created.desc())
            .offset(max(0, offset))
            .limit(200)
        )
    ]


@app.get("/api/board")
def board(
    page: str = "list",
    page_size: int = 0,
    since: float = 0,
    mode: str = "",
    q: str = "",
    state: str = "",
    category: Literal["全部", "虚假", "不实", "不规范", "其他", "未分类"] = "全部",
    offset: int = 0,
    s=DB,
    who=WHO,
):
    """Aggregate authorized reports in SQL before fetching a single page."""
    from sqlalchemy import String, case, cast, func, or_

    visible = accounts.visible(who)
    modes = sorted({v for v in s.scalars(select(Job.plan["mode"].as_string()).where(visible).distinct()) if v})
    if since>0:
        visible = visible & (Job.created >= since)
    if mode:
        visible = visible & (Job.plan["mode"].as_string()==mode)
    if q.strip():
        # Match public report identity only. Do not search hidden model payloads.
        needle=q.strip().casefold()
        matches=[]
        audit = Job.result["professionalReview"]
        identities = func.coalesce(audit["sectionOutputs"]["框架-1"]["报告总结论"], audit["reportSummaries"])
        for record in s.execute(select(Job.id,Job.created,identities).where(visible)):
            key,_,rows=record
            if needle in display.number(record).casefold():
                matches.append(key)
                continue
            if isinstance(rows,list) and any(needle in str(r.get(field,"")).casefold()
                 for r in rows if isinstance(r,dict) for field in ("报告编号","样品名称")):
                matches.append(key)
        visible = visible & or_(
            Job.id.in_(matches),
            Job.id.contains(q.strip(), autoescape=True),
            Job.name.contains(q.strip(), autoescape=True),
            cast(Job.names, String).contains(q.strip(), autoescape=True),
        )
    running = Job.state.in_(["排队中", "审查中"])
    pending = Job.state.in_(["部分完成","失败"])
    done = Job.state.in_(["已完成", "部分完成"])
    total = func.coalesce(Job.summary["count"].as_integer(), 0)
    amounts = {
        k: func.coalesce(
            Job.summary["counts"][k].as_integer(),
            0,
        )
        for k in ("虚假", "不实", "不规范", "其他")
    }

    amounts["未分类"] = func.coalesce(
        Job.summary["classificationMissing"].as_integer(), 0
    )
    index = delivery.legacy_index(s, visible)
    if index:
        totals = {
            key: delivery.classification_counts(rows)
            for key, (rows, _) in index.items()
        }
        total = case(
            {k: v["total"] for k, v in totals.items()}, value=Job.id, else_=total
        )
        for kind, expr in amounts.items():
            amounts[kind] = case(
                {
                    k: v["classificationMissing"]
                    if kind == "未分类"
                    else v["counts"][kind]
                    for k, v in totals.items()
                },
                value=Job.id,
                else_=expr,
            )

    def count_if(cond):
        return func.coalesce(func.sum(case((cond, 1), else_=0)), 0)

    cols = {
        "total": func.count(),
        "running": count_if(running),
        "pending": count_if(pending),
        "done": count_if(done),
        "issues": count_if(total > 0),
        "tokens": func.sum(Job.tokens).filter(~Job.simulated),
        "cost": func.sum(Job.money).filter(~Job.simulated),
        "models": count_if(Job.plan["model"].as_string() != "本地规则"),
        "全部": func.sum(total),
        **{k: func.sum(v) for k, v in amounts.items()},
    }
    stats = dict(
        zip(
            cols,
            s.execute(select(*cols.values()).select_from(Job).where(visible)).one(),
        )
    )
    filters = {
        "pending": pending,
        "running": running,
        "done": done,
        "issues": (total if category == "全部" else amounts[category]) > 0,
    }
    scoped = select(Job).where(visible)
    if page in filters:
        scoped = scoped.where(filters[page])
    if category!="全部" and page!="issues":
        scoped=scoped.where(amounts[category]>0)
    if state and state != "全部状态":
        scoped = scoped.where(Job.state == state)
    count = s.scalar(
        select(func.count()).select_from(scoped.with_only_columns(Job.id).subquery())
    )
    data = [
        dict(delivery.public_summary(j, index),businessId=display.number(j))
        for j in s.scalars(
            scoped.order_by(Job.created.desc(), Job.id)
            .offset(max(offset, 0))
            .limit(min(100,page_size) if page_size>0 else (8 if page == "home" else 100))
        )
    ]
    return dict(stats={k: v or 0 for k, v in stats.items()}, count=count, rows=data, modes=modes)


@app.get("/api/jobs/{id}/stream")
def stream(id: str, req: Request, who=WHO):
    with Session(db) as s:
        get(s, who, id)

    def read_tick():
        if accounts.authenticate(req) != who:
            return None
        with Session(db) as s:
            try:
                j = get(s, who, id)
            except HTTPException:
                return None
            return (j.state, j.heartbeat, j.tokens)

    async def events():
        last = -1
        while True:
            tick = await asyncio.to_thread(read_tick)
            if tick is None:
                return
            if last != tick:
                last = tick
                yield "data: " + compact(list(tick)) + "\n\n"
            if tick[0] not in ["排队中", "审查中"]:
                return
            notification=getattr(app.state,"notification",None)
            if notification is None:
                await asyncio.sleep(1)
            else:
                await notification.wait()

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )


@app.get("/api/jobs/{id}/file/{index}")
def file(id: str, index: int, s=DB, who=WHO):
    j = get(s, who, id)
    if index < 0 or index >= len(j.names):
        raise HTTPException(404)
    path = resolve(j.folder, index, j.names[index])
    if not path.is_file():
        raise HTTPException(404, "本机原件不可用；未从远端获取")

    return FileResponse(
        path, filename=j.names[index], content_disposition_type="attachment"
    )


@app.get("/api/review/config")
def config_read(s=DB, who=WHO):
    cfg, _, source = effective_model(s, who["tenant"])
    view = studio.load(cfg)
    if who["role"] != "admin":
        return view.model_copy(update={"url": "", "hasKey": False})
    return view.model_copy(update={"hasKey": False}) if source == "platform" else view


def lock_model_admin(s, who):
    if who["role"] != "admin":
        raise HTTPException(403, "仅机构管理员可设置机构模型")
    if not s.get(accounts.Org, who["tenant"], with_for_update=True):
        raise HTTPException(404, "机构不存在")


def save_organization_model(s, who, cfg):
    row = s.get(OrganizationModel, who["tenant"])
    if not row:
        row = OrganizationModel(tenant=who["tenant"])
        s.add(row)
    row.config, row.version = seal(cfg), uid()
    accounts.note(s, who, "更新机构模型", row.version)


@app.post("/api/review/models")
async def model_list(d: model_directory.Probe, s=DB, who=WHO):
    if who["role"] != "admin":
        raise HTTPException(403, "仅机构管理员可探测模型")
    row = s.get(OrganizationModel, who["tenant"])
    return await model_choices(d, unseal(row.config) if row else Settings())


async def model_choices(d, old):
    from . import v4_meter

    if v4_meter.mock_only:
        return {"status": "ok", "models": [studio.Personal().model]} if d.url.rstrip("/") == v4_meter.MOCK_URL else {"status": "invalid", "models": []}
    return await model_directory.discover(d, old)


def pack_model(d, old):
    from . import v4_meter

    d = recipes.check(d)
    if v4_meter.mock_only and d.url and (d.url.rstrip("/") != v4_meter.MOCK_URL or d.key or not d.generalOnly):
        raise HTTPException(422, "开发模拟模式只接受本地模拟模型及仅通用审查，密钥留空")
    if d.url:
        try:
            validate_url(d.url.rstrip("/"))
        except (ValueError, OSError):
            raise HTTPException(
                422, "服务地址不可用，请检查 HTTPS 地址和网络"
            ) from None
    try:
        key = model_directory.credential(d, old)
    except ValueError:
        raise HTTPException(422, "密钥格式错误") from None
    if d.url and d.hasKey and old.key and not key:
        raise HTTPException(422, "更换连接请重新输入密钥") 
    if key and (key in d.url or key in d.model or key in d.confirmedModel):
        raise HTTPException(422, "地址或模型中不能包含密钥")
    return d, studio.pack(d, key)


@app.put("/api/review/config")
def config_save(d: studio.Personal, s=DB, who=WHO):
    lock_model_admin(s, who)
    row = s.get(OrganizationModel, who["tenant"])
    old = unseal(row.config) if row else Settings()
    inherited, _, source = effective_model(s, who["tenant"])
    if source == "platform" and inherited.key and d.url.rstrip("/") == inherited.url and not d.key:
        raise HTTPException(422, "独立配置请填写机构密钥，沿用平台凭据请选择继承默认方案")
    d, cfg = pack_model(d, old)
    if cfg != old:
        if recipes.export(studio.stored(old)) != recipes.export(d):
            recipes.save(s, who, studio.stored(old), "发布前")
            recipes.save(s, who, d, "机构模型")
        save_organization_model(s, who, cfg)
    return studio.load(cfg)


@app.delete("/api/review/config")
def reset_organization_model(s=DB, who=WHO):
    lock_model_admin(s, who)
    row = s.get(OrganizationModel, who["tenant"])
    if row:
        s.delete(row)
        accounts.note(s, who, "恢复平台默认审查模型", row.version)
    return {"ok": True}


def check_platform(who):
    if who["role"] != "admin" or not who.get("platform"):
        raise HTTPException(403, "仅平台管理员可管理平台默认模型")


@app.get("/api/review/config/platform")
def platform_config_read(s=DB, who=WHO):
    check_platform(who)
    row = s.get(PlatformModel, "default")
    return studio.load(unseal(row.config) if row else Settings())


@app.post("/api/review/models/platform")
async def platform_model_list(d: model_directory.Probe, s=DB, who=WHO):
    check_platform(who)
    row = s.get(PlatformModel, "default")
    return await model_choices(d, unseal(row.config) if row else Settings())


@app.put("/api/review/config/platform")
def platform_config_save(d: studio.Personal, s=DB, who=WHO):
    check_platform(who)
    s.get(accounts.Org, "local", with_for_update=True)
    row = s.get(PlatformModel, "default")
    old = unseal(row.config) if row else Settings()
    _, cfg = pack_model(d, old)
    if cfg != old:
        if not row:
            row = PlatformModel(id="default")
            s.add(row)
        row.config, row.version = seal(cfg), uid()
        accounts.note(s, who, "更新平台默认审查模型", row.version)
    return studio.load(cfg)


@app.get("/api/review/capacity")
def capacity_read(s=DB, who=WHO):
    return capacity.current(s, who)


@app.put("/api/review/capacity")
def capacity_save(data: capacity.Policy, s=DB, who=WHO):
    return capacity.publish(s, who, data)


def prepare(options, who):
    if who.get("platform") or who.get("external"):
        raise HTTPException(403, "请使用机构人员账号提交工作台审查")
    try:
        opt = studio.Options.model_validate_json(options)
    except ValidationError:
        raise HTTPException(422, "配置不完整或额度无效") from None
    with Session(db) as s, s.begin():
        source, version, model_source = effective_model(s, who["tenant"])
        if opt.temporary is not None:
            if who["role"] != "admin":
                raise HTTPException(403, "审核默认沿用机构审查方案")
            source = recipes.merge(source, opt.temporary)
            opt.temporary = None
        cfg = studio.compile_plan(source, opt)
        cfg.runtime["modelVersion"] = version
        cfg.runtime["modelSource"] = model_source
        from .v4_meter import measuring
        require_mock_plan(cfg)
        from statistics import median
        from math import ceil
        # Only successful receipts from the same owner, contract, endpoint, model and mode.
        recent=select(Job.id).where(
            Job.tenant==who["tenant"],Job.owner_user_id==who["id"],
            Job.plan["engine"].as_string()=="V5.1",Job.state=="已完成",
            Job.plan["model"].as_string()==cfg.model,
            Job.plan["estimate"]["url"].as_string()==cfg.url,
            Job.plan["estimate"]["measurementOnly"].as_boolean()==measuring(cfg)
        ).order_by(Job.ended.desc()).limit(12)
        stage_models = {stage["role"]: stage["model"] for stage in cfg.runtime["stages"]}
        samples={}
        for usage in s.scalars(select(Event.more["usage"]).where(Event.job.in_(recent))):
            if (isinstance(usage,dict) and usage.get("reusable") and usage.get("seconds",0)>0
                    and usage.get("model") == stage_models.get(usage.get("role"))):
                samples.setdefault(usage["role"],[]).append(usage["seconds"])
        cfg.runtime["durations"]={role:ceil(median(xs)) for role,xs in samples.items()}
        if opt.autoSize:
            cfg.runtime["capacityPolicy"] = capacity.current(s, who).model_dump()
        opt.generalOnly = cfg.runtime["generalOnly"]
    return opt, cfg


def require_mock_plan(cfg):
    from . import v4_meter

    if v4_meter.mock_only and not (v4_meter.measuring(cfg) and cfg.runtime["generalOnly"]):
        raise HTTPException(409, "开发环境仅运行本地模拟模型的通用审查")


def review_job(key, name, who, opt, cfg, item, estimate, *, integration=None):
    plan = dict(
        owner=who["id"], architecture=studio.FLOW, engine="V5.1", model=cfg.model,
        modelVersion=cfg.runtime.get("modelVersion", ""),
        modelSource=cfg.runtime.get("modelSource", "organization"), estimate=estimate,
        mode="仅通用" if opt.generalOnly else "五板块选页审查" if opt.scope else "五板块审查",
        images=True, budget={"hashes": item["hashes"]},
        intakeTiming=intake.timings(item, estimate["estimateId"]),
    )
    if integration:
        plan["integration"] = integration
    return Job(
        id=key, name=(name.strip() or Path(item["names"][0]).stem)[:150],
        tenant=who["tenant"], folder=item["folder"], names=item["names"], plan=plan,
        source="integration" if integration else "workbench",
        owner_user_id=None if integration else who["id"],
        integration_binding_id=integration["binding"] if integration else None,
        simulated=bool(estimate.get("measurementOnly")),
        config=seal(cfg), result={"pages": item["pages"]},
    )


@app.post("/api/review/estimate")
def estimate(files: list[UploadFile], options: str = Form(...), who=WHO, fileList: bool = False):
    opt, c = prepare(options, who)
    with intake.uploaded(files, opt) as item:
        data = intake.preview(c, opt, item, who)
        intake.timings(item, data["estimateId"], save=True)
        if fileList:
            # Web-only receipt. The R7 estimate already binds ordered names, hashes and page manifest.
            rows = [dict(name=name, pages=0, selected=0, roles=[]) for name in item["names"]]
            selected = set(data["pages"])
            for page in item["pages"]:
                i = page["file"]
                row = rows[i]
                row["pages"] += 1
                if f"{i+1}.{page['page']}" in selected:
                    row["selected"] += 1
                    if page["role"] not in row["roles"]:
                        row["roles"].append(page["role"])
            try:
                hint=business.suggestion(c,who,data)
            except Exception:
                hint=None
            return dict(data, submissionFiles=rows,budgetSuggestion=hint)
        return data


@app.post("/api/jobs")
def submit(
    files: list[UploadFile],
    options: str = Form(...),
    name: str = Form(""),
    budgetPolicy: str = Form(""),
    estimateId: str = Form(...),
    nonce: str = Form(..., min_length=1, max_length=128),
    who=WHO,
):
    if budgetPolicy != "advisory-v1":
        raise HTTPException(409, "计费规则已变化，请刷新并重新预估")
    opt, c = prepare(options, who)
    if not c.url or not c.model:
        raise HTTPException(409, "请机构管理员先设置机构模型服务")
    key = intake.digest([who["tenant"], who["id"], nonce])[:32]

    def existing(s):
        j = s.get(Job, key)
        if not j:
            return None
        if (
            j.tenant != who["tenant"]
            or j.owner_user_id != who["id"]
            or j.plan.get("estimate", {}).get("estimateId") != estimateId
        ):
            raise HTTPException(409, "提交编号已使用")
        return dict(**j.public(), reusedPaymentSubmission=True)

    with Session(db) as s:
        if found := existing(s):
            return found
    with intake.uploaded(files, opt) as item:
        data = intake.preview(c, opt, item, who)
        if estimateId != data["estimateId"]:
            raise HTTPException(409, "原件、配置或解析结果有变化，请重新预估")
        if data.get("budgetPolicy") != budgetPolicy:
            raise HTTPException(409, "计费规则已变化，请刷新并重新预估")
        if data["exceeds"]:
            raise HTTPException(409, "请核对原图范围及模型能力后重新预估")
        j = review_job(key, name, who, opt, c, item, data)
        try:
            with Session(db) as s, s.begin():
                s.add(j)
                s.flush()
                result = j.public()
        except IntegrityError:
            with Session(db) as s:
                if found := existing(s):
                    return found
            raise
        item["keep"] = True
        return result


@app.get("/api/jobs/{id}")
def detail(id: str, s=DB, who=WHO, trace: bool = False):
    j = get(s, who, id)
    if j.plan.get("engine") == "V5.1" or ((j.result or {}).get("professionalReview") or {}).get("engine") == "V5.1":
        if not trace:
            return workbench.user_presentation(j, who)
        output = workbench.trace_presentation(j, who)
        output["events"] = [
            event.public() for event in s.scalars(select(Event).where(Event.job == id).order_by(Event.seq))
        ]
        return output
    own = j.owner_user_id == who["id"]
    professional_access = who["role"] in ("admin", "reviewer")
    runtime = unseal(j.config).runtime
    result = delivery.report_view(j)
    if "professionalReview" in result:
        private = {"toolCache", "deliveryEvidence", "modelRouting"}
        if result["professionalReview"].get("合同版本") in ("V4-E5","V4-E5.1","V4-E6","V4-E6.1","V4-E6.2","V4-E6.3","V4-E6.4","V4-D1.6") and not (professional_access and own and trace):
            private.update({"结构意见","未归属意见","classificationReply","conclusionPending"})
            result["professionalReview"]=dict(result["professionalReview"],groups=[
                {k:v for k,v in g.items() if k not in {"回执","原始回执"}}
                for g in result["professionalReview"].get("groups",[])
            ])
        if not (professional_access and own and trace):
            private.update({"conclusionReply", "sectionOutputs", "规范资料"})
        if not professional_access:
            private.update(
                {
                    "candidates",
                    "withheld",
                    "decisions",
                    "leadBatches",
                    "history",
                    "disputes",
                    "pendingDisputes",
                    "cross",
                    "classificationReply",
                }
            )
        result["professionalReview"] = {
            k: v for k, v in result["professionalReview"].items() if k not in private
        }
    public = j.public()
    if result["historicalOpinions"]:
        from .jobs import summarize

        public["summary"] = summarize(result)
    return dict(
        **public,
        result=result,
        canTrace=bool(own and professional_access),
        studio=runtime if own else {"scope": runtime.get("scope", [])},
        events=[
            {
                k: v
                for k, v in a.public().items()
                if (professional_access and own and trace)
                or k not in ("snapshot", "reviewResponse", "networkTrace")
            }
            for a in s.scalars(select(Event).where(Event.job == id).order_by(Event.seq))
        ],
    )


class Decision(BaseModel):
    state: Literal["已确认", "已驳回", "已转整改"]
    note: str = Field("", max_length=1500)
    assignee: str = ""


@app.put("/api/jobs/{id}/decisions/{idx}")
def decide(id: str, idx: int, data: Decision, s=DB, who=WHO):
    j = get(s, who, id, True)
    if who["role"] not in ("admin", "reviewer"):
        raise HTTPException(403)
    if (
        j.plan.get("engine")!="V5.1" or j.state not in ("已完成", "部分完成")
        or j.plan.get("supersededBy")
        or j.plan.get("inactiveRevision")
    ):
        raise HTTPException(409, "仅支持处理当前已交付的有效版本")
    cards = rectify.combined(s, j)
    if not 0 <= idx < len(cards):
        raise HTTPException(404)
    if data.state == "已驳回" and not data.note.strip():
        raise HTTPException(422, "请填写驳回原因")
    opinion = cards[idx]["opinionId"]
    entry = dict(**data.model_dump(), user=who["user"], at=time.time())
    if data.state == "已转整改":
        entry["responsible"] = rectify.assign(s, who, j, data.assignee)
    j.decisions = {**j.decisions, opinion: entry}
    issues.update(s, j, idx)
    s.add(
        Event(job=id, stage="问题处理", message=opinion + " " + data.state, more=entry)
    )
    return entry


@app.post("/api/jobs/{id}/cancel")
def cancel(id: str, s=DB, who=WHO):
    j = get(s, who, id, True)
    if j.owner_user_id != who["id"] and who["role"] != "admin":
        raise HTTPException(403)
    if j.plan.get("engine")!="V5.1":
        raise HTTPException(409,"历史任务只读")
    if j.state in ("排队中", "审查中"):
        j.state = "已取消"
        j.ended = time.time()
        s.add(Event(job=id, stage="停止", message="停止新增请求，在途请求等待回执"))
    return j.public()


@app.get("/api/settings")
def settings(s=DB, who=WHO):
    c, version, source = effective_model(s, who["tenant"])
    org = s.get(accounts.Org, who["tenant"])
    return {
        **who,
        "syntheticLab": env("B2_LOCAL")=="yes",
        "workspaces": ["ordinary"]
        + (["professional"] if who["role"] in ("admin", "reviewer") else [])
        + (["studio", "admin"] if who["role"] == "admin" else []),
        "organization": org.name if org else who["tenant"],
        "label": who.get("label", accounts.roles.get(who["role"], "管理员")),
        "engine": "V5.1",
        "assignees": [
            dict(id=u.id, name=u.name)
            for u in s.scalars(
                select(accounts.User)
                .join(accounts.Member, accounts.Member.user == accounts.User.id)
                .where(
                    accounts.Member.tenant == who["tenant"],
                    accounts.Member.role.in_(accounts.institution_roles),
                    accounts.User.enabled.is_(True),
                )
                .order_by(accounts.User.name)
            )
        ]
        if who["role"] in ("admin", "reviewer")
        else [],
        "config": dict(model=studio.load(c).model, configured=bool(c.url and c.model),
                       version=version, source=source, url=c.url if who["role"] == "admin" else "",
                       hasKey=bool(c.key) if who["role"] == "admin" and source == "organization" else False),
    }


@app.post("/api/review/preview")
def preview_plan(d: studio.Personal, who=WHO):
    recipes.access(who)
    return recipes.preview(d)


@app.get("/api/review/versions")
def versions(s=DB, who=WHO):
    return recipes.visible(s, who)


@app.post("/api/review/versions")
def store_version(request: recipes.Save, s=DB, who=WHO):
    return {"id": recipes.save(s, who, request.plan, request.audience)}


@app.post("/api/review/versions/{version}/revoke")
def revoke_version(version: str, s=DB, who=WHO):
    if who["role"] != "admin":
        raise HTTPException(403, "仅管理员可以撤销机构发布")
    entry = s.get(recipes.Recipe, version, with_for_update=True)
    if (
        not entry
        or entry.tenant != who["tenant"]
        or entry.audience not in ("机构审核员", "全机构")
    ):
        raise HTTPException(404, "未找到机构发布的方案")
    entry.audience = "已撤回"
    accounts.note(s, who, "撤回机构审查方案", version)
    return {"ok": True}


@app.post("/api/review/versions/{version}/apply")
def apply_version(version: str, s=DB, who=WHO):
    lock_model_admin(s, who)
    entry = next((r for r in recipes.visible(s, who) if r["id"] == version), None)
    if not entry:
        raise HTTPException(404, "版本不可见")
    row = s.get(OrganizationModel, who["tenant"])
    if not row:
        raise HTTPException(409, "请先配置本机构模型，或继续沿用平台默认方案")
    old = unseal(row.config)
    if entry["legacy"]:
        raise HTTPException(409, "历史方案仅供查看")
    recipes.save(s, who, studio.stored(old), "切换前")
    cfg = recipes.merge(old, entry["plan"])
    save_organization_model(s, who, cfg)
    return studio.load(cfg)


@app.post("/api/jobs/{id}/budget/decision")
@app.post("/api/jobs/{id}/supplement/estimate")
@app.post("/api/jobs/{id}/supplement")
@app.post("/api/jobs/{id}/revision/estimate")
@app.post("/api/jobs/{id}/revision")
def closed_job_action(id: str, who=WHO):
    raise HTTPException(409, "V5.1 已关闭追加、补审和更正复评")


@app.get("/api/workbench-runtime")
def runtime_info():
    with Session(db) as s:
        from sqlalchemy import func

        return dict(
            release="V5.1",
            build="V5.1",
            defaultExecution=studio.Options.model_fields["execution"].default,
            backendDigest=BUILD_ID,
            mode=studio.FLOW,
            databaseReady=s.scalar(select(1)) == 1,
            runningLocal=s.scalar(
                select(func.count())
                .select_from(Job)
                .where(accounts.ordinary_task(), Job.state == "审查中")
            ),
            startupExternalCalls=False,
            interactiveJobs=True,
        )


@app.get("/admin")
@app.get("/admin/")
@app.get("/admin/register")
@app.get("/admin/register/")
@app.get("/join")
@app.get("/join/")
@app.get("/platform/accounts")
@app.get("/platform/accounts/")
def admin_entry():
    return FileResponse(ROOT / "frontend/dist/index.html")


from . import workbench, appearance
appearance.register(app, WHO)
workbench.register(app, DB, WHO, get)
business.register(app, WHO)

if (ROOT / "frontend/dist").exists():
    app.mount("/", StaticFiles(directory=ROOT / "frontend/dist", html=True))
