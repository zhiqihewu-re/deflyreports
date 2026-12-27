"""Business projections only. Never change the review, adjudication, or persisted result."""
import re
from collections import Counter
from datetime import datetime, timezone, timedelta
from . import delivery, review_summary

def publication_audit(audit):
    """Project the stored coverage once, keeping the original stages traceable."""
    coverage = audit.get("coverage") or {}
    if coverage.get("schema") != 2:
        return audit
    return {**audit, "sections": coverage["sections"]}


def coverage_summary(status):
    if status.get("status") == "failed":
        if status.get("items"):
            return "覆盖核对未完成。仅列出已取得的核对结果。"
        return "覆盖核对未完成，无法确认逐项覆盖和依据情况。"
    if "dispatch" in status:
        return "有未判定或待核事项，详见交付说明。" if status.get("pending") else ""
    return f"未判定或待核 {len(status['pending'])} 项。"


def number(job):
    day = datetime.fromtimestamp(job.created, timezone(timedelta(hours=8))).strftime("%y%m%d")
    return f"FJ-{day}-{job.id[:6].upper()}-{job.id[6:12].upper()}"

def rows(value):
    return [x for x in value if isinstance(x,dict)] if isinstance(value,list) else []

def text(v):
    return str(v).strip() if isinstance(v,(str,int,float)) and not isinstance(v,bool) else ""

def fields(row, keys):
    return {k:text(row.get(k)) for k in keys.split() if text(row.get(k))}

def brief(s):
    s=text(s)
    # Preserve the whole first sentence or signal that the full text is available.
    if len(s)<=110:return s
    m=re.search(r"[。！？]\s*",s)
    return s[:m.end()]+"…" if m and m.end()<=110 else ""

_OK={"正常","正确","符合","合格","一致","未发现错误","未见异常","无错录","无误","通过","无异常","满足","符合要求","符合规范要求","符合规定","核实一致"}
_BAD={"错误","不符合","不合格","不一致","错录","填报错误","判定错误","异常","有误","不正确","存在错误","存在错录","超限","不满足","不通过","不符合要求","不符合规范要求","不符合规定"}
_LIMIT=re.compile(r"未(?:能)?(?:核实|确认|核对|验证)|无法|不能确定|待(?:核实|确认|核对|复核)|不足|不充分|不完整|不确定|存疑|尚需|需复核")
def verdict(raw):
    if isinstance(raw,dict):
        label=raw.get("状态") or raw.get("判断")
        if text(label) in _OK and _LIMIT.search(text(raw.get("说明"))):return "待核实"
        raw=label
    v=text(raw)
    if not v:return ""
    parts=[re.sub(r"^(?:但|但是|且|或|实际为|结论为)","",x) for x in re.split(r"[\s（()）【】\[\]：:，,。；;、！!—/／\-]+",v) if x]
    if not parts:return "待核实"
    head=parts[0]
    if head in ("不适用","无需核对"):return "不适用"
    if head in _BAD:return "待核实" if _OK.intersection(parts[1:]) else "异常"
    if head in _OK and not _LIMIT.search(v) and not _BAD.intersection(parts[1:]) and not re.search(r"但|除外|仅限|不符合|不合格|不正确|不一致",v):
        return "正常"
    return "待核实"

