import {copyText} from "./browserSupport"
import { useState, useRef, useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";
import { Original, SourceLink } from "./Original";
import { ChevronLeft, ChevronRight, X } from "lucide-react";

export function Standards({ audit, focus = "" }) {
  const bundles = audit.sources || [];
  const [query, setQuery] = useState(focus);
  const term = query.trim().toLowerCase();
  const hit = (s) =>
    String(s || "")
      .toLowerCase()
      .includes(term);
  const visible = bundles
    .map((bundle, i) => {
      const sources = (bundle.资料 || []).filter(
        (t) =>
          !term ||
          hit(t.标准号) ||
          t.原文片段?.some((b) => hit(b.出处) || hit(b.原文)),
      );
      if (term && !sources.length) return null;
      return (
        <section key={i}>
          <h4>
            板块 {bundle.板块} · 第 {bundle.组} 组
          </h4>
          {!sources.length && <p>未取得文字片段。</p>}
          {sources.map((item, j) => (
            <details key={item.标准号 + "-" + j} open={!!term || undefined}>
              <summary>{item.标准号 || "规范编号未返回"}</summary>
              {(item.原文片段 || []).map((part, k) => (
                <div key={k}>
                  <b>{part.出处 || "出处未返回"}</b>
                  <p>{part.原文 || "原文未返回"}</p>
                </div>
              ))}
            </details>
          ))}
          {(bundle.缺口 || []).map((g, k) => (
            <p className="r51-gap" key={k}>
              {g}
            </p>
          ))}
        </section>
      );
    })
    .filter(Boolean);
  return (
    <>
      <div className="df51-tools rv-hide">
        <input
          type="search"
          aria-label="查找规范"
          placeholder="规范号、条文或出处"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        {term && <button onClick={() => setQuery("")}>全部规范</button>}
      </div>
      {visible.length ? (
        visible
      ) : (
        <p>{term ? "未找到匹配的规范原文。" : "未取得规范原文。"}</p>
      )}
    </>
  );
}

export function EvidencePane({
  job,
  position,
  locate,
  mode,
  setMode,
  width,
  resize,
  close,
  focus,
  context,
}) {
  const panel = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!panel.current) return;
    if (window.matchMedia("(max-width: 980px)").matches)
      panel.current.scrollIntoView({ block: "start" });
    if (!panel.current.contains(document.activeElement))
      panel.current.focus({ preventScroll: true });
  }, [position, mode, focus]);
  const audit = job.result.professionalReview;
  return (
    <section
      role="complementary"
      ref={panel}
      tabIndex={-1}
      className="rv-hide b2-evidence"
      aria-label="材料对照"
      onKeyDown={(e) => {
        if (e.key === "Escape" && e.currentTarget.contains(e.target as Node))
          close();
      }}
    >
      <div className="df51-tools df51-evidence-head">
        <button aria-pressed={mode === "page"} onClick={() => setMode("page")}>
          原件
        </button>
        <button
          aria-pressed={mode === "standard"}
          onClick={() => setMode("standard")}
        >
          规范原文
        </button>
        <label className="b2-adjust">
          宽度
          <input
            type="range"
            min={33}
            max={62}
            value={width}
            aria-valuetext={width + "%"}
            onChange={(e) => resize(Number(e.target.value))}
          />
        </label>
        <button aria-label="收起对照" title="收起对照" onClick={close}>
          <X size={16} />
        </button>
      </div>
      {mode === "standard" ? (
        <Standards audit={audit} key={focus} focus={focus} />
      ) : (
        <>
          <div className="df51-tools">
            <SourceLink job={job} position={position} label="独立阅读" />
          </div>
          {context && (
            <p className="df51-ref" role="status">
              {context}
            </p>
          )}
          <Original job={job} position={position} locate={locate} />
        </>
      )}
    </section>
  );
}

