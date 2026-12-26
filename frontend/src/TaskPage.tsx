import { useState, useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  ArrowUpRight,
  ArrowLeft,
  FileText,
  Radio,
} from "lucide-react";
import { active, api, date, refresh, cache } from "./api";
import { Detail, Handling } from "./Detail";
import { Publication, ownerKey } from "./Delivery";
import { Review51 } from "./Review51";
import { ReportSheet, ReviewDetails, type PublicTask } from "./ReviewReport";

const labels = [
  "通用审查",
  "标准规范审查",
  "试验过程审查",
  "报告核心数据审查",
  "报告结论审查",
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
          cache.setQueryData(["status", ownerKey(prefs), id], next);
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
  const partials =
    parts.data?.generation === s.generation ? parts.data.rows : [];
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
                ? "排队 " +
                  duration(s.started - s.created) +
                  " · 已执行 " +
                  duration(now - s.started)
                : "等待执行时间回传"}
          </span>
        </div>
      </div>
      <div className="v-flow">
        <div>
          <h2>审查进度</h2>
          {s.generalOnly && (
            <p>本次仅开展通用审查。其余四个板块未纳入本次范围。</p>
          )}
          {(s.generalOnly ? s.stages.slice(0, 1) : s.stages).map((row, n) => (
            <div className="v-stage" key={n}>
              <b>{labels[n]}</b>
              <span
                className="phase"
                data-state={row.gaps ? "缺口" : row.state}
              >
                {row.gaps
                  ? "△ "
                  : row.state === "已完成"
                    ? "✓ "
                    : row.state === "执行中"
                      ? "◉ "
                      : "○ "}
                {row.state}
                {row.gaps ? " · 存在缺口" : ""}
              </span>
              <small>
                {["已完成", "部分完成"].includes(row.state)
                  ? "已记录 " +
                    row.count +
                    " 条问题" +
                    (row.gaps ? " · " + row.gaps + " 项缺口" : "")
                  : ""}
              </small>
            </div>
          ))}
          {partials.map((part) => (
            <details className="v-stage-result" key={part.index}>
              <summary>{labels[part.index]} · 阶段结果</summary>
              {part.titles.map((v, i) => (
                <p key={i}>已记录　{v}</p>
              ))}
              {part.hasPending && <p className="v-warning">部分内容待核。</p>}
              {!part.titles.length && !part.hasPending && <p>该阶段未列出问题。</p>}
            </details>
          ))}
          {s.grading && s.grading !== "未执行" && <p>分级　{s.grading}</p>}
        </div>
        <div>
          <h2>任务状态</h2>
          <p role="status">
            <Radio size={15} />{" "}
            {fallback ? "连接中断，正在定时更新" : "实时更新"}
          </p>
        </div>
      </div>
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
  const back =
    sessionStorage.getItem(ownerKey(prefs) + ":return") === "cost"
      ? "#cost"
      : "#list";
  return (
    <div className="v-task">
      <a className="v-back" href={back}>
        <ArrowLeft size={16} />
        返回列表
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
  const selected = legacy || report.issues.find(item => item.key === focus);
  const pdf = view === "document";
  return <>
    <div className="v-heading">
      <div><h1>{j.name}</h1><div>{j.state} · {date(j.created)}</div></div>
      <div className="v-links">
        {(details || pdf || trace) && <a href={base}>审查概览</a>}
        {!details && <a href={review + "1"}>{report.generalOnly ? "通用审查详情" : "五板块详情"} <ArrowUpRight /></a>}
        {!pdf && j.publicationVersion && (
          <a className="v-primary" href={base + "/document/" + j.publicationVersion}><FileText /> 整卷 PDF</a>
        )}
        {professional && j.canTrace && !trace && <a href={base + "/trace"}>专业追溯</a>}
      </div>
    </div>
    {trace ? (
      !professional || !j.canTrace ? <p role="alert">当前账号无权查看专业追溯。</p> :
      traceView.data ? <div className="rv rv-report"><Review51 job={traceView.data} professional traceOpen Handling={Handling} /></div> :
      <p>{traceView.error ? "专业追溯读取失败。" : "正在读取专业追溯…"}</p>
    ) : pdf ? (
      j.publicationVersion && tab === j.publicationVersion ?
        <div className="v-document"><Publication job={j} prefs={prefs} /><ReportSheet report={report} /></div> :
        <p role="alert">交付版本已变化，请返回概览重新打开。</p>
    ) : details ? <ReviewDetails job={j} index={(selected?.section || Number(tab) || 1) - 1} selected={selected?.key} /> :
      <Overview job={j} prefs={prefs} review={review} />}
  </>;
}