def judgment(row,record_scope=None,record=None,ambiguous=False):
    # Keep the two dimensions independent. A missing source is not a report finding.
    report={k:verdict(row.get(k)) for k in ("指标填报","实测符合性","单项判定")}
    danger=[k for k,v in report.items() if v=="异常"]
    pending=[k for k,v in report.items() if v=="待核实"]
    state="异常" if danger else "待核实" if pending else "正常" if "正常" in report.values() else "不适用" if "不适用" in report.values() else "待核实"
    source=record or {}
    raw=row.get("错录核对")
    mark=verdict(raw)
    original=source.get("记录表原值",row.get("记录原值"))
    reason=text(source.get("原值状态") or row.get("原值状态"))
    if reason not in ("空白","原件空白","不可辨认","未取得","未提供"):
        reason=next((k for k in ("不可辨认","原件空白","空白") if k in (text(original),text(raw)) or text(raw).startswith(k+"，")),"")
    absent=record_scope in ("none","excluded") and record is None and not ambiguous and original in (None,"","未提供","未取得") and row.get("复算结果") in (None,"","未取得","未提供")
    if (record_scope is None and not raw):trace="未取得"
    elif mark=="异常":trace="明确异常"
    elif ambiguous:trace="关联不唯一"
    elif reason in ("空白","原件空白","不可辨认"):trace="原件空白" if "空白" in reason else reason
    elif absent and (not text(raw) and not isinstance(raw,dict) or re.fullmatch(r"(?:无|未提供|缺少|没有)(?:原始)?记录(?:数据)?[，,、。 ]*(?:无法核对|无法核实|未开展)?[。]?",text(raw))):trace="未开展"
    elif reason in ("未取得","未提供"):trace=reason
    elif mark=="正常" and record_scope in (None,"present"):trace="核对一致" if text(raw) in ("一致","核实一致") else "正常"
    elif mark=="不适用":trace="不适用"
    elif record is None and record_scope=="present" and original in ("",None,"未取得","未提供"):trace="未取得对应项"
    else:trace="待核实"
    if trace=="明确异常":danger.append("错录核对")
    elif (record_scope is not None or raw) and trace not in ("未开展","正常","不适用","核对一致"):pending.append("错录核对")
    if state=="待核实" and not any(k in report for k in pending):pending.append("报告自身")
    return dict(status="异常" if danger else "待核实" if pending else state,report=state,trace=trace,abnormal=danger,pending=pending)

_ROLES={"报告":"检测报告","检测报告":"检测报告","记录":"原始记录","试验记录":"原始记录","原始记录":"原始记录","试验原始记录":"原始记录","委托":"委托单","委托单":"委托单","任务":"任务单","任务单":"任务单","任务分配单":"任务单"}
def scope_view(job,scope,a,identities,groups,records,profile=False):
    actual={r.get("页ID"):r.get("采用角色") for r in rows(a.get("页角色"))}
    evidence={}
    for x in identities:
        evidence.setdefault(x.get("页ID"),[]).append(x.get("文书类型"))
    for g in groups:
        for k in g["group"].get("页") or []:evidence.setdefault(k,[]).append("记录")
    for r in records:
        for k in r.get("来源页") or []:evidence.setdefault(k,[]).append("记录")
    names={};docs=[];conflicts=[];types=set();outside=False;known=set()
    for i,name in enumerate(job.names):
        pages=[p for p in rows(job.result.get("pages")) if p.get("file")==i]
        labels=set();chosen=[];source=[]
        for p in pages:
            k=f"{i+1}.{p.get('page')}"
            vals=[p.get("declaredRole"),p.get("role"),*evidence.get(k,[]),actual.get(k)]
            roles={_ROLES.get(text(v),text(v)) for v in vals if text(v) and v!="待确认"}
            if k not in scope:
                outside |= "原始记录" in roles
                continue
            chosen.append(k);known.add(k)
            source.append(dict(page=k,declared=vals[0],detected=vals[1],framework=evidence.get(k,[]),adopted=actual.get(k)))
            labels.update(roles or {"待确认"})
            if len(roles)>1 or k in actual and not actual[k]:
                conflicts.append(k+"　"+("、".join(sorted(roles)) or "身份未知"))
            elif roles:
                role=next(iter(roles))
                if role in _ROLES.values():names[k]=role+f"第{p['page']}页"
        if len(labels)>1:
            for k in chosen:
                if k in names:names[k]=f"文件{i+1}物理第{k.split('.')[1]}页 · "+names[k].split("第")[0]
        types.update(labels)
        docs.append(dict(name=name,pages=len(pages),selected=len(chosen),roles=sorted(labels),sources=source))
    duplicates=Counter(names.values())
    for k,v in names.items():
        if duplicates[v]>1:names[k]="文件"+k.split(".")[0]+" · "+v
    present=bool(groups or records or "原始记录" in types)
    general=bool(a.get("generalOnly"))
    state="present" if present else "excluded" if outside else "unknown" if not scope or known!=scope or conflicts or not types or not types.issubset(_ROLES.values()) else "none"
    if general:note="本次仅开展通用审查。标准规范审查、试验过程审查、报告核心数据审查及报告结论审查未纳入本次审查范围。"
    elif state=="excluded":note="上传文件中有记录页，未纳入本次授权范围，未开展记录核对。"
    elif state=="none":note="本次未提供原始记录，未开展记录数据来源核对。"
    elif not present:note="记录范围尚未确认，不能据此判定数据来源。"
    elif not groups and not records:note="范围内有记录信息，未取得记录组或核算结果，关联及执行情况待核实。"
    else:note=""
    if not general and outside and state!="excluded":note+="部分记录页不在授权范围内。"
    if general and outside:note+="有记录页未纳入授权范围。"
    if conflicts and not profile:note+="页角色存在冲突或未确认（"+"；".join(conflicts)+"）。"
    summary=f"上传{len(docs)}个文件，授权范围{len(scope)}页。"
    if groups or records:summary+=f"取得{len(groups)}个记录组、{len(records)}项核算结果。"
    if not general and types=={"检测报告"} and state=="none":summary+="受审范围仅含检测报告。"
    elif types:summary+="文书类型包括"+"、".join(sorted(types))+"。"
    return dict(documents=docs,pageNames=names,hasRecords=present,recordScope=state,scopeNote=note,scopeSummary=summary,
                generalOnly=general,execution="；".join(str(x.get("section",""))+" · "+str(x.get("state") or "未取得状态") for x in rows(a.get("sections"))))

