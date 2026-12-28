import { useState, useEffect, useLayoutEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import {

  ArrowLeft,
  ArrowUp,
  Search,

  Radio,
} from "lucide-react";
import { active, api, date, refresh, cache } from "./api";
import { Detail, Handling } from "./Detail";
import { Publication, ownerKey } from "./Delivery";
import { Review51 } from "./Review51";
import { SourceLink } from "./Original";
import { ReportSheet, ReviewDetails, reviewItems, ModelText, type PublicTask } from "./ReviewReport";

const labels = [
  "通用审查",
  "标准规范审查",
  "试验过程审查",
  "核心数据审查",
  "结论审查",
];
function useBusiness(id, prefs) {
  const [fallback, poll] = useState(false),
    [attempt, attempts] = useState(0);
  const base = "jobs/" + encodeURIComponent(id);
  const q = useQuery({
    queryKey: ["status", ownerKey(prefs), id],
    queryFn: () => api(base + "/status"),
    gcTime: 0,
    refetchOnMount: "always",
    refetchInterval: (x) => (active(x.state.data) && fallback ? 4000 : false),
  });
  const data = q.data;
  const on = active(data);
  useEffect(() => {
    if (!on) return;
    let alive = true,
      timer = 0,
      source: EventSource | undefined;
    function reconnect() {
      source?.close();
      if (!alive) return;
      poll(true);

      window.clearTimeout(timer);
      timer = window.setTimeout(() => attempts((x) => x + 1), 8000);
    }
    function watch() {
      window.clearTimeout(timer);
      timer = window.setTimeout(reconnect, 24000);
    }
    window.addEventListener("offline", reconnect);
    try {
      source = new EventSource("/api/" + base + "/business-stream");
      timer = window.setTimeout(reconnect, 12000);
      source.addEventListener("heartbeat", watch);
      source.onmessage = (e) => {
        if (!alive) return;
        try {
          const next = JSON.parse(e.data);
          if (next.id !== id || !Array.isArray(next.stages)) return reconnect();
          window.clearTimeout(timer);
          poll(false);
          watch();
          cache.setQueryData(["status", ownerKey(prefs), id], (old: any) => ({...next, recent: old?.generation===next.generation ? old.recent : undefined}));
          if (!active(next)) source?.close();
        } catch {
          reconnect();
        }
      };
      source.onerror = reconnect;
    } catch {
      reconnect();
    }
    return () => {
      alive = false;
      window.removeEventListener("offline", reconnect);
      window.clearTimeout(timer);
      source?.close();
    };
  }, [on, attempt, base, id]);
  return { data, fallback, error: q.error, retry: q.refetch };
}
function Live({ s, fallback, retry }) {
  const [now, tick] = useState(Date.now() / 1000),
    [busy, wait] = useState(false);
  useEffect(() => {
    const t = setInterval(() => tick(Date.now() / 1000), 1000);
    return () => clearInterval(t);
  }, []);
  const duration = (t) => {
    let n = Math.max(0, Math.floor(t));
    return (n >= 60 ? Math.floor(n / 60) + " 分 " : "") + (n % 60) + " 秒";
  };
  const queued = s.state === "排队中";
  const visible = s.generalOnly ? s.stages.slice(0,1) : s.stages;
  const done = visible.filter(row=>["已完成","部分完成"].includes(row.state)).length;
  const working = visible.flatMap((row,i)=>row.state==="执行中" ? [labels[i]] : []);
  const waiting = visible.findIndex(row=>["待执行","等待中","等待核算","等待前序结果","未执行"].includes(row.state));
  const activities = [
    "核对材料中的报告编号、样品信息、签章及各页填写情况",
    "识别引用规范，结合试验日期核对适用版本",
    "核查样品、设备、操作步骤与参数，按原始记录独立复算",
    "逐项对照技术指标、报告值、记录原值与复算结果",
    "对照原报告结论和各项审查结果",
  ];
  const ready = s.stages
    .map((x) => (["已完成", "部分完成"].includes(x.state) ? x.state : ""))
    .join("|")
    .replace(/^\|+$/, "");
  const parts = useQuery({
    queryKey: ["completed", s.id, s.generation, ready],
    queryFn: () => api("jobs/" + encodeURIComponent(s.id) + "/stage-results"),
    enabled: !!ready && s.engine === "V5.1",
    gcTime: 0,
  });
  const partials = parts.data && parts.data.generation === s.generation ? parts.data.rows : [];
  return (
    <div className="v-live">
      <div className="v-live-head">
        <div>
          <h1>{s.name}</h1>
        </div>
        <div>
          <h2>{s.state}</h2>
          <span>
            {queued
              ? "已等待 " + duration(now - s.created)
              : s.started
                ? "已执行 " + duration(now - s.started)
                : "等待执行时间回传"}
          </span>
        </div>
      </div>
      {fallback && <p role="status"><Radio size={15}/> 连接中断，正在定时更新</p>}
      <section className="progress-list">
        <div className="live-summary">
          <div role="status"><h2>{queued ? "等待开始审查" : working.join("、") || (done===visible.length ? "汇总审查结果" : "准备审查材料")}</h2>
          <span>已结束 {done} / {visible.length} 项{waiting>=0 ? "　接下来 · "+labels[waiting] : done<visible.length ? "　随后汇总审查结果" : ""}</span></div>
          <div className="stage-track" aria-hidden="true">{visible.map((r,i)=><i key={i} data-state={r.state}/>)}</div>
          <small>{s.recent && <>最近 {s.recent.count} 次同类审查用时中位数 {duration(s.recent.seconds)}　</>}可返回任务中心，审查会在后台继续。</small>
        </div>
        {(s.generalOnly?s.stages.slice(0,1):s.stages).map((row,n)=>{
          const part=partials.find(p=>p.index===n);
          return <div key={n} data-active={row.state==="执行中"}>
            <div className="progress-line"><strong>{labels[n]}</strong><span>{row.state}</span>
              <small>{["已完成","部分完成"].includes(row.state) && "已记录 "+row.count+" 条问题"}</small>
            </div>
            {row.state==="执行中" && <div className="stage-activity">
              <span>{activities[n]}</span>
              <small>{[row.progress ? "进度 "+row.progress : row.returned ? "已收到 "+row.returned+" 份结果" : "",row.since ? "本项已用 "+duration(now-row.since) : ""].filter(Boolean).join(" · ")}</small>
            </div>}
            {!!part?.titles?.length && <details><summary>查看阶段意见（以最终报告为准）</summary>
              {part.titles.map((v,i)=><p key={i}>{v}</p>)}</details>}
          </div>
        })}
        {s.grading && s.grading!=="未执行" && <p>问题分级　{s.grading}</p>}
      </section>
      {s.canCancel && (
        <button
          disabled={busy}
          onClick={async () => {
            if (!confirm("停止后续请求？已发出的请求仍可能产生费用。")) return;
            wait(true);
            try {
              await api("jobs/" + s.id + "/cancel", {});
              await retry();
              refresh();
            } finally {
              wait(false);
            }
          }}
        >
          取消审查
        </button>
      )}
    </div>
  );
}
export function TaskPage({ id, route, prefs, professional }) {
  const { data: s, fallback, error, retry } = useBusiness(id, prefs);
  const origin = sessionStorage.getItem(ownerKey(prefs) + ":return");
  const back = route.endsWith("/issues") || origin === "issues" ? "#issues"
    : origin === "management" ? "/admin#jobs"
    : origin === "cost" ? "#cost" : "#list";
  return (
    <div className="v-task">
      <a className="v-back" href={back}>
        <ArrowLeft size={16} />
        {back==="#issues"?"返回问题库":back==="#cost"?"返回用量与费用":back==="/admin#jobs"?"返回任务管理":"返回任务中心"}
      </a>
      {error && !s ? (
        <p role="alert">
          无法读取任务，请确认登录及访问权限。
          <button onClick={() => retry()}>重试</button>
        </p>
      ) : !s ? (
        <p>正在读取任务…</p>
      ) : active(s) ? (
        <Live s={s} fallback={fallback} retry={retry} />
      ) : s.engine === "V5.1" ? (
        <Finished {...{ id, route, prefs, professional }} />
      ) : (
        <Detail
          id={id}
          prefs={prefs}
          jobs={[]}
          initialIndex={-1}
          professional={professional}
        />
      )}
    </div>
  );
}

function Finished({ id, route, prefs, professional }) {
  const { data: j, error, refetch } = useQuery<PublicTask>({
    queryKey: ["presentation", ownerKey(prefs), id],
    queryFn: () => api("jobs/" + encodeURIComponent(id) + "/presentation"),
    gcTime: 0,
  });
  const [, , view, tab, focus] = route.split("/");
  const trace = view === "trace";
  const traceView = useQuery({
    queryKey: ["trace-view", ownerKey(prefs), id],
    queryFn: () => api("jobs/" + encodeURIComponent(id) + "/trace-view"),
    enabled: trace && professional && !!j?.canTrace,
    gcTime: 0,
  });
  if (error || !j) return <p>
    {error ? <>结果读取失败。<button onClick={() => refetch()}>重新读取</button></> : "正在读取审查结果…"}
  </p>;

  const report = j.report;
  const base = "#task/" + j.id;
  const review = base + "/review/";
  const legacy = /^\d+$/.test(view || "") ? [...report.issues].sort((a, b) => a.key.localeCompare(b.key))[Number(view)] : null;
  const details = view === "review" || !!legacy;
  const selected = legacy || reviewItems(report).find(item => item.key === focus);
  const pdf = view === "document";
  const fromIssues=route.endsWith("/issues");
  const store = ownerKey(prefs) + ":review:" + JSON.stringify([j.id, j.publicationVersion]);
  return <ReadingView fromIssues={fromIssues} key={store+String(fromIssues)} {...{store, j, report, selected, details, pdf, trace, traceView, professional, prefs, base, review, tab}} />;
}

type ReviewFilters = {
  kind?: string; query?: string; section?: string; current?: number;
  anchor?: string | null; offset?: number;
};

function ReadingView({fromIssues,store, j, report, selected, details, pdf, trace, traceView, professional, prefs, base, review, tab}) {
  const [filters, setFilters] = useState<ReviewFilters>(() => {
    if(fromIssues)return {};
    try { return JSON.parse(sessionStorage.getItem(store) || "null") || {}; }
    catch { return {}; }
  });
  const patch = (changes: ReviewFilters) => {
    const next = { ...filters, ...changes };
    setFilters(next);
    if(fromIssues)return;
    try { sessionStorage.setItem(store, JSON.stringify(next)); } catch {}
  };
  const query = filters.query?.replace(/\s/g, "").toLowerCase();
  const all = reviewItems(report);
  const issues = all.filter(issue =>
    (!filters.kind || filters.kind === issue.grade) &&
    (!filters.section || String(issue.section) === filters.section) &&
    (!query || [issue.number, issue.title, issue.key, issue.listSummary, issue.detail, issue.summary, issue.basis,
      issue.project,issue.subproject,issue.rawLocation,issue.location.text, ...issue.location.links.flatMap(link => [link.ref, link.label])]
      .join("").replace(/\s/g,"").toLowerCase().includes(query)));
  const index = selected ? issues.findIndex(i => i.key === selected.key) : -1;
  const href = item => review + item.section + "/" + item.key + (fromIssues?"/issues":"");
  useLayoutEffect(() => {
    if (details || pdf || trace || !filters.anchor) return;
    const row = document.getElementById("row-" + filters.anchor);
    if (row) {
      row.querySelector("a")?.focus({ preventScroll: true });
      const toolbar = document.querySelector(".reading-tools")?.getBoundingClientRect().height ?? 0;
      const offset = Math.max(toolbar + 8, Math.min(filters.offset ?? 130, window.innerHeight - 80));
      window.scrollBy(0, row.getBoundingClientRect().top - offset);
    }
  }, [details, pdf, trace]);

  return <>
    {!trace && <BackToTop />}
    <div className="v-heading" data-reading={!!report.reading && !trace}>
      <div><h1>{j.name}</h1><div>{j.state} · {date(j.created)}</div></div>
      {j.publicationVersion && <Publication job={j} prefs={prefs}/>}
    </div>
    <nav className="view-tabs" aria-label="报告视图">
      <a aria-current={!pdf&&!details&&!trace?"page":undefined} href={base} onClick={()=>{if(fromIssues)sessionStorage.removeItem(store)}}>审查概览</a>
      <a aria-current={details?"page":undefined} href={review+"1"}>详细审查</a>
      {j.publicationVersion && <a aria-current={pdf?"page":undefined} href={base+"/document/"+j.publicationVersion}>整卷预览</a>}
      {professional && j.canTrace && <a aria-current={trace?"page":undefined} href={base+"/trace"}>专业追溯</a>}
    </nav>
    {details && index >= 0 && <nav className="review-step" aria-label="连续核查">
      <a href={fromIssues?"#issues":base}>{fromIssues?"返回问题库":"返回清单"}</a>
      {[index-1, index+1].map((n, side) => <span key={side}>
        {side === 1 && <b>{issues.length!==all.length?"筛选结果 ":"全卷 "}{index+1} / {issues.length}</b>}
        {issues[n] && <a href={href(issues[n])} onClick={() => patch({anchor: issues[n].key, offset: 130})}>{side ? "下一条" : "上一条"}</a>}
      </span>)}
    </nav>}
    {trace ? (
      !professional || !j.canTrace ? <p role="alert">当前账号无权查看专业追溯。</p> :
      traceView.data ? <div className="rv rv-report"><Review51 job={traceView.data} professional traceOpen Handling={Handling} /></div> :
      <p>{traceView.error ? "专业追溯读取失败。" : "正在读取专业追溯…"}</p>
    ) : pdf ? (
      j.publicationVersion && tab === j.publicationVersion ?
        <div className="v-document"><ReportSheet report={report} /></div> :
        <p role="alert">交付版本已变化，请返回概览重新打开。</p>
    ) : details ? <ReviewDetails job={j} index={(selected?.section || Number(tab) || 1) - 1} selected={selected?.key} /> :
      <Overview job={j} {...{prefs, review, issues, filters, patch}} />}
  </>;
}

function BackToTop() {
  const [visible, show] = useState(false);
  useEffect(() => {
    const update = () => show(window.scrollY > window.innerHeight * 0.7);
    update();
    window.addEventListener("scroll", update, {passive:true});
    return () => window.removeEventListener("scroll", update);
  }, []);
  return visible ? <button className="review-top" title="回到顶部" aria-label="回到顶部" onClick={() => {
    window.scrollTo(0,0);
    document.querySelector<HTMLElement>(".v-task .v-back")?.focus({preventScroll:true});
  }}><ArrowUp size={18} /><span>顶部</span></button> : null;
}

function Overview({ job, prefs, review, issues, filters, patch }: {
  job: PublicTask; prefs: any; review: string; issues: PublicTask["report"]["issues"];
  filters: ReviewFilters; patch: (changes: ReviewFilters) => void;
}) {
  const report = job.report;
  const current = filters.current || 0;
  const kind = filters.kind || "";
  const profile = report.profiles[current] || {};
  const seenCodes = new Set<string>();
  const versionReview = report.reading?.versionReview;
  const standardCount = report.reading?.standardIssues?.length || 0;
  const total = report.issues.length + standardCount;
  const categories = [{grade:"",label:"全部",count:total}, ...report.counts];
  if(standardCount) categories.push({grade:"规范核查",count:standardCount});
  const standards = report.standards.filter(({ code }) => {
    const key = code.replace(/\s+/g, "").toUpperCase();
    if (seenCodes.has(key)) return false;
    seenCodes.add(key);
    return true;
  });
  const original = { ...job, result: { pages: job.pages } };
  const change = (value: ReviewFilters) => patch({ ...value, anchor: null });
  const [analysis, list, conclusion] = report.reading?.three_section_analysis || [];
  const notice = report.reading?.notice ?? report.bounds;
  return <div className="v-summary v-overview reading">
    <div className="v-overview-info">
      <section>
        <div className="v-pair">
          <h2>材料信息</h2>
          {report.profiles.length > 1 && <select aria-label="选择检测报告" value={current}
            onChange={e => patch({current:Number(e.target.value)})}>
            {report.profiles.map((row, i) => <option key={i} value={i}>
              {[row.报告编号, row.样品名称, row.报告位置].filter(Boolean).join(" · ") || "检测报告"}
            </option>)}
          </select>}
        </div>
        {!!Object.keys(profile).length && <dl>{Object.entries(profile).map(([key, value]) => (
          <div key={key}><dt>{key}</dt><dd>{value}</dd></div>
        ))}</dl>}
      </section>
      <section>
        <div className="v-pair">
          <h2>标准规范</h2>
          {!report.generalOnly && <a href={review + "2"}>查看规范审查</a>}
        </div>
        {versionReview ? <>
          <ul className="v-overview-standards">
            {versionReview.groups.filter(g=>g.issueNumber).map(g=>
              <li className="standard-exception" key={g.issueNumber}>
                <a href={review+"2/"+g.issueNumber}><strong>{g.code || "未列编号"}</strong>　<span>{g.issueLabel}</span></a>
              </li>)}
            {versionReview.groups.filter(g=>!g.issueNumber).map((group,i)=><li key={i}><strong>{group.code||"未列编号"}</strong></li>)}
          </ul>
          <p>共 {versionReview.groups.length} 项规范，{versionReview.groups.reduce((n,g)=>n+g.references.length,0)} 处引用
            {!!standardCount && <>，{standardCount} 项异常</>}</p>
        </> : report.standards.length ? <ul className="v-overview-standards">
          {standards.map(standard => <li key={standard.code}><strong>{standard.code}</strong></li>)}
        </ul> : <p>{report.generalOnly ? "本次仅开展通用审查。" : "未取得规范引用。"}</p>}
      </section>
    </div>
    <section className="v-summary-band">
      <div className="v-pair">
        <h2>{analysis?.title ?? "一、审查概述"}</h2>
        <p className="v-result-lead">{report.overview}</p>
        {notice && <p className="v-warning">{notice}</p>}
        <button onClick={() => document.getElementById("disposition")?.focus()}>查看结论 ↓</button>
      </div>
    </section>
    <section className="v-summary-issues">
      <h2>{list?.title ?? "二、问题清单"}<small aria-live="polite">{!!issues.length && issues.length !== total && "　" + issues.length + " / " + total}</small></h2>
      <div className="reading-tools">
          <div className="v-filters" aria-label="按问题分类筛选">
            {categories.map(({grade,count,label}) =>
              <button key={grade} data-kind={grade} aria-pressed={kind===grade} onClick={() => change({kind:grade})}>{label ?? grade} <span>{count}</span></button>)}
          </div>
        <div className="reading-search">
          <label><Search size={15} aria-hidden="true"/><input type="search" aria-label="搜索问题" placeholder="搜索问题、数值、页码" value={filters.query || ""} onChange={e => change({query:e.target.value})} /></label>
          <select aria-label="筛选板块" value={filters.section || ""} onChange={e => change({section:e.target.value})}>
            <option value="">全部板块</option>
            {report.sections.map((s,i) => (!report.generalOnly || !i) && <option key={i} value={i+1}>{s.title}</option>)}
          </select>
          {(filters.query || filters.kind || filters.section) && <button onClick={() => change({query:"",kind:"",section:""})}>重置</button>}
        </div>
      </div>
      {!issues.length && <p>{total ? "未找到符合条件的问题。" : report.empty}</p>}
      {issues.map(issue => {
        const remember = (e: React.MouseEvent<HTMLElement>) => patch({anchor:issue.key,offset:e.currentTarget.closest("article")?.getBoundingClientRect().top});
        const href = review + issue.section + "/" + issue.key;
        const content = issue.title || issue.detail || issue.summary;
        const handling = job.decisions[issue.key];
        return <article id={"row-"+issue.key} className="v-overview-issue" data-current={filters.anchor === issue.key} key={issue.key} data-key={issue.key}>
          <span className="v-issue-grade" data-kind={issue.grade}><span>{issue.number ?? report.issues.indexOf(issue)+1}.</span> {issue.gradeLabel ?? issue.grade}</span>
          <div>
            <div className="finding-copy">
              {(issue.project || issue.subproject) && <span className="finding-context">{[issue.project,issue.subproject].filter(Boolean).join(" · ")}</span>}
              <a className="finding-heading" href={href} onClick={remember} title="查看问题详情">
                <ModelText text={content}/>
              </a>
              {issue.title && issue.detail && <p><ModelText text={issue.detail}/></p>}
            </div>
            {issue.notice && <p className="v-warning">{issue.notice}</p>}
            <div className="finding-links">
              {issue.basis && <span>依据　<ModelText text={issue.basis}/></span>}
              {issue.location.links.length ? <div className="finding-sources">
                <span>原文位置</span>
                {issue.location.links.map(({ref,label}) => <SourceLink key={ref} job={original}
                  position={ref} label={label} sources={issue.location.links} />)}
              </div> : <a className="v-issue-source" onClick={remember} href={href}>{issue.location.text || "查看问题详情"}</a>}
            {!!handling && <Handling record={handling} />}
            </div>
          </div>
        </article>;
      })}
    </section>
    <section>
      <h2 id="disposition" tabIndex={-1}>{conclusion?.title ?? "三、审查结论"}</h2>
      {conclusion ? <p className="reading-conclusion">{conclusion.text}</p> : <>
      {report.opinions.map((opinion, i) => <p key={i}>
        {report.opinions.length > 1 && opinion.report && <b>{opinion.report}　</b>}
        <strong className={opinion.kind === "结论问题" ? "v-warning" : ""}>{opinion.kind}　</strong>
        {opinion.content}
      </p>)}
      {!report.opinions.length && <p>{report.sections[4].message}</p>}
      {!!report.actions.length && <ul className="v-disposition">{report.actions.map(action => <li key={action}>{action}</li>)}</ul>}
      </>}
      {!!report.originals.length && <a href={review + "5"}>核对原报告结论</a>}
    </section>

  </div>;
}