function Overview({ job, prefs, review }: { job: PublicTask; prefs: any; review: string }) {
  const report = job.report;
  const [current, choose] = useState(0);
  const [kind, filter] = useState("");
  const profile = report.profiles[current] || {};
  const issues = report.issues.filter(issue => !kind || issue.grade === kind);
  return <div className="v-summary v-overview">
    <div className="v-overview-info">
      <section>
        <div className="v-pair">
          <h2>材料信息</h2>
          {report.profiles.length > 1 && <select aria-label="选择检测报告" value={current}
            onChange={e => choose(Number(e.target.value))}>
            {report.profiles.map((row, i) => <option key={i} value={i}>
              {[row.报告编号, row.样品名称, row.报告位置].filter(Boolean).join(" · ") || "检测报告"}
            </option>)}
          </select>}
        </div>
        {!!Object.keys(profile).length && <dl>{Object.entries(profile).map(([key, value]) => (
          <div key={key}><dt>{key}</dt><dd>{value}</dd></div>
        ))}</dl>}
        <p className="v-material-scope">{report.materials.length
          ? report.materials.map(row => `${row.name} ${row.pages} 页`).join(" · ")
          : `${report.documents.length} 份文件 · 送审 ${report.pageCount} 页`}</p>
      </section>
      <section>
        <div className="v-pair">
          <h2>标准规范</h2>
          {!report.generalOnly && <a href={review + "2"}>查看规范审查</a>}
        </div>
        {report.standards.length ? <ul className="v-overview-standards">
          {report.standards.map(standard => <li key={standard.code}><strong>{standard.code}</strong>
            {!!standard.evidence.length && <span className="v-confirmed">已核实适用</span>}
          </li>)}
        </ul> : <p>{report.generalOnly ? "本次仅开展通用审查。" : "未取得规范引用。"}</p>}
      </section>
    </div>
    <section className="v-summary-band">
      <h2>一、整体分析</h2>
      <p className="v-result-lead"><strong>{report.overview}</strong></p>
      {report.bounds && <p className="v-warning">{report.bounds}</p>}
    </section>
    <section className="v-summary-issues">
      <div className="v-pair">
        <h2>二、问题清单{report.paginated && "（全卷）"}</h2>
        {report.counts.length > 1 && <div className="v-filters" aria-label="按问题分类筛选">
          {[{ grade: "", count: report.issues.length }, ...report.counts].map(({ grade, count }) =>
            <button key={grade} aria-pressed={kind === grade} onClick={() => filter(grade)}>{grade || "全部"} {count}</button>)}
        </div>}
      </div>
      {!issues.length && <p className="v-empty-issues">{report.empty}</p>}
      {issues.map(issue => {
        const detail = !report.fullText && issue.detail && issue.detail !== (issue.listSummary || issue.summary);
        const handling = job.decisions[issue.key];
        return <article className="v-overview-issue" key={issue.key} data-key={issue.key}>
          <span className="v-issue-grade" data-kind={issue.grade}>{issue.grade}</span>
          <div>
            {report.fullText && <small className="v-issue-key">{issue.key}</small>}
            <strong>{issue.listSummary || issue.summary}</strong>
            {issue.notice && <p className="v-warning">{issue.notice}</p>}
            <a className="v-issue-source" href={review + issue.section + "/" + issue.key} title="查看问题与原文">
              {issue.location.text || "查看问题详情"}
            </a>
            {(detail || issue.basis || !!handling) && <details>
              <summary>核查依据</summary>
              {detail && <p>{issue.detail}</p>}
              {issue.basis && <p>{issue.basis}</p>}
              <Handling record={handling} />
            </details>}
          </div>
        </article>;
      })}
    </section>
    <section>
      <h2>三、结论与处置建议</h2>
      {report.opinions.map((opinion, i) => <p key={i}>
        {report.opinions.length > 1 && opinion.report && <b>{opinion.report}　</b>}
        <strong className={opinion.kind === "结论问题" ? "v-warning" : ""}>{opinion.kind}　</strong>
        {opinion.content}
      </p>)}
      {!report.opinions.length && <p>{report.sections[4].message}</p>}
      {!!report.actions.length && <ul className="v-disposition">{report.actions.map(action => <li key={action}>{action}</li>)}</ul>}
      {!!report.originals.length && <a href={review + "5"}>核对原报告结论</a>}
    </section>
    {job.publicationVersion && <details className="v-more">
      <summary>下载 PDF 与 Excel</summary>
      <Publication job={job} prefs={prefs} />
    </details>}
  </div>;
}