_PROFILE_FIELDS = "报告编号 样品名称 规格型号 等级 样品编号 委托单位 工程名称 工程部位 用途 签发日期 检测区间"


def model_profiles(routing):
    """Keep one profile per model group. Never infer values from neighbouring groups."""
    reports, sources = [], []
    for group in rows(routing.get("reports")):
        blocks = rows(group.get("core")) + rows(group.get("summary"))
        # Sample identifiers on reference documents are not report headers.
        for doc in rows((group.get("context") or {}).get("主审文书")):
            pages = {p.get("页ID") for p in rows(doc.get("组成页"))}
            blocks.extend(dict(样品编号=item.get("标识原文")) for item in rows(doc.get("对象标识"))
                          if item.get("标识名称") == "样品编号" and item.get("来源页") in pages
                          and item.get("来源页") in group["pages"])
        profile = {}
        for key in _PROFILE_FIELDS.split():
            values = {text(row.get(key)) for row in blocks if text(row.get(key))}
            if len(values) == 1:
                profile[key] = values.pop()
        reports.append(profile)
        sources.append(dict(group=group["id"], pages=group["pages"], fields={}, notes=[]))
    return reports, sources


def model_scope(job, scope, audit, groups, records):
    # The audit already decided the role. Never combine declarations, filenames,
    # local predictions or report links to create a second assignment.
    roles = {r["页ID"]: r.get("采用角色") for r in rows(audit.get("页角色"))}
    docs, by_role = [], {}
    for i, name in enumerate(job.names):
        pages = [p for p in rows(job.result.get("pages")) if p.get("file") == i]
        sources = []
        for page in pages:
            key = f"{i+1}.{page['page']}"
            if key not in scope:
                continue
            role = roles.get(key)
            sources.append(dict(page=key, adopted=role))
            if role:
                by_role.setdefault(role, []).append(key)
        docs.append(dict(name=name, pages=len(pages), selected=len(sources), sources=sources,
                         roles=list(dict.fromkeys(p["adopted"] for p in sources if p["adopted"]))))
    general = bool(audit.get("generalOnly"))
    return dict(
        documents=docs, pageNames={}, modelGroups=True, generalOnly=general,
        documentRoles=[dict(role=k, pages=v) for k,v in by_role.items()],
        hasRecords=bool(groups or records), recordScope="present" if records else "unknown",
        scopeNote="本次仅开展通用审查。" if general else "",
        scopeSummary=f"上传{len(docs)}个文件，授权范围{len(scope)}页。",
        execution="；".join(f"{r.get('section','')} · {r.get('state') or '未取得状态'}"
                           for r in rows(audit.get("sections"))),
    )


