"""Read-only business state. No queue, billing, or dispatch actions."""
import asyncio, json, time, statistics
from decimal import Decimal, ROUND_CEILING
from fastapi import HTTPException,Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from . import accounts, display
from .store import db, Job, Event, unseal

ACTIVE=("排队中","审查中")
LABELS=["通用审查","标准规范审查","试验过程审查","报告核心数据审查","报告结论审查"]
STAGES={"通用":0,"规范":1,"技术":2,"核心":3,"结论":4}

def snapshot(s,who,key):
    audit=Job.result["professionalReview"]
    access=accounts.report_scope(who)
    row=s.execute(select(Job.id,Job.created,Job.started,Job.ended,Job.name,Job.state,Job.generation,
        Job.plan["engine"].as_string(),Job.owner_user_id,Job.plan["supersededBy"].as_string(),
        Job.plan["inactiveRevision"].as_boolean(),audit["sections"],audit["coverage"]["sections"],audit["classificationStatus"],Job.plan["mode"].as_string())
        .where(Job.id==key,access)).one_or_none()
    if row is None:raise HTTPException(404,"任务不存在")
    _,created,started,ended,name,state,generation,engine,owner,superseded,inactive,sections,covered,grading,mode=row
    if state not in ACTIVE and isinstance(covered,list):
        sections=covered
    events=s.execute(select(Event.seq,Event.stage,Event.message)
        .where(Event.job==key).order_by(Event.seq.desc()).limit(40)).all()
    sent={stage for _,stage,msg in events if msg=="已预留，开始请求"}
    stages=[]
    for n,title in enumerate(LABELS):
        item=sections[n] if isinstance(sections,list) and len(sections)>n and isinstance(sections[n],dict) else {}
        status=item.get("state") or "未执行"
        if status=="未执行" and state in ACTIVE:
            status="执行中" if any(STAGES.get(role)==n for role in sent) else "等待中"
        if state not in ACTIVE and status in ("执行中","等待核算","等待前序结果"):status="未完成"
        if mode=="仅通用" and n:status="未选择"
        stage=dict(title=title,state=status,count=item.get("count",0),gaps=len(item.get("gaps") or []))
        stages.append(stage)
    return dict(id=key,name=name,created=created,started=started,ended=ended,state=state,
                engine=engine,generalOnly=mode=="仅通用",generation=generation,canCancel=owner==who['id'] or who['role']=="admin",
                current=not bool(superseded or inactive),stages=stages,grading=grading,
                watermark=events[0].seq if events else 0)

def register(app,who_dep):
    @app.get("/api/jobs/{id}/status")
    def status(id:str,who=who_dep):
        with Session(db) as s:return snapshot(s,who,id)

    @app.get("/api/jobs/{id}/stage-results")
    def completed(id:str,who=who_dep):
        with Session(db) as s:
            job=s.get(Job,id)
            if not job or not accounts.can_view(s,who,job):raise HTTPException(404)
            if job.plan.get("engine")!="V5.1" or job.state not in ACTIVE:
                return {"generation":job.generation,"rows":[]}
            result=job.result or {}
            a=result.get("professionalReview") or {}
            out=[]
            for n,x in enumerate(display.rows(a.get("sections"))[:5]):
                if x.get("state") not in ("已完成","部分完成"):continue
                titles=[display.text(f.get("title")) for f in display.rows(result.get("findings")) if f.get("section")==x.get("section")]
                out.append(dict(index=n,titles=titles,hasPending=bool(x.get("gaps"))))
            return {"generation":job.generation,"rows":out}

    @app.get("/api/jobs/{id}/business-stream")
    def stream(id:str,req:Request,who=who_dep):
        def read():
            if accounts.authenticate(req)!=who:return None
            with Session(db) as s:return snapshot(s,who,id)
        initial=read()
        if not initial:raise HTTPException(401)
        async def body():
            # Every connection starts with an authoritative replacement snapshot, even with Last-Event-ID.
            previous=None
            data=initial
            ping=time.monotonic()
            while data is not None:
                if data!=previous:
                    yield "id: "+str(data["watermark"])+"\ndata: "+json.dumps(data,ensure_ascii=False,separators=(',',':'))+"\n\n"
                    previous=data
                    ping=time.monotonic()
                elif time.monotonic()-ping>12:
                    yield "event: heartbeat\ndata: {}\n\n"
                    ping=time.monotonic()
                if data["state"] not in ACTIVE or await req.is_disconnected():return
                notify=getattr(app.state,"notification",None)
                if notify:await notify.wait()
                else:await asyncio.sleep(2)
                try:data=await asyncio.to_thread(read)
                except HTTPException:return
        return StreamingResponse(body(),media_type="text/event-stream",headers={"X-Accel-Buffering":"no"})

def suggestion(c,who,estimate):
    # A recommendation never becomes a plan parameter or part of the estimate digest.
    n=len(estimate.get("pages") or [])
    if (not n or estimate.get("measurementOnly") is not False or not c.url or
        not c.inputPrice or not c.outputPrice or c.runtime.get("scope") or
        not any(estimate.get(k,0)>c.runtime["limits"][k] for k in ("tokens","seconds","requests"))):return None
    def signature(cfg):
        return (cfg.model,cfg.url,cfg.inputPrice,cfg.outputPrice,
                [cfg.runtime.get(k) for k in ("profileName","stages","generalOnly","execution","preset","engine")])
    with Session(db) as s:
        query=select(Job).where(Job.tenant==who["tenant"],Job.owner_user_id==who['id'],
            Job.state=="已完成",Job.plan["model"].as_string()==c.model,Job.plan["engine"].as_string()=="V5.1",
            Job.plan["estimate"]["measurementOnly"].as_boolean()==False,Job.money>0).order_by(Job.ended.desc()).limit(60)
        values=[]
        for j in s.scalars(query):
            prior=j.plan.get("estimate") or {}
            if j.pending or j.plan.get("inactiveRevision") or j.plan.get("supersededBy") or len(prior.get("pages") or [])!=n:continue
            prev=unseal(j.config)
            if prev.runtime.get("scope") or signature(prev)!=signature(c):continue
            a=j.result.get("professionalReview") or {}
            if a.get("settlementStatus")!="已结算" or a.get("errors") or any(r.get('gaps') for r in a.get("sections",[])):continue
            values.append(Decimal(str(j.money)))
        if len(values)>=3:
            return dict(pages=n,samples=len(values),amount=float(statistics.median(values).quantize(Decimal("0.01"), rounding=ROUND_CEILING)))
