import { sections as titles } from "./FiveSections";
import { useState, useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, download, refresh, useApp, date } from "./api";
const states = ["未处理", "已确认", "已驳回", "已转整改", "已回复"];
const kinds = ["虚假", "不实", "不规范", "其他", "未分类"];
const sections = {
  ...Object.fromEntries(titles.map((t) => [t, t])),
  通用: "通用审查",
  标准: "规范号及版本审查",
  技术: "试验条件及方法符合性审查",
  数据: "报告核心数据审查",
  结论: "报告结论审查",
};

function Handle({ entry: e, prefs }) {
  const [state, choose] = useState(""),
    [note, edit] = useState(""),
    [assignee, assign] = useState(""),
    [busy, wait] = useState(false);
  const { notify } = useApp();
  const canReply =
    ["已转整改", "已回复"].includes(e.state) &&
    (prefs.role !== "member" || e.responsible === prefs.user);
  const actions = ["admin", "reviewer"].includes(prefs.role)
    ? states.slice(1, 4)
    : [];
  if (canReply) actions.push("回复整改");
  if (e.readOnly) return <small>历史任务只读</small>;
  if (!actions.length) return null;
  async function save(event) {
    event.preventDefault();
    if (
      !state ||
      (["已驳回", "回复整改"].includes(state) && !note.trim()) ||
      busy
    )
      return;
    wait(true);
    try {
      const reply = state === "回复整改";
      await api(
        reply
          ? "handling/" + e.job + "/" + e.idx
          : "jobs/" + e.job + "/decisions/" + e.idx,
        reply
          ? { note }
          : { state, note, ...(state === "已转整改" ? { assignee } : {}) },
        "PUT",
      );
      choose("");
      edit("");
      assign("");
      notify("已保存处理记录");
      refresh();
    } catch {
    } finally {
      wait(false);
    }
  }
  return (
    <form onSubmit={save}>
      <div className="wrap">
        {actions.map((x) => (
          <button
            disabled={busy}
            type="button"
            key={x}
            className={state === x ? "soft" : ""}
            onClick={() => choose(state === x ? "" : x)}
          >
            {{ 已确认: "确认问题", 已驳回: "驳回问题", 已转整改: "转整改" }[
              x
            ] || x}
          </button>
        ))}
      </div>
      {state && (
        <fieldset disabled={busy} className="stack">
          {state === "已转整改" && (
            <>
              <label>
                整改负责人
                {prefs.assignees?.length ? (
                  <select
                    value={assignee}
                    required
                    onChange={(ev) => assign(ev.target.value)}
                  >
                    <option value="">选择本机构账号</option>
                    {prefs.assignees.map((u) => (
                      <option key={u.id} value={u.id}>
                        {u.name}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    value={assignee}
                    required
                    onChange={(ev) => assign(ev.target.value)}
                    placeholder="本机构用户 ID"
                  />
                )}
              </label>
              {prefs.role === "admin" && (
                <small>转整改会授予负责人查看本报告的权限。</small>
              )}
            </>
          )}
          <label>
            {state === "回复整改" ? "整改回复" : "处理说明"}
            <textarea
              value={note}
              onChange={(ev) => edit(ev.target.value)}
              maxLength={1500}
              required={["已驳回", "回复整改"].includes(state)}
            />
          </label>
          <div>
            <button
              className="primary"
              disabled={["已驳回", "回复整改"].includes(state) && !note.trim()}
            >
              保存处理记录
            </button>
          </div>
        </fieldset>
      )}
    </form>
  );
}

export function Issues({ query, prefs }) {
  const [filters, set] = useState({
      topic: "",
      state: "",
      owner: "",
      kind: "",
      mine: false,
    }),
    [offset, move] = useState(0);
  useEffect(() => move(0), [query]);
  function apply(k, v) {
    set({ ...filters, [k]: v });
    move(0);
  }
  const { mine, ...rest } = filters;
  const params = new URLSearchParams({
    ...rest,
    current: "true",
    mine: String(mine),
    q: query,
  });
  const url = "issues?" + params.toString();
  const { data, error, isFetching } = useQuery({
    queryKey: ["issues", url, offset],
    queryFn: () => api(url + "&offset=" + offset),
    refetchInterval: 15000,
  });
  return (
    <div className="stack rv">
      <div className="row title">
        <h1>问题与整改</h1>
        <button
          className="primary"
          disabled={!data?.total}
          onClick={() => download(url + "&fmt=xlsx", "问题与整改.xlsx")}
        >
          导出筛选结果
        </button>
      </div>
      <section className="panel padded stack">
        <div className="rv-fields">
          {[
            ["topic", "审查板块", Object.keys(sections)],
            ["state", "处理状态", states],
            ["owner", "负责人", data?.owners || []],
          ].map(([k, label, opts]: any) => (
            <label key={k}>
              {label}
              <select
                value={filters[k]}
                onChange={(e) => apply(k, e.target.value)}
              >
                <option value="">全部</option>
                {[
                  ...new Set<string>([...opts, filters[k]].filter(Boolean)),
                ].map((t) => (
                  <option key={t} value={t}>
                    {k === "topic"
                      ? titles.includes(t)
                        ? t
                        : "历史 · " + sections[t]
                      : t}
                  </option>
                ))}
              </select>
            </label>
          ))}
          <label>
            <input
              type="checkbox"
              checked={mine}
              onChange={(e) => apply("mine", e.target.checked)}
            />
            仅分派给我
          </label>
        </div>
        <div className="wrap">
          {["", ...kinds].map((k) => (
            <button
              key={k}
              className={filters.kind === k ? "soft" : ""}
              onClick={() => apply("kind", k)}
            >
              {k || "全部分类"}{" "}
              {k && data
                ? (k === "未分类"
                    ? data.classificationMissing
                    : data.counts[k]) || 0
                : ""}
            </button>
          ))}
        </div>
        <small>
          当前有效版本 · 匹配 {data?.total ?? "—"} 条 · 分类未返回{" "}
          {data?.classificationMissing || 0} 条，单独列为未分类
        </small>
        {!!data?.historicalCount && (
          <p>
            另有 {data.historicalCount}{" "}
            条历史意见，未计入当前正式意见。请到原报告或更正版查看历史意见与人工处理。
          </p>
        )}
      </section>
      {error && <p>{error.message}</p>}
      {!data && isFetching && <p>正在读取问题…</p>}
      {data?.items.map((e) => (
        <article className="panel padded stack" key={e.job + "-" + e.opinionId}>
          <div className="row wrap">
            <a href={"#task/" + e.job + (/^V51-/.test(e.opinionId) ? "/review/0/" + e.opinionId : "/" + e.idx)}>
              {e.name} ↗
            </a>
            <small>{date(e.created)}</small>
          </div>
          <div className="wrap">
            {e.classification === "classification_unavailable" || !e.kind ? (
              <span className="tag amber">未分类</span>
            ) : (
              <span className="tag blue">{e.kind}</span>
            )}
            <span>{sections[e.topic] || e.topic}</span>
            <b>{e.title}</b>
          </div>
          {e.actual !== e.title && <p>{e.actual}</p>}
          <details>
            <summary>要求、影响与依据</summary>
            {[
              e.expected,
              e.impact,
              e.action,
              e.basis,
              e.position,
              e.reason,
            ].map(
              (x, i) =>
                x && (
                  <p key={i}>
                    <b>
                      {
                        [
                          "正确要求",
                          "影响",
                          "改法",
                          "依据",
                          "原件位置",
                          "分类理由",
                        ][i]
                      }
                      　
                    </b>
                    {x}
                  </p>
                ),
            )}
          </details>
          <div>
            <span className="tag">{e.state}</span>　{e.responsible}　{e.note}
            {e.response && <p>整改回复　{e.response}</p>}
          </div>
          <Handle entry={e} prefs={prefs} />
        </article>
      ))}
      {data && !data.items.length && (
        <div className="empty">暂无匹配的问题</div>
      )}
      {(offset > 0 || data?.total > 30) && (
        <div className="row">
          <button disabled={!offset} onClick={() => move(offset - 30)}>
            上一页
          </button>
          第 {1 + offset / 30} 页
          <button
            disabled={!data || offset + 30 >= data.total}
            onClick={() => move(offset + 30)}
          >
            下一页
          </button>
        </div>
      )}
    </div>
  );
}