function format(value) {
  return (
    JSON.stringify(
      value,
      (key, v) => {
        if (
          /^(token|api[_-]?key|authorization|secret|signature|password|callback_url|headers|credential|access_token|cookie|set-cookie|url)$/i.test(
            key,
          )
        )
          return undefined;
        return typeof v === "string"
          ? v
              .replace(/https?:\/\/[^\s"<>]+/gi, "[链接已隐藏]")
              .replace(/Bearer\s+[a-z0-9_.~-]+/gi, "[凭据已隐藏]")
          : v;
      },
      2,
    ) || ""
  );
}

const roles = ["通用", "框架", "技术", "核心", "结论", "分级"];
const phases = {
  connect: "建立连接",
  tls: "TLS 握手",
  sendHeaders: "发送请求头",
  sendBody: "发送请求体",
  waitHeaders: "等待响应头",
  readBody: "读取响应体",
};
const failureStages = {
  ...phases,
  connection: "连接或握手",
  send: "发送请求",
  receive: "接收响应",
  http: "HTTP 响应异常",
  pool: "等待连接池",
  unknown: "无法定位",
};
const errorKinds = {
  timeout: "超时",
  protocol: "协议错误",
  network: "网络异常",
  decode: "解码异常",
  other: "其他异常",
};
function NetworkTrace({ trace }) {
  if (!trace || !Number.isFinite(trace.totalMs)) return null;
  const failure = trace.providerError;
  return (
    <details open>
      <summary>网络传输 · {trace.totalMs} 毫秒</summary>
      {trace.failureStage && (
        <p>
          失败环节　{failureStages[trace.failureStage] || "无法定位"}
          {trace.errorKind && " · " + (errorKinds[trace.errorKind] || "其他异常")}
        </p>
      )}
      {trace.httpStatus && <p>HTTP {trace.httpStatus}</p>}
      {failure && (
        <div style={{ overflowWrap: "anywhere" }}>
          <p>
            {failure.role} · 第 {failure.batch} 批 · {failure.model} · {failure.revision}
          </p>
          {(failure.code || failure.type || failure.param) && (
            <p>供应商错误　{[failure.code, failure.type, failure.param].filter(Boolean).join(" · ")}</p>
          )}
          {!!failure.indicators?.length && <p>响应关键词　{failure.indicators.join("、")}</p>}
          <p>
            请求体 {failure.requestBytes} 字节 · 预计输入 {failure.estimatedInput} Token
            {" · "}图片 {Object.keys(failure.imageSizes || {}).length} 张
          </p>
          {Object.entries(failure.imageSizes || {}).map(([page, size]) => (
            <span key={page}>{page}　{Array.isArray(size) ? size.join(" × ") : "尺寸未知"}　</span>
          ))}
        </div>
      )}
      {trace.providerRequestId && (
        <p style={{ overflowWrap: "anywhere" }}>
          供应商请求号　<code>{trace.providerRequestId}</code>
        </p>
      )}
      {Object.entries(phases).map(([key, title]) =>
        Number.isFinite(trace.phasesMs?.[key]) ? (
          <p key={key}>{title}　{trace.phasesMs[key]} 毫秒</p>
        ) : null,
      )}
      <small>仅列出已采集环节。连接复用时可能没有建连和握手记录。</small>
    </details>
  );
}
function ledgerEntry(e) {
  return (
    <details key={e.seq} data-seq={e.seq}>
      <summary>
        #{e.seq}　{e.stage} · {e.message}　
        {e.stamp ? new Date(e.stamp * 1000).toLocaleString() : ""}
      </summary>
      {e.requestId && <small>请求号　{e.requestId}</small>}
      {e.reserved != null && (
        <>
          <b>预留</b>
          <pre>{format(e.reserved)}</pre>
        </>
      )}
      {e.snapshot != null && (
        <>
          <b>实际输入</b>
          <pre>{format(e.snapshot)}</pre>
        </>
      )}
      {e.reviewResponse != null && (
        <>
          <b>原始回执</b>
          <pre>{format(e.reviewResponse)}</pre>
        </>
      )}
      {e.usage != null && (
        <>
          <b>用量与结算</b>
          <pre>{format(e.usage)}</pre>
        </>
      )}
      {e.httpStatus && <p>HTTP {e.httpStatus}</p>}
    </details>
  );
}

// Only categorical and numeric metadata can enter the clipboard. Never copy arbitrary text from traces.
function diagnostic(group, ordinal, events) {
  const state = group.state;
  const number = (v) =>
    typeof v === "number" && Number.isFinite(v) ? v : undefined;
  return JSON.stringify(
    {
      请求序号: ordinal,
      阶段: roles.includes(group.role) ? group.role : "其他",
      批次: number(state?.batch),
      耗时秒: number(state?.elapsedSeconds),
      状态码: number(state?.httpStatus),
      预留事件: events.filter((e) => e.reserved != null).length,
      输入快照: events.filter((e) => e.snapshot != null).length,
      回执事件: events.filter((e) => e.reviewResponse != null).length,
      用量事件: events.filter((e) => e.usage != null).length,
      结算: ["已结算", "用量未知", "在途", "未结算"].includes(state?.settlement)
        ? state.settlement
        : "待确认",
      输入用量: number(state?.input),
      输出用量: number(state?.output),
    },
    null,
    2,
  );
}

function useTrace(job, offset, requestId = "", enabled = true) {
  const limit = requestId ? 100 : 20;
  const query = new URLSearchParams({
    offset: String(offset),
    limit: String(limit),
  });
  if (requestId) query.set("requestId", requestId);
  else if (!offset) query.set("includeOutputs", "true");
  return useQuery({
    queryKey: [
      "df-trace-v61",
      job.id,
      job.publicationVersion,
      job.plan?.owner,
      requestId,
      offset,
      limit,
    ],
    queryFn: async () => {
      const data = await api(
        "jobs/" + encodeURIComponent(job.id) + "/trace?" + query,
      );
      if (
        data.id !== job.id ||
        data.canTrace !== true ||
        data.offset !== offset ||
        !Array.isArray(data.events) ||
        data.events.length > limit ||
        (requestId && data.events.some((e) => e.requestId !== requestId))
      )
        throw new Error("追溯记录与当前任务不符");
      return data;
    },
    enabled: job.canTrace === true && enabled,
    gcTime: 0,
    staleTime: 0,
    refetchOnMount: "always",
    retry: false,
  });
}

function Pager({ data, move, limit }) {
  return (
    <div className="df51-tools">
      <button
        disabled={!data.offset}
        onClick={() => move(Math.max(0, data.offset - limit))}
      >
        <ChevronLeft />
        上一页
      </button>
      <span>
        {data.events.length
          ? data.offset + 1 + "–" + (data.offset + data.events.length)
          : 0}{" "}
        / {data.total}
      </span>
      <button
        disabled={!data.hasMore}
        onClick={() => move(data.offset + limit)}
      >
        下一页
        <ChevronRight />
      </button>
    </div>
  );
}
function RequestRecord({
  job,
  group,
  ordinal,
  outputs,
  onTimeline,
  locate,
  onIssue,
}) {
  const candidates = (job.display?.issues || []).filter(
    (c) =>
      (group.role === "分级" ||
        c.sectionNo === roles.indexOf(group.role) + 1) &&
      (!group.pages.length ||
        !c.refs?.length ||
        c.refs.some((p) => group.pages.includes(p))),
  );
  const [offset, move] = useState(0);
  const [notice, tell] = useState("");
  const { data, error, isFetching, refetch } = useTrace(job, offset, group.id);
  if (error)
    return (
      <p role="alert">
        当前请求不可读。<button onClick={() => void refetch()}>重试</button>
      </p>
    );
  if (!data || isFetching) return <p role="status">读取请求记录…</p>;
  const events = data.events;
  const state = group.state;
  const outputKey = state?.role + "-" + state?.batch;
  const sameBatch = (job.result.professionalReview.requestStates || []).filter(
    (x) => x.role === state?.role && x.batch === state?.batch,
  );
  const output = sameBatch.length === 1 ? outputs?.[outputKey] : null;
  const diagnosticText = diagnostic(group, ordinal, events);
  const transport = events.find((event) => event.networkTrace)?.networkTrace;
  return (
    <section className="df61-record">
      <div className="df51-tools">
        <b>
          {group.role} · {state?.state || "状态未返回"}
        </b>
        <span>{state?.settlement}</span>
        <button onClick={() => onTimeline(group.events[0])}>定位时间线</button>
        <button
          onClick={async () => {
            try {
              await copyText(diagnosticText);
              tell("已复制脱敏诊断");
            } catch {
              tell("请展开诊断内容并手动复制");
            }
          }}
        >
          复制脱敏诊断
        </button>
        <small role="status">{notice}</small>
      </div>
      <code>Request ID　{group.id}</code>
      <NetworkTrace trace={transport} />
      <details>
        <summary>脱敏诊断内容</summary>
        <pre>{diagnosticText}</pre>
      </details>
      {group.pages.length > 0 && (
        <div className="df51-tools">
          输入页{" "}
          {group.pages.map((p) => (
            <button className="df51-link" key={p} onClick={() => locate(p)}>
              查看 {p}
            </button>
          ))}
        </div>
      )}
      {state && (
        <details>
          <summary>阶段状态与耗时</summary>
          <pre>{format(state)}</pre>
        </details>
      )}
      {events.map(ledgerEntry)}
      {!events.length && <p>未取得对应请求事件。</p>}
      {output != null && (
        <details>
          <summary>解析结果 · {outputKey}</summary>
          <pre>{format(output)}</pre>
        </details>
      )}
      <details>
        <summary>同版交付结果 · {candidates.length} 条候选问题</summary>
        <p>
          交付版本 {job.publicationVersion?.slice(0, 12)}
          　按板块和可用页码对照，不能据此认定请求与问题一一对应。
        </p>
        {!candidates.length && (
          <p>未匹配到正式问题，可对照实际输入与回执排查漏审。</p>
        )}
        {candidates.map((c) => (
          <p key={c.opinionId}>
            <button className="df51-link" onClick={() => onIssue(c)}>
              {c.opinionId}　{c.kind}　{c.title}
            </button>
          </p>
        ))}
      </details>
      {data.total > 100 && <Pager data={data} move={move} limit={100} />}
    </section>
  );
}
function EventTimeline({ job, offset, move, first, seq, onRequest }) {
  const query = useTrace(job, offset, "", offset !== 0);
  const data = offset === 0 ? first : query.data;
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!data || seq == null) return;
    const node = Array.from(
      list.current?.querySelectorAll<HTMLDetailsElement>("details[data-seq]") ||
        [],
    ).find((n) => n.dataset.seq === String(seq));
    if (node) {
      node.open = true;
      node.scrollIntoView({ block: "nearest" });
    }
  }, [data, seq]);
  if (offset && query.error)
    return (
      <p role="alert">
        时间线不可读。<button onClick={() => void query.refetch()}>重试</button>
      </p>
    );
  if (!data || (offset && query.isFetching))
    return <p role="status">读取时间线…</p>;
  return (
    <div ref={list}>
      <Pager data={data} move={move} limit={20} />
      {data.events.map((e) => (
        <div key={e.seq} className="df61-event">
          {ledgerEntry(e)}
          {e.requestId && (
            <button
              className="df51-link"
              onClick={() => onRequest(e.requestId)}
            >
              查看同一请求
            </button>
          )}
        </div>
      ))}
    </div>
  );
}

