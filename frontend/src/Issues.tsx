import { useEffect, useLayoutEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, download, useApp } from "./api";
import { ownerKey } from "./Delivery";
import { gradeLabel } from "./reviewLabels";
import { sections } from "./FiveSections";

const initial = {
  q: "",
  alerts: false,
  days: "",
  kind: "",
  topic: "",
  offset: 0,
  job: "",
  anchor: "",
  y: 0,
};
const grades = ["", "虚假", "不实", "不规范", "其他", "未分类"];
export function Issues({ prefs }) {
  const key = ownerKey(prefs) + ":issues";
  const [filters, set] = useState(() => {
    try {
      return { ...initial, ...JSON.parse(sessionStorage.getItem(key) || "{}") };
    } catch {
      return initial;
    }
  });
  function patch(change) {
    const next = { ...filters, offset: 0, anchor: "", y: 0, ...change };
    set(next);
    sessionStorage.setItem(key, JSON.stringify(next));
  }
  const { notify } = useApp();
  const { q, kind, topic, offset, job } = filters;
  const { alerts, days } = filters;
  const [search, setSearch] = useState(q);
  useEffect(()=>{
    const timer=setTimeout(()=>setSearch(q),250);
    return ()=>clearTimeout(timer);
  },[q]);
  const since = days ? String(Math.floor(Date.now()/60000)*60 - Number(days)*86400) : "0";
  const url = alerts ? "issues/standards?" + new URLSearchParams({q:search,job,since})
    : "issues?" + new URLSearchParams({ q:search, kind, topic, job, since, current: "true" });
  const { data, error } = useQuery({
    queryKey: ["issues", key, url, offset],
    queryFn: () => api(url + "&offset=" + offset),
  });
  useLayoutEffect(() => {
    if (data && filters.anchor) window.scrollTo(0, filters.y);
  }, [!!data]);
  function remember() {
    sessionStorage.setItem(ownerKey(prefs) + ":return", "issues");
    sessionStorage.setItem(
      key,
      JSON.stringify({ ...filters, anchor: "issue", y: scrollY }),
    );
  }
  return (
    <div className="stack rv issue-register">
      <div className="row title">
        <h1>问题库</h1>
        <button
          disabled={!data?.total || search!==q}
          onClick={() =>
            download(url + "&fmt=xlsx", alerts?"规范核查.xlsx":"审查问题清单.xlsx").catch((e) =>
              notify(e.message),
            )
          }
        >
          导出 Excel
        </button>
      </div>
      <section className="panel padded stack">
        <div className="df-tabs">
          <button aria-pressed={!alerts} onClick={()=>patch({alerts:false})}>正式意见</button>
          <button aria-pressed={alerts} onClick={()=>patch({alerts:true,kind:"",topic:""})}>规范核查</button>
        </div>
        <div className="wrap issue-tools">
          <select aria-label="任务创建时间" value={days} onChange={e=>patch({days:e.target.value})}>
            <option value="">全部时间</option>
            {[7,30,90].map(n=><option value={n} key={n}>近 {n} 天</option>)}
          </select>
          <input
            type="search"
            className="df-find"
            aria-label="搜索问题库"
            placeholder={alerts?"搜索报告、规范编号或日期":"搜索报告、问题或说明"}
            value={q}
            onChange={(e) => patch({ q: e.target.value })}
          />
          {!alerts && <select
            aria-label="审查板块"
            value={topic}
            onChange={(e) => patch({ topic: e.target.value })}
          >
            <option value="">全部板块</option>
            {[
              ...new Set(
                [...(data?.topics || sections), topic].filter(Boolean),
              ),
            ].map((s: string) => (
              <option key={s} value={s}>{s} {data?.topicCounts?.[s]}</option>
            ))}
          </select>}
          {!!job && <span>当前报告</span>}
          {(q || kind || topic || job || days) && (
            <button onClick={() => patch({...initial,alerts})}>重置</button>
          )}
        </div>
        <div className="wrap">
          {alerts ? <><span>共 {data?.total ?? "—"} 项，不计入正式意见</span>{data?.frequency?.map(([code,count])=><button key={code} onClick={()=>patch({q:code})}>{code} · {count}</button>)}</> : grades.map((k) => (
            <button
              key={k}
              aria-pressed={kind === k}
              onClick={() => patch({ kind: k })}
            >
              {gradeLabel(k) || "全部"}{" "}
              {data
                ? (k === "未分类"
                    ? data.classificationMissing
                    : k
                      ? data.counts[k]
                      : (Object.values(data.counts) as number[]).reduce(
                          (n: number, x: number) => n + x,
                          Number(data.classificationMissing || 0),
                        )) || 0
                : ""}
            </button>
          ))}
        </div>
      </section>
      {error && <p role="alert">{error.message}</p>}
      {!error && !data && <p>正在读取问题…</p>}
      {data?.items.map((e, i) => {
        if(alerts)return <article className="panel padded stack" key={e.job+"-"+i}>
          <div className="row issue-report"><strong>{e.name}</strong>{!job && <button onClick={()=>patch({job:e.job})}>只看本报告</button>}</div>
          <a className="finding-heading" onClick={remember} href={"#task/"+e.job+"/review/2/"+(e.number?e.number+"/":"")+"issues"}>{e.number}　{e.title}　{e.actual}</a>
          <p>{[e.position,e.period && "试验日期 "+e.period,e.effective && "实施 "+e.effective,e.replaced && "替代 "+e.replaced].filter(Boolean).join(" · ")}</p>
          {e.basis && <small>日期依据　{e.basis}</small>}
        </article>;
        const href =
          "#task/" +
          e.job +
          (/^V51-/.test(e.opinionId)
            ? "/review/" + (e.section || 0) + "/" + e.opinionId
            : "/" + e.idx) +
          "/issues";
        return (
          <article
            className="panel padded stack"
            key={e.job + "-" + e.opinionId}
          >
            {(!i || data.items[i - 1].job !== e.job) && (
              <div className="row issue-report">
                <strong>{e.name}</strong>
                {!job && (
                  <button onClick={() => patch({ job: e.job })}>
                    只看本报告
                  </button>
                )}
              </div>
            )}
            <div className="register-entry">
              <span className="issue-kind" data-kind={e.kind}>
                {e.number ? e.number + ". " : ""}
                {e.gradeLabel || gradeLabel(e.kind)}
              </span>
              <div>
                <a className="finding-heading" href={href} onClick={remember}>
                  {e.title || e.actual}
                </a>
                {e.project && <p>{e.project}</p>}
                {e.actual !== e.title && <p>{e.actual}</p>}
                <small>
                  {e.topic}　
                  <a href={href} onClick={remember}>
                    {e.position || "查看详情"}
                  </a>
                </small>
                {(e.basis ||
                  e.expected ||
                  e.impact ||
                  e.action ||
                  e.reason) && (
                  <details>
                    <summary>核查依据</summary>
                    {[e.basis, e.expected, e.impact, e.action, e.reason].map(
                      (v, i) => v && <p key={i}>{v}</p>,
                    )}
                  </details>
                )}
              </div>
            </div>
          </article>
        );
      })}
      {data && !data.items.length && <p className="empty">{alerts?"暂无匹配的规范提醒":"暂无匹配的问题"}</p>}
      {(offset > 0 || data?.total > 30) && (
        <div className="df-pager">
          <span>共 {data?.total} 条</span>
          <button
            disabled={!offset}
            onClick={() => {
              patch({ offset: offset - 30 });
              window.scrollTo(0, 0);
            }}
          >
            上一页
          </button>
          第 {1 + offset / 30} 页
          <button
            disabled={!data || offset + 30 >= data.total}
            onClick={() => {
              patch({ offset: offset + 30 });
              window.scrollTo(0, 0);
            }}
          >
            下一页
          </button>
        </div>
      )}
    </div>
  );
}
