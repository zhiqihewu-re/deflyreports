import { gradeLabel } from "./reviewLabels";
import { useRef, useState, useEffect } from "react";
import { Standards, EvidencePane, TraceInspector } from "./ReviewEvidence";
import "./review-evidence.css";
import { flushSync } from "react-dom";
import {
  Columns2,
  BookOpen,
  ListTree,
  ChevronRight,
  Search,
  X,
} from "lucide-react";
import { active, money } from "./api";
import { CoverageItems, DispatchRows } from "./CoverageItems";
import { resultScope, sectionGaps } from "./reviewScope";
import { sourceLocation, sourcePageLabel } from "./reviewLabels";

function GapNotice({ audit, index, trace, printed = false, dispatchRows = undefined }) {
  const stage = audit.sections[index];
  if (!trace) {
    return stage?.gaps?.length > 0 ? <p className="r51-gap">本板块有内容待核实。</p> : null;
  }
  if (audit.coverage && stage) return <>
    <p>执行状态 · {stage.state}</p>
    {stage.reviewed?.map((v, i) => <p key={i}>已审范围 · {v}</p>)}
    {stage.gaps.map((v, i) => <p className="r51-gap" key={i}>未判定或待核 · {v}</p>)}
    <DispatchRows rows={dispatchRows} section={index + 1} />
    <CoverageItems status={audit.coverage} section={index + 1} printed={printed} />
    {!!stage.warnings?.length && <details className="r51-log" open={printed || undefined}>
      <summary>系统告警 · {stage.warnings.length} 条</summary>
      {stage.warnings.map((v, i) => <p key={i}>{v}</p>)}
    </details>}
  </>;
  const { logs, visible, summary } = sectionGaps(audit, index);
  return (
    <>
      {summary && <p className="r51-gap">{summary}</p>}
      {visible.map((g, j) => (
        <small className="r51-gap" key={j}>
          {g}
        </small>
      ))}
      {!!logs.length && (
        <details className="r51-log">
          <summary>查看规范检索明细（{logs.length} 项）</summary>
          {logs.map((g, j) => (
            <p key={j}>{g}</p>
          ))}
        </details>
      )}
    </>
  );
}

export function Review51({
  job,
  locate = undefined as any,
  selected = "",
  Handling = undefined as any,
  professional = false,
  initialTab = 0,
  traceOpen = false,
}) {
  return (
    <Workspace
      key={job.id + ":" + professional}
      {...{
        job,
        locate,
        selected,
        Handling,
        professional,
        initialTab,
        traceOpen,
      }}
    />
  );
}

const labels = ["通用审查", "标准规范", "试验过程", "核心数据", "报告结论"];
const kinds = ["虚假", "不实", "不规范", "其他", "未分类"];
const kindOf = (c) =>
  (c.sectionNo || c.classification === "llm") && kinds.includes(c.kind)
    ? c.kind
    : "未分类";