def dispatch_rows(status):
    """A declaration of purpose never proves that a calculation was sent."""
    dispatch = status.get("dispatch") or {}
    def join(value):
        return "、".join(map(str, value)) if isinstance(value, list) else text(value)
    def page_detail(group):
        if not group.get("referencePages"):
            return ""
        return "主审页 " + join(group["pages"]) + " · 参考页 " + join(group["referencePages"]) + " · "
    result = []
    for batch, record in enumerate(rows(dispatch.get("records")), 1):
        label = f"记录组 {batch} · " + text(record.get("id"))
        details = []
        for relation in rows(record.get("relations")):
            details.append(" · ".join(
                key + " " + join(relation[key]) for key in (
                    "来源文书ID", "报告组", "用途", "对应范围", "适用项目", "关联范围", "相关项目ID", "说明", "依据页")
                if relation.get(key)
            ))
        detail = page_detail(record) + "模型关系　" + ("；".join(details) or "未指定报告关系")
        if record.get("remarks"):
            remarks = [" · ".join(join(item.get(key)) for key in (
                "文书ID", "可能关联文书", "关系线索", "依据页", "未确认原因") if item.get(key))
                if isinstance(item, dict) else text(item) for item in record["remarks"]]
            detail += "。未确认说明　" + join(remarks)
        result.append(dict(section=3, label=label, pages=record["pages"], detail=detail))
    for batch, report in enumerate(rows(dispatch.get("reports")), 1):
        batches = [name + " " + join(report[k]) for k,name in (("direct","直接记录"),("support","支撑记录"),("uncertain","用途未确认"))
                   if report.get(k)]
        detail = "已发给核心的核算批次　" + "，".join(batches) if batches else "未记录向核心发送核算结果"
        result.append(dict(section=4, label=f"报告组 {batch} · " + text(report.get("id")), pages=report["pages"],
                           detail=page_detail(report) + detail))
    for note in rows(dispatch.get("notes")):
        # Standard coverage already prints these verbatim as pending explanations.
        gap = note["source"] + " · " + note["reason"]
        if not any(v.endswith(" · " + gap) for v in status.get("pending", [])):
            result.append(dict(section=note["section"], label=note["source"], pages=[], detail=note["reason"]))
    return result


def _legacy_reports(frame, originals):
    reports=[]
    for r in rows(frame.get("报告核心数据")):
        info=r.get("其他重要信息")
        rep=fields(r,"报告编号 样品名称 规格型号 等级 委托编号 样品编号 试验日期 检测日期 报告日期")
        if isinstance(info,dict):
            for k,v in fields(info,"委托编号 委托单号 样品编号 样品号 委托日期 送样日期 检测日期 试验日期 报告日期").items():
                rep.setdefault(k,v)
        if rep:reports.append(rep)
    identities=[fields(r,"页ID 文书类型 文书编号") for r in rows(frame.get("文书身份"))]
    if not reports:reports=[fields(r,"报告编号 样品名称") for r in originals]
    return reports, identities


def _legacy_core(a, measures, records, context):
    scopes=a.get("关联范围") or []
    core=[]
    counts=Counter()
    for r in measures:
        idx=r.get("报告组")
        sc=scopes[idx-1] if isinstance(idx,int) and 0<idx<=len(scopes) else {}
        if not isinstance(sc,dict):sc={}
        linked=[]
        if text(r.get("检测项目")) and text(r.get("子项名称")) and r.get("来源页") and set(r["来源页"]).issubset(sc.get("报告页") or []):
            linked=[i for i,v in enumerate(records) if v.get("组") in (sc.get("记录组") or [])
                    and v.get("试验项目")==r["检测项目"] and v.get("子项名称")==r["子项名称"]]
        counts.update(linked)
        core.append(dict(row=r,ambiguous=len(linked)>1,recordIndex=linked[0] if len(linked)==1 else None,issueIds=[]))
    for item in core:
        index=item["recordIndex"]
        if index is not None and counts[index]!=1:
            item["ambiguous"]=True
            item["recordIndex"]=None
        source=records[index] if item["recordIndex"] is not None else None
        item["judgment"]=judgment(item["row"],context["recordScope"],source,item["ambiguous"])
    return core