export function TraceInspector({ job, locate, selected = "", onIssue }) {
  const [view, change] = useState("按请求");
  const [query, search] = useState("");
  const [stage, filterStage] = useState("");
  const [doc, filterDoc] = useState("");
  const [issue, filterIssue] = useState(selected);
  const [pick, choose] = useState("");
  const [offset, move] = useState(0);
  const [seq, focus] = useState<number | null>(null);
  const [listPage, page] = useState(0);
  const { data, error, isFetching, refetch } = useTrace(job, 0);
  useEffect(() => {
    filterIssue(selected);
    page(0);
    choose("");
  }, [selected]);
  if (job.canTrace !== true) return null;
  if (error)
    return (
      <p role="alert">
        无法读取追溯资料。<button onClick={() => void refetch()}>重试</button>
      </p>
    );
  if (!data || isFetching) return <p role="status">正在读取追溯资料…</p>;
  const audit = job.result.professionalReview;
  const cards = job.display?.issues || job.result.findings || [];
  const directory = data.directory || [];
  const byId = new Map<string, any[]>();
  for (const e of directory) {
    if (!e.requestId) continue;
    if (!byId.has(e.requestId)) byId.set(e.requestId, []);
    byId.get(e.requestId)!.push(e);
  }
  const stateIndex = new Map<string, any[]>();
  for (const r of audit.requestStates || []) {
    if (!r.requestId) continue;
    if (!stateIndex.has(r.requestId)) stateIndex.set(r.requestId, []);
    stateIndex.get(r.requestId)!.push(r);
  }
  const groups = Array.from(byId, ([id, events], n) => {
    const states = stateIndex.get(id) || [];
    const state = states.length === 1 ? states[0] : undefined;
    const pages = Array.isArray(state?.images)
      ? state.images.filter(
          (p) => typeof p === "string" && /^\d+\.\d+$/.test(p),
        )
      : [];
    return {
      id,
      events,
      state,
      pages,
      role: state?.role || events[0].stage,
      ordinal: n + 1,
    };
  });
  const card = cards.find((c) => c.opinionId === issue);
  const section =
    card?.sectionNo ||
    (card && audit.sections.findIndex((s) => s.section === card.section) + 1);
  const filter = query.trim().toLowerCase();
  const matches = groups.filter((g) => {
    const stageNo = roles.indexOf(g.role) + 1;
    if (stage && g.role !== stage) return false;
    if (doc && !g.pages.some((p) => p.split(".")[0] === doc)) return false;
    if (
      card &&
      (!section ||
        stageNo !== section ||
        (g.pages.length &&
          card.refs?.length &&
          !card.refs.some((p) => g.pages.includes(p))))
    )
      return false;
    return (
      !filter ||
      [
        g.role,
        g.id,
        job.id,
        job.display?.businessId,
        g.state?.batch,
        ...(g.role === "核心"
          ? (audit.coreRows || [])
              .filter((r) => r.报告组 === g.state?.batch)
              .flatMap((r) => [r.检测项目, r.子项名称])
          : []),
        ...(g.role === "技术"
          ? (audit.modelResults || [])
              .filter((r) => r.组 === g.state?.batch)
              .flatMap((r) => [r.试验项目, r.子项名称])
          : []),
        g.state?.state,
        ...g.pages,
        ...g.events.map((e) => e.seq),
        ...g.pages.map((p) => job.names?.[Number(p.split(".")[0]) - 1]),
      ]
        .join(" ")
        .toLowerCase()
        .includes(filter)
    );
  });
  const chosen = matches.find((g) => g.id === pick);
  const currentPage = Math.min(
    listPage,
    Math.max(0, Math.ceil(matches.length / 12) - 1),
  );
  function reset() {
    page(0);
    choose("");
  }
  function clear() {
    reset();
    filterStage("");
    filterDoc("");
    filterIssue("");
    search("");
  }
  function timeline(e) {
    const idx = Number.isInteger(e.offset)
      ? e.offset
      : directory.findIndex((d) => d.seq === e.seq);
    move(Math.max(0, Math.floor(idx / 20) * 20));
    focus(e.seq);
    change("原始时间线");
  }
  const provenance: [string, unknown][] = [
    [
      "框架与分组",
      {
        页角色: audit.页角色,
        ...(audit.coverage?.dispatch
          ? { 模型关系与实际派发: audit.coverage.dispatch }
          : { 关联范围: audit.关联范围 }),
        记录组: audit.technicalGroups,
      },
    ],
    ["规范检索", audit.sources],
    ["交付字段取证提示", audit.deliveryWarnings],
    [audit.coverage?.schema === 2 ? "原始诊断记录" : "阶段缺口", audit.errors],
    [
      "分级与交付",
      cards.map(
        ({ opinionId, section, kind, classification, title, refs }) => ({
          opinionId,
          section,
          kind,
          classification,
          title,
          refs,
        }),
      ),
    ],
  ];
  return (
    <section className="b2-trace" aria-label="专业事件">
      <div className="df51-tools">
        <strong>专业追溯</strong>
        {["按请求", "原始时间线", "分组与交付"].map((v) => (
          <button key={v} aria-pressed={view === v} onClick={() => change(v)}>
            {v}
          </button>
        ))}
        <button onClick={() => void refetch()}>刷新目录</button>
      </div>
      {view === "按请求" && (
        <>
          <div className="df51-tools df61-search">
            <input
              type="search"
              aria-label="检索请求"
              placeholder="任务号、请求号、项目或页码"
              value={query}
              onChange={(e) => {
                search(e.target.value);
                reset();
              }}
            />
            <select
              aria-label="追溯板块"
              value={stage}
              onChange={(e) => {
                filterStage(e.target.value);
                reset();
              }}
            >
              <option value="">全部阶段</option>
              {roles.map((r, i) => (
                <option key={r} value={r}>
                  {
                    [
                      "通用审查",
                      "框架与规范",
                      "试验过程",
                      "核心数据",
                      "报告结论",
                      "分级",
                    ][i]
                  }
                </option>
              ))}
            </select>
            <select
              aria-label="追溯文书"
              value={doc}
              onChange={(e) => {
                filterDoc(e.target.value);
                reset();
              }}
            >
              <option value="">全部文书</option>
              {(job.names || []).map((name, i) => (
                <option key={i} value={i + 1}>
                  {i + 1} · {name}
                </option>
              ))}
            </select>
            <select
              aria-label="追溯问题"
              value={issue}
              onChange={(e) => {
                filterIssue(e.target.value);
                reset();
              }}
            >
              <option value="">不限问题编号</option>
              {cards.map((c) => (
                <option key={c.opinionId} value={c.opinionId}>
                  {c.opinionId} · {c.title}
                </option>
              ))}
            </select>
            <button onClick={clear}>重置</button>
          </div>
          <small>
            任务 {job.display?.businessId || job.id} · {matches.length}{" "}
            个请求。无编号时可按文书、阶段或页码查找。
          </small>
          {card && (
            <p>
              按板块与已知页码筛出候选请求，关联需核对实际输入。
              <button className="df51-link" onClick={() => onIssue(card)}>
                定位问题
              </button>
            </p>
          )}
          {!matches.length ? (
            <p>未找到匹配的请求。可到原始时间线核查未派发或无请求号的事件。</p>
          ) : (
            <div className="df61-request-layout">
              <div className="df61-request-list">
                {matches
                  .slice(currentPage * 12, currentPage * 12 + 12)
                  .map((g) => (
                    <button
                      key={g.id}
                      aria-pressed={chosen?.id === g.id}
                      onClick={() => choose(g.id)}
                    >
                      <b>
                        {g.role} {g.state?.batch} · {g.events.length} 条事件
                      </b>
                      <code>{g.id}</code>
                      <small>
                        {g.state?.state}　{g.state?.settlement}
                      </small>
                    </button>
                  ))}
                {matches.length > 12 && (
                  <div className="df51-tools">
                    <button
                      disabled={!currentPage}
                      onClick={() => {
                        page(currentPage - 1);
                        choose("");
                      }}
                    >
                      上一组
                    </button>
                    <button
                      disabled={(currentPage + 1) * 12 >= matches.length}
                      onClick={() => {
                        page(currentPage + 1);
                        choose("");
                      }}
                    >
                      下一组
                    </button>
                  </div>
                )}
              </div>
              {chosen ? (
                <RequestRecord
                  key={chosen.id}
                  job={job}
                  group={chosen}
                  ordinal={chosen.ordinal}
                  outputs={data.sectionOutputs}
                  onIssue={onIssue}
                  onTimeline={timeline}
                  locate={locate}
                />
              ) : (
                <p>选择请求，核对预留、实际输入、回执和结算。</p>
              )}
            </div>
          )}
        </>
      )}
      {view === "原始时间线" && (
        <EventTimeline
          job={job}
          offset={offset}
          move={(n) => {
            move(n);
            focus(null);
          }}
          first={data}
          seq={seq}
          onRequest={(id) => {
            clear();
            choose(id);
            page(
              Math.max(
                0,
                Math.floor(groups.findIndex((g) => g.id === id) / 12),
              ),
            );
            change("按请求");
          }}
        />
      )}
      {view === "分组与交付" && (
        <>
          {provenance.map(
            ([label, v]) =>
              v != null && (
                <details key={label}>
                  <summary>{label}</summary>
                  <pre>{format(v)}</pre>
                </details>
              ),
          )}
          {Object.entries(data.sectionOutputs || {}).map(([label, v]) => (
            <details key={label}>
              <summary>解析结果 · {label}</summary>
              <pre>{format(v)}</pre>
            </details>
          ))}
        </>
      )}
    </section>
  );
}