const issueName = (c) => c.title || c.detail || "审查问题";
function Workspace({
  job,
  locate,
  selected,
  Handling,
  professional,
  initialTab,
  traceOpen,
}) {
  const raw = job.result.professionalReview;
  const display = job.display || {};
  const status = display.overviewStatus || display.reviewStatus;
  const a = status?.sections ? { ...raw, coverage: status, sections: status.sections } : raw;
  const standardSummary = display.standardSummary || a.coverage?.standardSummary;
  const groups = standardSummary?.groups || [];
  const notice = display.resultNotice;
  const noIssues = notice?.emptyText || "未返回正式问题。";
  const cards = display.issues || job.result.findings || [];
  const sectionOf = (c) =>
    c.sectionNo || a.sections.findIndex((s) => s.section === c.section) + 1;
  const root = useRef<HTMLElement>(null);
  const last = useRef<HTMLElement | null>(null);
  const [mode, setMode] = useState("");
  const [source, setSource] = useState<string>(
    () => cards.find((c) => c.opinionId === selected)?.refs?.[0] || "",
  );
  const [reference, identify] = useState("");
  const [standard, selectStandard] = useState("");
  const [width, resize] = useState(43);
  const requestedTab =
    Number.isInteger(initialTab) &&
    initialTab >= 1 &&
    initialTab <= 5 &&
    (!a.generalOnly || initialTab === 1)
      ? initialTab
      : 0;
  const [tab, setTab] = useState(
    a.generalOnly && initialTab > 1 ? 1 : requestedTab,
  );
  const [core, setCore] = useState(0);
  const [exceptions, onlyExceptions] = useState(0);
  const scrolls = useRef(new Map<number, number>());
  const beforeCompare = useRef(0);
  const canTrace = professional && job.canTrace === true;
  const [trace, inspect] = useState(traceOpen && canTrace);
  const [directory, toggleDirectory] = useState(traceOpen && canTrace);
  useEffect(() => inspect(traceOpen && canTrace), [traceOpen, canTrace]);
  const [target, jump] = useState("");
  const filters = useRef(new Map<number, [string, string]>());
  const [term, search] = useState("");
  const [kind, classify] = useState("");
  const [printed, print] = useState(false);
  useEffect(() => {
    const before = () => flushSync(() => print(true)),
      after = () => print(false);
    window.addEventListener("beforeprint", before);
    window.addEventListener("afterprint", after);
    return () => {
      window.removeEventListener("beforeprint", before);
      window.removeEventListener("afterprint", after);
    };
  }, []);
  function compare(ref: string, next = "page", context = "") {
    if (!mode) beforeCompare.current = window.scrollY;
    last.current = document.activeElement as HTMLElement;
    setMode(next);
    if (next === "page") {
      setSource(ref);
      identify(context);
    } else selectStandard(ref);
  }
  function close() {
    setMode("");
    requestAnimationFrame(() => window.scrollTo(0, beforeCompare.current));
    if (last.current?.isConnected) last.current.focus();
    else root.current?.querySelector<HTMLElement>(".df51-tabs button")?.focus();
  }
  function show(n: number, key = "") {
    scrolls.current.set(tab, window.scrollY);
    if (!printed && !trace && location.hash.includes("/review/"))
      history.replaceState(
        null,
        "",
        "#task/" +
          job.id +
          "/review/" +
          n +
          (key.startsWith("V51-") ? "/" + key : ""),
      );
    filters.current.set(tab, [term, kind]);
    const prior = filters.current.get(n);
    if (key.startsWith("报告逐项审查-")) onlyExceptions(0);
    setTab(n);
    jump(key);
    search(key ? "" : prior?.[0] || "");
    classify(key ? "" : prior?.[1] || "");
    requestAnimationFrame(() => {
      if (!key && scrolls.current.has(n)) {
        window.scrollTo(0, scrolls.current.get(n)!);
        return;
      }
      const node = key
        ? Array.from(
            root.current?.querySelectorAll<HTMLElement>("[data-b2-row]") || [],
          ).find((x) => x.dataset.b2Row === key)
        : root.current?.querySelector<HTMLElement>(".df51-tabs");
      if (!node) return;
      let container = node.closest("details");
      while (container) {
        container.open = true;
        container = container.parentElement?.closest("details") || null;
      }
      if (key) node.focus({ preventScroll: true });
      const rect = node.getBoundingClientRect();
      if (key || rect.top < 64 || rect.bottom > innerHeight)
        node.scrollIntoView({ block: "start", inline: "nearest" });
    });
  }
  useEffect(() => {
    const card = cards.find((c) => c.opinionId === selected);
    const cardTab = card ? sectionOf(card) : 0;
    if (!card) {
      setTab(a.generalOnly && initialTab > 1 ? 1 : requestedTab);
      return;
    }
    show(
      requestedTab && cardTab !== requestedTab ? cardTab : requestedTab,
      selected,
    );
    if (professional && card?.refs?.length) {
      setSource(card.refs[0]);
      identify(issueName(card));
    }
  }, [selected, professional, requestedTab]);
  const pages = new Set<string>(
    display.modelGroups ? display.scope : [
      ...(job.result.pages || []).map(page => page.file + 1 + "." + page.page),
      ...(a.页角色 || []).map(row => row.页ID),
    ],
  );
  // Each new answer carries its own source. A failed or out-of-order
  // request must not shift an answer onto another report.
  const remaining = [...(display.originals || a.reportSummaries || [])];
  const pairs = (display.opinions || a.conclusions || []).map((answer) => {
    const matches = remaining.filter(
      (x) =>
        (answer.报告编号 || answer.位置) &&
        x.报告编号 === answer.报告编号 &&
        x.原件位置 === answer.位置 &&
        (answer.报告总结论原文 == null ||
          x.报告总结论原文 === answer.报告总结论原文),
    );
    const original =
      matches.length === 1
        ? remaining.splice(remaining.indexOf(matches[0]), 1)[0]
        : answer.报告总结论原文 != null
          ? answer
          : undefined;
    return { original, answer };
  });
  pairs.push(...remaining.map((original) => ({ original, answer: null })));
  const restricted = a.generalOnly || job.studio?.scope?.length > 0;
  const hasCoverage = a.coverage?.schema === 2;
  const coverage = active(job) || hasCoverage ? null : resultScope(a, restricted);
  const sectionIndex = tab - 1;
  const subset =
    !tab || printed ? cards : cards.filter((c) => sectionOf(c) === tab);
  const visibleCards = printed
    ? cards
    : subset.filter(
        (c) =>
          (!kind || kindOf(c) === kind) &&
          (!term.trim() ||
            [
              c.opinionId,
              c.title,
              c.detail,
              c.basis,
              c.location,
              c.category,
              c.section,
              ...(c.refs || []),
            ]
              .join(" ")
              .toLowerCase()
              .includes(term.trim().toLowerCase())),
      );
  function position(text) {
    const refs = display.modelGroups ? [String(text || "").trim()].filter((id) => pages.has(id)) : Array.from(
      new Set(
        (String(text || "").match(/(?<![\d.])\d+\.\d+(?![\d.])/g) || []).filter(
          (p) => pages.has(p),
        ),
      ),
    );
    return (
      <div className="r51-locations">
        <small>{trace ? text : sourceLocation(text, [], display)}</small>
        {links(refs)}
      </div>
    );
  }
  function links(refs, context = "") {
    const list = Array.isArray(refs) ? refs : refs ? [refs] : [];
    return Array.from(new Set<string>(list)).map((ref) => {
      if (typeof ref !== "string") return null;
      const address = ref.match(/^(\d+\.\d+)(?:\.\d+(?:\.c\d+)?)?$/);
      if (!address || !pages.has(address[1]))
        return trace ? <small key={ref}>{ref} · 未匹配到页</small> : null;
      const label = trace ? ref : sourcePageLabel(ref, display);
      if (printed) return <span key={ref}>{label}　</span>;
      return (
        <button
          key={ref}
          className="df51-link"
          title={"查看" + label}
          aria-pressed={
            mode === "page" && ref === source && context === reference
          }
          onClick={() => (locate ? locate(ref) : compare(ref, "page", context))}
        >
          {label}
        </button>
      );
    });
  }
  const records = a.modelResults || [];
  const measures =
    display.core ||
    (a.coreRows || []).map((row) => ({ row, recordIndex: null, issueIds: [] }));
  const grouped =
    display.groups ||
    (a.technicalGroups || []).map((group) => ({
      group,
      calculations: records.filter((r) => r.组 === group.组),
      issueIds: [],
    }));
  const hasRecords =
    display.hasRecords ??
    !!(
      grouped.length ||
      records.length ||
      a.页角色?.some((p) => p.采用角色 === "记录")
    );
  const val = (v) =>
    v == null || v === ""
      ? "未取得"
      : Array.isArray(v)
        ? v.join("、")
        : String(v);
  function rawValue(row) {
    const value = row.记录表原值;
    if (value != null && value !== "") return String(value);
    return ["空白", "原件空白", "不可辨认", "未取得", "未提供"].includes(
      row.原值状态,
    )
      ? row.原值状态
      : "未取得";
  }
  function issueJumps(ids, n) {
    return (ids || [])
      .filter((id) =>
        cards.some((c) => c.opinionId === id && sectionOf(c) === n),
      )
      .map((id) => (
        <button key={id} className="df51-link" onClick={() => show(n, id)}>
          {trace ? id : "查看关联问题"}
        </button>
      ));
  }
  function groupPages(refs, context, whole = false) {
    if (!Array.isArray(refs) || !refs.length) return null;
    const nums = refs.map((p) => String(p).split("."));
    const consecutive = nums.every(
      ([f, n], i) => f === nums[0][0] && +n === +nums[0][1] + i,
    );
    if (display.modelGroups || (!whole && refs.length === 1)) return links(refs, context);
    return (
      <details className="r2-pages">
        <summary>
          {whole
            ? consecutive
              ? "原始记录第" +
                nums[0][1] +
                (refs.length > 1 ? "～" + nums[nums.length - 1][1] : "") +
                "页 · 查看整组原件"
              : "查看整组原件（" + refs.length + "页）"
            : "查看关联记录（" + refs.length + "页）"}
        </summary>
        {links(refs, context)}
      </details>
    );
  }
  function calculation(entry, index) {
    const cross = display.modelGroups ? [] : measures
      .map((m, i) => ({ m, i }))
      .filter(({ m }) => index >= 0 && m.recordIndex === index);
    return (
      <div
        className="df61-calc"
        key={index}
        tabIndex={-1}
        data-b2-row={"记录核算-" + index}
      >
        <b>
          {entry.试验项目 || "项目未返回"}　{entry.子项名称}
          {entry.来源文书ID && <small>来源文书　{entry.来源文书ID}</small>}
          {trace && entry.项目ID && <small>项目 ID　{entry.项目ID}</small>}
        </b>
        <div className="df51-tools">
          <span>记录原值　{rawValue(entry)}</span>
          <span>模型复算　{val(entry.复算结果)}</span>
          {cross.length === 1 && (
            <button
              className="df51-link"
              onClick={() => show(4, "报告逐项审查-" + cross[0].i)}
            >
              查看报告行
            </button>
          )}
        </div>
        {entry.核算说明 && (
          <details>
            <summary>核算说明</summary>
            {entry.核算说明}
          </details>
        )}
        {entry.原件位置 && <small>{trace ? entry.原件位置 : sourceLocation(entry.原件位置, [], display)}</small>}
        {groupPages(entry.来源页, "记录核算 · " + entry.试验项目)}
      </div>
    );
  }
  function groupView({ group: g, calculations, issueIds }, i) {
    const lines = records
      .map((r, n) => ({ r, n }))
      .filter(({ r }) => g.组 != null && r.组 === g.组);
    const entries = lines.length
      ? lines
      : (calculations || []).map((r, n) => ({ r, n: -n - 1 }));
    const abnormal =
      !!issueIds?.length ||
      (g.状态 && !["已返回", "已完成"].includes(g.状态)) ||
      entries.some(({ r }) => r.原值状态 && r.原值状态 !== "有值");
    return (
      <details
        className="df61-group"
        key={i}
        open={printed || abnormal || undefined}
        data-b2-row={"记录简述-" + i}
        tabIndex={-1}
      >
        <summary>
          记录组 {g.组 ?? i + 1}　{g.状态 || "状态未返回"} · {entries.length}{" "}
          项核算 · {issueIds?.length || 0} 条关联问题
        </summary>
        {groupPages(g.页, "记录组 " + g.组, true)}
        <dl>
          {["样品审查", "设备审查", "过程审查", "参数审查"].map((k) => (
            <div key={k}>
              <dt>{k.slice(0, 2)}</dt>
              <dd>
                {!g[k] ? (
                  "未取得说明"
                ) : String(g[k]).length <= 65 ? (
                  val(g[k])
                ) : (
                  <details
                    open={
                      printed ||
                      cards.some(
                        (c) =>
                          issueIds?.includes(c.opinionId) && c.category === k,
                      ) ||
                      undefined
                    }
                  >
                    <summary>
                      {String(g[k]).slice(0, 65)}…
                    </summary>
                    <p>{val(g[k])}</p>
                  </details>
                )}
              </dd>
            </div>
          ))}
        </dl>
        {entries.length > 0 ? (
          entries.map(({ r, n }) => calculation(r, n))
        ) : (
          <p>未取得核算结果。</p>
        )}
        <div className="df51-tools">{issueJumps(issueIds, 3)}</div>
      </details>
    );
  }
  function coreTable() {
    const visibleRow = (m) =>
      printed ||
      !exceptions ||
      (exceptions === 1
        ? !!m.issueIds?.length || m.judgment?.status === "异常"
        : m.judgment?.status === "待核实" && !m.issueIds?.length);
    const columns = [
      [
        "报告技术指标",
        "正确技术要求",
        "报告实测值",
        ...(hasRecords ? ["记录原值"] : []),
        "单项判定",
      ],
      [
        "报告技术指标",
        "正确技术要求",
        "报告实测值",
        "指标填报",
        "实测符合性",
        "单项判定",
      ],
      [
        "报告实测值",
        ...(hasRecords ? ["记录原值", "复算结果"] : []),
        "数据溯源",
        "原件位置",
        "来源页",
      ],
    ][core];
    return (
      <>
        {display.scopeNote && (
          <p className="r51-gap">{display.scopeNote || "记录范围未确认。"}</p>
        )}
        <div className="df51-tools rv-hide">
          {["全部数据", "仅看异常", "待核实"].map((label, j) => (
            <button
              key={label}
              aria-pressed={exceptions === j}
              onClick={() => onlyExceptions(j)}
            >
              {label}
            </button>
          ))}
          <span className="r2-divider" />
          {["综合核查", "指标与判定", "数据溯源"].map((v, j) => (
            <button
              key={v}
              aria-pressed={core === j}
              onClick={() => setCore(j)}
            >
              {v}
            </button>
          ))}
        </div>
        {exceptions > 0 && (
          <p>
            {exceptions === 1 ? "关联正式问题或判断明确异常" : "待核实"}，共{" "}
            {measures.filter(visibleRow).length}{" "}
            行。未唯一关联的问题仍列于表后。
          </p>
        )}
        {!measures.length ? (
          <p>未返回逐项审查数据。</p>
        ) : (
          <div className="rv-scroll">
            <table className="df61-core">
              <thead>
                <tr>
                  <th>检测项目 / 子项</th>
                  {columns.map((k) => (
                    <th key={k}>{k}</th>
                  ))}
                  <th>报告自身 / 问题</th>
                </tr>
              </thead>
              <tbody>
                {measures.map(
                  ({ row: r, recordIndex, issueIds }, i) =>
                    visibleRow(measures[i]) && (
                      <tr
                        key={i}
                        tabIndex={-1}
                        data-b2-row={"报告逐项审查-" + i}
                      >
                        <td>
                          {trace && display.modelGroups && r.报告组 != null && <small>报告批次 {r.报告组}</small>}
                          <strong>{val(r.检测项目)}</strong>
                          {r.子项名称 && <small>{r.子项名称}</small>}
                          <details open={printed || undefined}>
                            <summary>逐项明细</summary>
                            {Object.entries(r).map(([k, v]) => (
                              <p key={k}>
                                {k}　{val(v)}
                              </p>
                            ))}
                            {links(r.来源页, "核心数据 · " + r.检测项目)}
                          </details>
                          {hasRecords &&
                            Number.isInteger(recordIndex) &&
                            records[recordIndex] && (
                              <button
                                className="df51-link"
                                onClick={() =>
                                  show(3, "记录核算-" + recordIndex)
                                }
                              >
                                查看记录
                              </button>
                            )}
                        </td>
                        {columns.map((k) => (
                          <td key={k}>
                            {k === "数据溯源" ? (
                              <details>
                                <summary>{measures[i].judgment?.trace}</summary>
                                {val(r.错录核对)}
                              </details>
                            ) : k === "来源页" ? (
                              links(r[k], "核心数据 · " + r.检测项目)
                            ) : (
                              val(r[k])
                            )}
                          </td>
                        ))}
                        <td>
                          <span>{measures[i].judgment?.report}</span>
                          {core !== 2 &&
                            measures[i].judgment?.pending?.includes(
                              "错录核对",
                            ) && (
                              <small>溯源 · {measures[i].judgment.trace}</small>
                            )}
                          {measures[i].judgment?.abnormal?.map((k) => (
                            <details key={k} className="r2-bad">
                              <summary>{k}异常</summary>
                              {val(r[k])}
                            </details>
                          ))}
                          {issueJumps(issueIds, 4)}
                        </td>
                      </tr>
                    ),
                )}
              </tbody>
            </table>
          </div>
        )}
      </>
    );
  }
  function standardGroup({ code, rows }, i) {
    return (
      <details className="v-standard-group" open={trace || undefined} key={i} tabIndex={-1} data-b2-row={"规范版本核查-" + i}>
        <summary>{code || "规范号未提供"}{trace && ` · ${rows.length} 条范围核查明细`}</summary>
        {code && !printed && !locate && (
          <button className="df51-link" onClick={() => compare(code, "standard")}>对照规范原文</button>
        )}
        <div className="rv-scroll">
          <table>
            <thead><tr>
              {trace && <th>核查范围</th>}<th>文书位置</th><th>试验日期</th><th>版本核查结果</th>
              <th>适用版本</th><th>实施日期</th><th>替代日期</th>{trace && <th>日期依据</th>}
            </tr></thead>
            <tbody>
              {rows.map((row, n) => (
                <tr key={n}>
                  {trace && <td>{row.范围 || row.批次 || "未提供"}
                    {row.批次 && row.范围 && row.批次 !== row.范围 && <small>批次 {row.批次}</small>}
                  </td>}
                  <td>{row.来源页?.length ? links(row.来源页, code) : "未提供"}</td>
                  <td>{trace ? row.同组试验日期 || "—" :
                    String(row.同组试验日期 || "").replace(/(^|、)\d+\.\d+\s+(?=\d{4}-)/g, "$1") || "—"}</td>
                  <td>{row.核查结果 || "未提供"}</td>
                  <td>{row.检索适用规范号 || "—"}</td>
                  <td>{row.实施日期 || "—"}</td>
                  <td>{row.替代日期 || "—"}</td>
                  {trace && <td>{row.日期依据 || "—"}</td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    );
  }
  function issue(c, ordinal) {
    const originalPosition = c.original?.原件位置;
    const positionText = Array.isArray(originalPosition)
      ? originalPosition.join("、")
      : originalPosition;
    const group = display.modelGroups ? !!c.scope?.length && !!c.refs?.length && !c.refs.includes(positionText) :
      !!c.scope?.length &&
      !!c.refs?.length &&
      !c.refs.some((ref) =>
        String(positionText || "")
          .match(/(?<![\d.])\d+\.\d+(?![\d.])/g)
          ?.includes(ref),
      );
    const idx = sectionOf(c) - 1;
    const publicLocation = sourceLocation(c.location, [], display);
    const bare =
      !group && Array.isArray(c.refs) && c.location === c.refs.join("、");
    return (
      <article
        key={c.opinionId}
        tabIndex={-1}
        data-b2-row={c.opinionId}
        id={c.opinionId === selected ? "selected-issue" : undefined}
      >
        <div className="df51-id">
          {trace && <code>
            {ordinal + 1}. {c.opinionId}
          </code>}
          <span>{gradeLabel(kindOf(c))}</span>
        </div>
        <div className="df51-fact">
          <strong>{c.title}</strong>
          {c.detail && c.detail !== c.title && <p>{c.detail}</p>}
          {idx === 0 && (c.reason || c.original?.原因) && (
            <p>原因　{c.reason || c.original?.原因}</p>
          )}
          {idx === 0 && renderCitations(c)}
          {trace && idx === 2 && c.original?.项目ID && <small>项目 ID　{c.original.项目ID}</small>}
          {trace && idx === 2 &&
            grouped.map(
              (g, n) =>
                g.issueIds?.includes(c.opinionId) && (
                  <button
                    key={n}
                    className="df51-link"
                    onClick={() => show(3, "记录简述-" + n)}
                  >
                    记录组 {g.group.组}
                  </button>
                ),
            )}
          {idx === 3 && !display.modelGroups &&
            measures.map(
              (m, n) =>
                m.issueIds?.includes(c.opinionId) && (
                  <button
                    key={n}
                    className="df51-link"
                    onClick={() => show(4, "报告逐项审查-" + n)}
                  >
                    查看对应检测项目
                  </button>
                ),
            )}
          {c.basis && <p className="df51-basis">依据　{c.basis}</p>}
          {c.category && <small>{c.category}</small>}
          {Handling && <Handling record={job.decisions?.[c.opinionId]} />}
        </div>
        <div className="df51-refs">
          {!tab && !printed && idx >= 0 && (!a.generalOnly || idx === 0) ? (
            <button
              className="df51-link"
              onClick={() => show(idx + 1, c.opinionId)}
            >
              {labels[idx] || c.section}
              <ChevronRight size={14} />
            </button>
          ) : (
            <small>{c.section}</small>
          )}
          {!bare && (trace || publicLocation || group || !c.refs?.length) && (
            <small>
              {(trace ? c.location : publicLocation) ||
                (group ? "查看关联原件" : !c.refs?.length && "位置未提供")}
            </small>
          )}
          <div className="df51-tools">{links(c.refs, issueName(c))}</div>
        </div>
      </article>
    );
  }
  function renderCitations(c) {
    const quotes = c.quotes || c.original?.引文 || c.original?.原文引文;
    if (!quotes) return null;
    const rows = (Array.isArray(quotes) ? quotes : [quotes]).filter(
      (q) => typeof q === "string" || q?.原文 || q?.text,
    );
    if (!rows.length) return null;
    return (
      <div className="df61-quotes">
        {rows.map((q, i) => (
          <blockquote key={i}>
            {typeof q === "string" ? q : q.原文 || q.text}
            {q?.位置 && position(q.位置)}
          </blockquote>
        ))}
      </div>
    );
  }
  const outline = (title, rows, n, label) =>
    tab === n &&
    rows?.length > 0 && (
      <details open>
        <summary>
          {title} · {rows.length}
        </summary>
        {rows.map((row, i) => (
          <button key={i} onClick={() => show(n, title + "-" + i)}>
            {trace && (i + 1) + "　"}{label(row)}
          </button>
        ))}
      </details>
    );
  const pending = (a.requestStates || []).filter(
    (r) => r.settlement === "用量未知",
  );
  return (
    <section
      ref={root}
      className={"review51 df51" + (mode ? " df51-split" : "")}
      style={
        mode
          ? { gridTemplateColumns: "minmax(0, 1fr) minmax(0, " + width + "%)" }
          : undefined
      }
    >
      <div className="df51-main">
        {a.generalOnly && (
          <p role="status">
            {initialTab > 1 ? "所选板块不在审查范围内，已显示通用审查。" : ""}
            本次仅开展通用审查。
          </p>
        )}
        <div className="df51-tools df51-actions rv-hide">
          {!locate && (
            <>
              <button
                aria-pressed={mode === "page"}
                onClick={() =>
                  mode === "page"
                    ? close()
                    : compare(source || Array.from(pages.keys())[0] || "")
                }
              >
                <Columns2 />
                原件对照
              </button>
              {!a.generalOnly && (
                <button
                  aria-pressed={mode === "standard"}
                  onClick={() =>
                    mode === "standard" ? close() : compare("", "standard")
                  }
                >
                  <BookOpen />
                  规范对照
                </button>
              )}
            </>
          )}
          <button
            disabled={!!mode}
            aria-expanded={directory && !mode}
            onClick={() => toggleDirectory(!directory)}
          >
            <ListTree />
            {directory && !mode ? "收起目录" : "展开目录"}
          </button>
          {canTrace && (
            <button aria-expanded={trace} onClick={() => inspect(!trace)}>
              专业追溯
            </button>
          )}
          {!job.publicationVersion && !active(job) && (
            <a href={"/api/jobs/" + job.id + "/review.xlsx"} download>
              导出审查明细
            </a>
          )}
        </div>
        {trace && canTrace && (
          <div className="rv-hide">
            <TraceInspector
              job={job}
              selected={selected}
              locate={(ref) => (locate ? locate(ref) : compare(ref))}
              onIssue={(c) => show(sectionOf(c), c.opinionId)}
            />
          </div>
        )}
        <div
          className="df51-tabs rv-hide"
          role="navigation"
          aria-label="审查板块"
        >
          <button aria-pressed={!tab} onClick={() => show(0)}>
            全部问题 <span>{cards.length}</span>
          </button>
          {a.sections.map((s, i) =>
            a.generalOnly && i > 0 ? null : (
              <button
                key={i}
                onClick={() => show(i + 1)}
                aria-pressed={tab === i + 1}
              >
                {labels[i] || s.section}{" "}
                <span>
                  {!hasCoverage && i === 2 && ["none", "excluded"].includes(display.recordScope)
                    ? "未开展"
                    : s.state === "已完成" && !s.gaps?.length
                      ? cards.filter((c) => sectionOf(c) === i + 1).length
                      : (s.state === "已完成"
                          ? a.coverage ? "待核 " + s.gaps.length : "范围不足"
                          : s.state === "未执行"
                            ? "尚未执行"
                            : s.state || "未取得回执") +
                        (s.count ? " · " + s.count : "")}
                </span>
              </button>
            ),
          )}
        </div>
        <div
          className={
            "df51-reading" + (directory && !mode ? " df51-indexed" : "")
          }
        >
          {directory && !mode && (
            <div
              role="navigation"
              aria-label="卷内目录"
              className="rv-hide df51-outline"
            >
              <b>问题目录</b>
              {subset.map((c) => (
                <button
                  key={c.opinionId}
                  onClick={() => show(tab, c.opinionId)}
                >
                  {issueName(c)}
                </button>
              ))}
              {outline("规范版本核查", groups, 2, (r) => r.code)}
              {trace && outline("记录简述", grouped, 3, (r) => "记录组 " + r.group.组)}
              {outline(
                "记录核算",
                records,
                3,
                (r) => r.试验项目 + " " + r.子项名称,
              )}
              {outline(
                "报告逐项审查",
                measures,
                4,
                (r) => r.row.检测项目 + " " + r.row.子项名称,
              )}
            </div>
          )}
          <div className="df51-body">
            {!printed && !!tab && (
              <div className="df51-status">
                <b>
                  {a.sections[sectionIndex]?.section} ·{" "}
                  {!hasCoverage && tab === 3 &&
                  ["none", "excluded"].includes(display.recordScope) ? (
                    "未开展 · 记录不在审查范围"
                  ) : (
                    <>
                      {a.sections[sectionIndex]?.state}　·　
                      {cards.filter((c) => sectionOf(c) === tab).length}{" "}
                      项正式问题
                    </>
                  )}
                </b>
                {trace && (tab !== 3 || hasRecords) && (
                  <small>{a.sections[sectionIndex]?.progress}</small>
                )}
                {trace && coverage?.notes[sectionIndex] && (
                  <p>{coverage.notes[sectionIndex]}</p>
                )}
                <GapNotice audit={a} dispatchRows={display.dispatchRows} index={sectionIndex} trace={trace} />
              </div>
            )}
            {tab !== 0 && subset.length > 0 && <h3>正式问题与依据</h3>}
            {subset.length > 0 && (
              <div className="df51-tools df51-filters rv-hide">
                <label>
                  <Search size={15} />
                  <input
                    type="search"
                    aria-label="搜索问题"
                    placeholder={trace ? "编号、内容或页码" : "搜索问题内容"}
                    value={term}
                    onChange={(e) => search(e.target.value)}
                  />
                </label>
                <select
                  aria-label="问题分类"
                  value={kind}
                  onChange={(e) => classify(e.target.value)}
                >
                  <option value="">全部分类</option>
                  {kinds.map((k) => (
                    <option key={k} value={k}>
                      {gradeLabel(k)} · {subset.filter((c) => kindOf(c) === k).length}
                    </option>
                  ))}
                </select>
                <small aria-live="polite">
                  {visibleCards.length} / {subset.length} 项
                </small>
                {(term || kind) && (
                  <button
                    className="df51-link"
                    onClick={() => {
                      search("");
                      classify("");
                    }}
                  >
                    <X size={14} />
                    清除筛选
                  </button>
                )}
              </div>
            )}
            <section className="review51-issues" aria-label="正式问题">
              {visibleCards.map(issue)}
              {!visibleCards.length && (!tab || term || kind) && (
                <p>
                  {term || kind
                    ? "未找到匹配的问题。"
                    : active(job)
                      ? "尚未出具正式问题。"
                      : noIssues}
                </p>
              )}
            </section>
            {a.sections.map((s, i) =>
              a.generalOnly && i > 0 ? null : (
                <section
                  key={s.section}
                  data-section={i + 1}
                  hidden={!printed && i !== sectionIndex}
                >
                  {printed && (
                    <>
                      <h3>
                        {labels[i]} · {s.state}
                      </h3>
                      <GapNotice audit={a} dispatchRows={display.dispatchRows} index={i} trace={trace} printed />
                    </>
                  )}
                  {i === 0 && !cards.some((c) => sectionOf(c) === 1) && (
                    <>
                      <p>
                        {active(job)
                          ? "尚未出具通用问题。"
                          : !cards.length ? noIssues : "通用板块未返回正式问题。"}
                      </p>
                      {trace && (display.documents?.length ? (
                        display.documents.map((d, j) => (
                          <p key={j}>
                            {d.name}　
                            {Array.isArray(d.roles)
                              ? d.roles.join("、")
                              : d.roles}
                            　已选{" "}
                            {Array.isArray(d.selected)
                              ? d.selected.length
                              : d.selected}{" "}
                            /{" "}
                            {Array.isArray(d.pages) ? d.pages.length : d.pages}{" "}
                            页
                          </p>
                        ))
                      ) : (
                        <p>
                          已登记页面 {pages.size} 页　{coverage?.overview || ""}
                        </p>
                      ))}
                    </>
                  )}
                  {i === 1 && (
                    <>
                      <p className="v-standard-summary">{standardSummary?.text || "未返回规范核查摘要。"}</p>
                      <h4>正确适用规范</h4>
                      {(display.applicableStandards ?? a.applicableStandards)?.length
                        ? (display.applicableStandards ?? a.applicableStandards).map((row, i) => (
                          <details key={i}>
                            <summary>{row.规范编号} · {row.用途} · {row.适用范围}</summary>
                            <p>{row.出处}</p>
                            <blockquote>{row.原文引文}</blockquote>
                            {links(row.来源页, "受审材料位置")}
                          </details>
                        ))
                        : <p>未取得经规范原文确认的适用规范。</p>}
                      {display.referenceNotes?.map((note, n) => (
                        <div className="r51-gap" key={n}>
                          <b>{note.purpose}</b> · {note.original}
                          {note.evidence.map((v, k) => <p key={k}>{v}</p>)}
                          {links(note.pages, "规范号原文 · " + note.original)}
                        </div>
                      ))}
                      {trace && !hasCoverage && display.technicalGaps?.map((g, i) => (
                        <p className="r51-gap" key={i}>
                          {g}
                        </p>
                      ))}
                      {groups.map(standardGroup)}
                      {!standardSummary && a.standardRows?.map((row, n) =>
                        standardGroup({ code: row.规范编号, rows: [row] }, n)
                      )}
                      {trace && <details>
                        <summary>技术依据检索记录 · 与版本核查分列</summary>
                        <Standards audit={a} />
                      </details>}
                    </>
                  )}
                  {i === 2 &&
                    (!hasRecords ? (
                      <p>{display.scopeNote || (display.modelGroups ? "未返回记录核算明细。" : "未取得记录范围。")}</p>
                    ) : trace ? (
                      <>
                        {!grouped.length && <p>未返回可展示的记录组。</p>}
                        {grouped.map(groupView)}
                        {records.map(
                          (r, n) =>
                            !grouped.some(
                              (x) => x.group.组 != null && x.group.组 === r.组,
                            ) && calculation(r, n),
                        )}
                      </>
                    ) : (
                      <>
                        {["样品审查", "设备审查", "过程审查", "参数审查"].map(key => {
                          const summaries = [...new Set<string>(grouped.map(({ group }) => group[key]).filter(Boolean))];
                          return summaries.length > 0 && <p key={key}><b>{key}</b>　{summaries.join(" ")}</p>;
                        })}
                        {records.length > 0 && <details>
                          <summary>查看试验核算明细</summary>
                          {records.map(calculation)}
                        </details>}
                      </>
                    ))}
                  {i === 3 && coreTable()}
                  {i === 4 && !pairs.length && (
                    <p>{active(job) ? "审查进行中。" : "未取得结论审查意见。"}</p>
                  )}
                  {i === 4 &&
                    pairs.map(({ original, answer }, j) => (
                      <div
                        className="df51-conclusions"
                        key={j}
                        tabIndex={-1}
                        data-b2-row={"conclusion-" + j}
                      >
                        <section>
                          <h4>原报告总结论　{original?.报告编号}</h4>
                          <p>{original?.报告总结论原文 || "未取得对应原文"}</p>
                          <p>
                            限定条件　{original?.结论附注及限定条件 || "未返回"}
                          </p>
                          {original &&
                            position(original.原件位置 || original.位置)}
                        </section>
                        <section>
                          <h4>结论审查意见　{answer?.类型}</h4>
                          {answer ? (
                            <>
                              <b>{answer.报告编号}</b>
                              <p>{answer.内容 || "未返回明确意见"}</p>
                              {position(answer.位置)}
                            </>
                          ) : (
                            <p>
                              {active(job)
                                ? "尚未返回。"
                                : "未取得对应结论回执。"}
                            </p>
                          )}
                        </section>
                      </div>
                    ))}
                </section>
              ),
            )}
          </div>
        </div>
        {!a.generalOnly && locate && (
          <details>
            <summary>规范原文与出处</summary>
            <Standards audit={a} />
          </details>
        )}
        {trace && !!pending.length && (
          <p className="r51-gap">{pending.length} 次请求用量未知，保留预留。</p>
        )}
        {trace && <details className="df51-cost">
          <summary>
            执行与费用　{a.settlementStatus || "待确认"} · {money(job.cost)}
          </summary>
          <p>分级 {a.classificationStatus || "未返回"}</p>
          {hasCoverage && <p>覆盖版本　{a.coverage.version}</p>}
          {hasCoverage && !!a.errors?.length && <p>原始诊断记录</p>}
          {(a.errors || []).map((e, i) => (
            <p key={i}>
              {e.stage} {e.batch}　{e.message}
            </p>
          ))}
          {(a.requestStates || []).map((r, i) => (
            <p key={i}>
              {r.role} {r.batch}　{r.state} {r.settlement}　
              {r.elapsedSeconds == null ? "" : r.elapsedSeconds + " 秒"}　
              {r.reason}
            </p>
          ))}
        </details>}
      </div>
      {mode && !locate && (
        <EvidencePane
          job={job}
          position={source}
          locate={(ref) => {
            setSource(ref);
            identify("");
          }}
          focus={standard}
          context={reference}
          {...{ mode, setMode, width, resize, close }}
        />
      )}
    </section>
  );
}