def project(job, data):
    result=data["result"]
    a=publication_audit(result["professionalReview"])
    frame=(((job.result.get("professionalReview") or {}).get("sectionOutputs") or {}).get("框架-1") or {})
    if not isinstance(frame,dict):frame={}
    routing = (job.result.get("professionalReview") or {}).get("modelRouting")
    current = routing is not None or "dispatch" in (a.get("coverage") or {})
    originals=rows(a.get("reportSummaries"))
    info=frame.get("规范信息")
    dates=list(dict.fromkeys(text(x.get("日期原文")) for x in rows(info.get("试验日期")) if text(x.get("日期原文")))) if isinstance(info,dict) else []
    scope=set(data["scope"])
    sections=rows(a.get("sections"))
    issues=[]
    for f in result["findings"]:
        section=next((i for i,s in enumerate(sections,1) if s.get("section")==f.get("section")),0)
        kind=f.get("kind") if f.get("classification")=="llm" and f.get("kind") in delivery.KINDS else "未分类"
        issues.append(dict(f,sectionNo=section,kind=kind,brief=f.get("detail") if a.get("回执协议版本") in review_summary.FULL_RECEIPTS else brief(f.get("detail"))))
    def same_pages(x,y):
        return bool(x and y and set(x)==set(y))
    records=rows(a.get("modelResults"))
    groups=[]
    for g in rows(a.get("technicalGroups")):
        key=g.get("组")
        groups.append(dict(group=g,calculations=[r for r in records if key is not None and r.get("组")==key],issueIds=[]))
    if current:
        context = model_scope(job, scope, a, groups, records)
        reports, context["reportSources"] = model_profiles(routing or {})
        context["dispatchRows"] = dispatch_rows(a.get("coverage") or {})
        identities = []
    else:
        evidence = (job.result.get("professionalReview") or {}).get("deliveryEvidence")
        reports, identities = _legacy_reports(frame, originals)
        context=scope_view(job,scope,a,identities,groups,records,profile=evidence is not None)
    measures=rows(a.get("coreRows"))
    if current:
        core = [dict(row=r, issueIds=[]) for r in measures]
    else:
        core = _legacy_core(a, measures, records, context)
    for f in issues:
        candidates=[]
        if f["sectionNo"]==3:
            candidates=[g for g in groups if same_pages(g['group'].get("页"),f.get("scope"))]
        if not current and f["sectionNo"]==4:
            name=text((f.get("original") or {}).get("检测项目"))
            if name:
                candidates=[v for v in core if same_pages(v["row"].get("来源页"),f.get("scope")) and
                            name in (text(v["row"].get("检测项目")),text(v["row"].get("子项名称")))]
                if len(candidates)>1 and f.get('location'):
                    candidates=[v for v in candidates if v['row'].get('原件位置')==f['location']]
        if len(candidates)==1:candidates[0]["issueIds"].append(f["opinionId"])
    standards=rows(a.get("standardRows"))
    applicable = rows(a.get("applicableStandards"))
    gaps=list(dict.fromkeys(str(x) for s in sections[2:4] for x in (s.get("gaps") or []) if x))
    counts=Counter(i["sectionNo"] for i in issues)
    parts=[f"{title}{counts[n]}项" for n,title in enumerate(["通用审查","标准规范","试验过程","报告核心数据审查","报告结论审查"],1) if counts[n]]
    source=(job.result.get("professionalReview") or a)
    notice=review_summary.result_notice(source,len(issues))
    overview=review_summary.overview_status(source)
    context.update(resultNotice=notice,standardSummary=review_summary.standard_summary(source),overviewStatus=overview or None)
    overall=notice["text"]
    if parts:
        overall+="、".join(parts)+"。"
    overall+=context["scopeSummary"]+context["scopeNote"]
    if job.state!="已完成" and not a.get("coverage"):overall+="审查状态为"+job.state+"。"
    refs=list(dict.fromkeys(text(x.get("规范编号")) for x in standards if text(x.get("规范编号"))))
    if not current and evidence is not None:
        try:
            from . import delivery_evidence
            profile = delivery_evidence.projection(evidence, scope, context, frame, a, standards, groups)
            reports = profile.pop("reports")
            dates = profile.pop("dates")
            refs = delivery_evidence.cited_references(refs,profile["referenceNotes"])
            context.update(profile)
        except Exception:
            # Malformed local evidence must not block the original audit or exports.
            reports, dates = [], []
            context.update(reportSources=[], referenceNotes=[], documentRoles=[],
                           evidenceNotes=["交付原文核对未完成，原文证据不足。"])
    if a.get("coverage"):
        status = overview or a["coverage"]
        overall += f"执行状态为{status['execution']}。" + coverage_summary(status)
    return dict(businessId=number(job),version=data.get('version'),**context,reports=reports,identities=identities,dates=dates,
                groups=groups,core=core,unlinkedCalculations=[r for r in records if not any(r is t for g in groups for t in g["calculations"])],cited=refs,
                issues=issues,originals=originals,opinions=rows(a.get("conclusions")),overall=overall,scope=data["scope"],
                coverage=sections,**({"reviewStatus": a["coverage"]} if a.get("coverage") else {}),gaps=data["gaps"],standards=standards,
                applicableStandards=applicable,applicable=list(dict.fromkeys(x["规范编号"] for x in applicable)),technicalGaps=gaps)
