import { ownerKey } from "./Delivery";
import { Review51 } from "./Review51";
import { Publication } from "./Delivery";
import { CoverageSummary } from "./Preparation";
import { Professional } from "./Professional";
import { Data, Computation, readable } from "./ReviewData";
import { SourceLink } from "./Original";
import {
  FiveSections,
  PendingNotice,
  ReviewProgress,
  isV4,
} from "./FiveSections";
import { useState, useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, download, active, elapsed, money, date, refresh } from "./api";
const sections = {
  通用: "通用审查",
  标准: "规范号及版本审查",
  技术: "试验条件及方法符合性审查",
  数据: "报告核心数据审查",
  结论: "报告结论审查",
};
const kinds = ["虚假", "不实", "不规范", "其他"];
function category(f) {
  return f.classification === "classification_unavailable" ||
    !kinds.includes(f.kind)
    ? "未分类"
    : f.kind;
}
function HistoryStatus({ j, a, fs, professional }) {
  const stopped = ["部分完成", "已取消", "失败"].includes(j.state);
  const only = a.generalOnly ?? j.studio?.generalOnly;
  const completed = [...new Set((a.completed || []).map((x) => x.stage))];
  const failed = j.events?.find((e) => e.category);
  const cause =
    failed?.safeSummary ||
    failed?.category ||
    a.errors?.[0]?.message ||
    j.events?.at(-1)?.message;
  const pending = j.pending;
  if (
    !only &&
    !stopped &&
    !pending?.requests &&
    !(pending?.untyped > 0) &&
    !a.pendingIds?.length
  )
    return null;
  return (
    <section className="panel padded stack" aria-label="出具范围与费用">
      {only && (
        <b>
          仅通用审查 ·
          卷内文书、时间、空栏、标准引用、温湿度及可直接核对的明显错误，未含专业复算。
        </b>
      )}
      {stopped && (
        <>
          <h3>
            {!fs.length
              ? "尚未形成正式审查意见。"
              : "已出具 " + fs.length + " 条正式意见，未审范围不能判定为合格。"}
          </h3>
          <p>已完成批次涉及阶段　{completed.join("、") || "未取得完成记录"}</p>
          {!!a.undispatched?.length && (
            <p>未派发　{readable(a.undispatched)}</p>
          )}
          <p>
            中断原因　{failed?.stage} {cause || "未取得原因"}
          </p>
          <p>
            未出具范围　
            {a.unreviewed?.length
              ? readable(a.unreviewed)
              : a.uncovered?.length
                ? readable(a.uncovered)
                : "未完成阶段及未经确认的意见"}
          </p>
          <p>
            已返回用量 {j.tokens} 词元 · 估算 {money(j.cost)}
          </p>
        </>
      )}
      {!!a.pendingIds?.length && (
        <p>
          暂未发布 {a.pendingIds.length} 条待裁决意见
          {professional && "　" + a.pendingIds.join("、")}
        </p>
      )}
      <PendingNotice pending={pending} />
    </section>
  );
}
export function Handling({ record }) {
  if (!record?.state) return null;
  return (
    <div className="rv-hide">
      <b>人工处理　{record.state}</b>
      {record.responsible && <span> · 负责人 {record.responsible}</span>}
      {record.note && <p>处理说明　{record.note}</p>}
      {record.response && (
        <p>
          整改回复　{record.response}　{record.handled}
        </p>
      )}
    </div>
  );
}
function History({ items }) {
  if (!items?.length) return null;
  return (
    <details className="rv-hide padded">
      <summary>历史意见与人工处理 · {items.length} 条（只读）</summary>
      <p>以下记录保留原处理信息，不计入当前正式意见，不可转整改。</p>
      {items.map((f, i) => (
        <article className="rv-item" key={i}>
          <span className="tag amber">{f.historyStatus}</span>　{f.opinionId}
          <h4>{f.title}</h4>
          {f.actual && <p>原件事实　{readable(f.actual)}</p>}
          {f.expected && <p>正确要求　{readable(f.expected)}</p>}
          {f.detail && <p>{readable(f.detail)}</p>}
          {!!f.refs?.length && <p>原件位置　{readable(f.refs)}</p>}
          <Handling record={f.handling} />
        </article>
      ))}
    </details>
  );
}
function issueCard(f, a, j, selected) {
  return (
    <article
      key={f.opinionId}
      id={selected ? "selected-issue" : undefined}
      className="rv-item"
    >
      <small>
        {f.opinionId} · {sections[f.section] || f.section}
        {f.otherRecord
          ? isV4(j)
            ? " · 其他记录表数据问题"
            : " · 其他情况说明"
          : ""}
      </small>
      <h4>{f.title}</h4>
      {f.location && <p>原文位置　{readable(f.location)}</p>}
      <Handling record={j.decisions?.[f.opinionId]} />
      {!f.kind || f.classification === "classification_unavailable" ? (
        <span className="tag amber">分类未返回</span>
      ) : (
        <p>{f.reason}</p>
      )}
      {[
        ["原件事实", f.actual],
        ["正确要求", f.expected],
        ["说明", f.detail],
        ["影响", f.impact],
        ["改法", f.action],
      ].map(
        ([k, v]) =>
          v &&
          (!isV4(j) || v !== f.title) && (
            <p key={k}>
              <b>{k}　</b>
              {readable(v)}
            </p>
          ),
      )}
      <details>
        <summary>原件位置、规范来源与计算过程</summary>
        {(f.refs || []).map((ref, i) => {
          const row = ref.replace(/\.c\d+$/, "");
          const page = j.result.pages?.find((p) =>
            p.lines?.some((line) => line.id === row),
          );
          const line = page?.lines.find((x) => x.id === row);
          return (
            <p key={i}>
              <SourceLink job={j} position={ref} /> <b>{ref}</b>　
              {page && j.names[page.file]}　{line?.c?.join(" · ")}
            </p>
          );
        })}
        {f.basis && (
          <p>
            {f.status}　{readable(f.basis)}
          </p>
        )}
        {f.sourceKey && f.sourceKey !== f.basis && <p>来源　{f.sourceKey}</p>}
        {f.quote && <blockquote>{f.quote}</blockquote>}
        {a.sourceExcerpts?.[f.sourceKey] && (
          <Data value={a.sourceExcerpts[f.sourceKey]} />
        )}
        {(a.receipts ?? a.calculations)
          ?.filter((x) => f.groupIds?.includes(x.groupId))
          .map((x, i) => (
            <Computation key={i} receipt={x} />
          ))}
      </details>
    </article>
  );
}
function printReport() {
  const nodes = Array.from(
    document.querySelectorAll<HTMLDetailsElement>(
      ".rv-report details:not([open]):not(.r51-log)",
    ),
  );
  nodes.forEach((x) => (x.open = true));
  window.addEventListener(
    "afterprint",
    () => nodes.forEach((x) => (x.open = false)),
    { once: true },
  );
  window.print();
}
export function Detail({ id, jobs, initialIndex, professional, prefs }) {
  const [desk, switchDesk] = useState(professional);
  useEffect(() => switchDesk(professional), [professional]);
  const base = "jobs/" + id;
  const { data: j, error } = useQuery({
    queryKey: ["report", id, prefs.tenant, prefs.id],
    queryFn: () => api(base),
    refetchInterval: (q) => (active(q.state.data) ? 1500 : false),
  });
  const [busy, wait] = useState(false);
  async function cancel() {
    wait(true);
    try {
      await api(base + "/cancel", {});
      refresh();
    } catch {
    } finally {
      wait(false);
    }
  }
  useEffect(() => {
    if (initialIndex >= 0 && j)
      document
        .getElementById("selected-issue")
        ?.scrollIntoView({ block: "center" });
  }, [!!j, initialIndex]);
  if (error || !j) return <p>{error?.message || "读取任务…"}</p>;
  const r = j.result || {},
    a = r.professionalReview || {},
    fs = r.findings || [],
    missing = fs.filter((f) => category(f) === "未分类").length;
  const owner = !j.plan?.owner || prefs.id === j.plan.owner;

  const v4 = isV4(j);
  const is51 = a.engine === "V5.1" || j.plan?.engine === "V5.1";
  const open = professional && desk && !is51;
  return (
    <div className={"rv rv-report stack" + (open ? " review-open" : "")}>
      <div className="df-report-head">
        <a
          className="rv-hide"
          href={
            sessionStorage.getItem(ownerKey(prefs) + ":return") === "cost"
              ? "#cost"
              : "#list"
          }
        >
          ← 返回列表
        </a>
        <div className="row title wrap">
          <h1>{j.name}</h1>
          {is51 && (
            <small>
              {j.state} · {date(j.created)}
            </small>
          )}
          <div className="wrap rv-hide">
            {professional && !is51 && (
              <button onClick={() => switchDesk(!desk)}>
                {desk ? "查看审查报告" : "专业核对"}
              </button>
            )}
            {j.plan?.engine === "V5.1" && active(j)
              ? (owner || prefs.role === "admin") && (
                  <button
                    disabled={busy}
                    onClick={() => {
                      if (confirm("停止后续请求？已发出的请求仍可能产生费用。"))
                        cancel();
                    }}
                  >
                    取消审查
                  </button>
                )
              : !is51 && (
                  <button className="primary" onClick={printReport}>
                    打印 / 保存 PDF
                  </button>
                )}
          </div>
        </div>
      </div>
      {is51 ? null : (
        <p>
          内部审查　{date(j.created)}　{j.state}　
          {a.version && "版本 " + a.version}
        </p>
      )}
      {is51 && j.publicationVersion && (
        <Publication key={j.id} job={j} prefs={prefs} />
      )}
      {j.plan?.inactiveRevision ? (
        <blockquote>本次更正未生效，仅供查阅。原版仍有效。</blockquote>
      ) : j.plan?.supersededBy ? (
        <blockquote>
          历史版本，已失效。
          <a href={"#task/" + j.plan.supersededBy}>打开后续版本</a>
        </blockquote>
      ) : j.plan?.revision ? (
        <p>
          <a href={"#task/" + j.plan.revision}>查看更正任务</a>
        </p>
      ) : null}
      {j.plan?.parent && (
        <p>
          <a href={"#task/" + j.plan.parent}>查看上一版与原始用量</a>
        </p>
      )}
      {active(j) && (
        <div className="panel padded rv-hide">
          <b>{j.events?.at(-1)?.stage || j.state}</b>　
          {professional && (j.events?.at(-1)?.message || "等待执行")} · 已用{" "}
          {elapsed(j)} · 估算 {money(j.cost)}
        </div>
      )}
      {is51 ? null : v4 ? (
        <ReviewProgress job={j} />
      ) : (
        <HistoryStatus j={j} a={a} fs={fs} professional={professional} />
      )}
      <History key={id} items={r.historicalOpinions} />
      {!is51 &&
        !v4 &&
        professional &&
        (Object.keys(a.candidates || {}).length > 0 ||
          a.leadBatches?.length > 0 ||
          a.decisions?.length > 0) && (
          <details className="padded rv-hide">
            <summary>专业过程追溯 · 初稿与裁决（不作为整改依据）</summary>
            <Data value={a.candidates} />
            <Data value={a.withheld} />
            <Data value={a.sections} />
            <Data value={a.pendingDisputes} />
            <Data value={a.leadBatches} />
            <Data value={a.decisions} />
          </details>
        )}
      {open && j.result && (
        <Professional
          handling={Handling}
          job={j}
          initialIndex={initialIndex}
          key={id + ":" + initialIndex}
        />
      )}
      <div className={"stack" + (open ? " print-report" : "")}>
        {is51 &&
          (a.engine === "V5.1" ? (
            <Review51
              job={j}
              selected={fs[initialIndex]?.opinionId}
              Handling={Handling}
              professional={professional}
            />
          ) : (
            <p>{active(j) ? "正在准备审查资料…" : "未取得审查结果。"}</p>
          ))}
        <section className="panel padded stack">
          {!is51 && <h2>一　审查结论</h2>}
          {j.plan?.estimate?.roleConflicts?.length > 0 && (
            <blockquote>
              文书用途与原件标题冲突　{j.plan.estimate.roleConflicts.join("、")}
            </blockquote>
          )}
          {j.plan?.estimate?.unreadable?.length > 0 && (
            <blockquote>
              解析不完整的页面　{j.plan.estimate.unreadable.join("、")}
            </blockquote>
          )}
          {j.studio?.scope?.length > 0 && (
            <blockquote>
              已缩小记录范围，仅选择　{j.studio.scope.join("、")}
            </blockquote>
          )}
          {j.state === "失败" && (
            <blockquote>执行失败　{j.events?.at(-1)?.message}</blockquote>
          )}
          {!is51 && j.state === "部分完成" && (
            <blockquote>
              仅覆盖已完成部分。未执行范围不能判定为合格或无问题。
            </blockquote>
          )}
          {!is51 && (
            <>
              <CoverageSummary audit={a} />
              {!!a.pendingDisputes?.length && (
                <blockquote>
                  未覆盖范围含 {a.pendingDisputes.length}{" "}
                  项未完成复核的内容，未计入成立意见。
                </blockquote>
              )}
              {a.conclusionStatus && <b>结论范围 · {a.conclusionStatus}</b>}
              <p>
                {(a.generalOnly && a.pendingIds?.length
                  ? "仅通用审查，待核实的意见未出具。"
                  : a.summary) ||
                  (active(j)
                    ? "审查进行中，尚未形成结论。"
                    : "本次未取得报告结论。")}
              </p>
              {!v4 && a.conclusion && (
                <div className="rv-fields">
                  {Object.entries({
                    compliance: "实测值达标",
                    validity: "结果有效性",
                    support: "报告结论支撑",
                  }).map(([key, title]) => (
                    <div key={key} className="judgment">
                      <strong>{title}</strong>
                      <p>{a.conclusion[key] || "未取得判断"}</p>
                    </div>
                  ))}
                </div>
              )}
              {a.lookupWarnings?.map((message, i) => (
                <p key={"norm-" + i}>规范检索提示　{message}</p>
              ))}
              {a.errors?.map((x, i) => (
                <blockquote key={i}>
                  {x.stage} {x.batch}　{x.message}
                </blockquote>
              ))}
              {a.uncovered?.length > 0 && (
                <div>
                  未覆盖范围
                  <Data value={a.uncovered} />
                </div>
              )}
              {a.unreviewed?.length > 0 && (
                <div>
                  未审范围
                  <Data value={a.unreviewed} />
                </div>
              )}
            </>
          )}
          {is51 && <PendingNotice pending={j.pending} />}
          <details>
            <summary>费用与用时</summary>
            <div className="wrap">
              <span className={professional ? "" : "for-print"}>
                <b>模型用量 {j.tokens} 词元</b> ·{" "}
                {j.events?.filter((e) => e.reserved).length || 0} 次请求 ·{" "}
                {v4
                  ? (a.technicalGroups?.length ?? a.receipts?.length ?? 0) +
                    " 项技术记录"
                  : (a.tools?.length || 0) + " 次工具调用"}{" "}
                ·{" "}
              </span>
              估算 {money(j.cost)} · {elapsed(j)} · 实际费用以供应商账单为准
            </div>
            <details
              className={is51 ? "r51-log" : professional ? "" : "for-print"}
            >
              <summary>执行记录与模型用量</summary>
              {j.events?.map((e) => (
                <div className="rv-item" key={e.seq}>
                  <small>
                    {date(e.stamp)} · {e.stage}
                  </small>
                  <p>{e.message}</p>
                  {e.usage && (
                    <p>
                      {e.usage.subtask && e.usage.subtask + " · "}
                      {e.usage.model} · 输入 {e.usage.input} · 输出{" "}
                      {e.usage.output} · 其中思考{" "}
                      {e.usage.reasoningTokens ?? "未返回"} · 原图{" "}
                      {e.usage.images?.join("、") || "无"} · {e.usage.seconds}{" "}
                      秒 · 估算 {money(e.usage.cost)}
                    </p>
                  )}
                  {(j.plan?.estimate?.budgetPolicy ||
                    j.plan?.estimate?.measurementOnly) &&
                    e.usage && (
                      <p>
                        {j.plan?.estimate?.measurementOnly ? "隔离模拟 · " : ""}
                        并发等待 {e.usage.poolWaitSeconds ?? 0} 秒
                        {!!e.usage.usageAlerts?.length &&
                          " · " + e.usage.usageAlerts.join("、")}
                        {e.usage.visibleTokens != null &&
                          " · 正文约 " + e.usage.visibleTokens + " Token"}
                        {!!e.usage.budgetAlerts?.length &&
                          " · 超过整卷参考值 " +
                            e.usage.budgetAlerts.join("、")}
                      </p>
                    )}
                  {e.usage?.estimatedInput != null && (
                    <p>
                      预估输入 {e.usage.estimatedInput} · 实际输入{" "}
                      {e.usage.input} · 偏差{" "}
                      {e.usage.inputDelta ??
                        e.usage.input - e.usage.estimatedInput}{" "}
                      词元
                    </p>
                  )}
                  {professional && e.category && (
                    <Data
                      value={{
                        batch: e.batch,
                        category: e.category,
                        httpStatus: e.httpStatus,
                        providerCode: e.providerCode,
                        safeSummary: e.safeSummary,
                        traceId: e.traceId,
                        requestId: e.requestId,
                      }}
                    />
                  )}
                  {e.reserved && <p>预留费用 {money(e.reserved.cost)}</p>}
                  {e.limits && <Data value={e.limits} />}
                </div>
              ))}
            </details>
          </details>
          <details>
            <summary>本卷方案与授权范围</summary>
            {v4 && j.studio?.limits && (
              <p>
                {j.plan?.estimate?.measurementOnly
                  ? "隔离模拟参考值"
                  : j.plan?.estimate?.budgetPolicy
                    ? "整卷参考值（仅提醒）"
                    : "整卷授权上限"}
                　{j.studio.limits.requests} 次 · {j.studio.limits.tokens} Token
                · {j.studio.limits.seconds} 秒 · {money(j.studio.limits.cost)}
              </p>
            )}
            {v4 && j.plan?.estimate?.requestRange && (
              <p>
                提交前预计 {j.plan.estimate.requestRange.join("–")} 次请求 ·{" "}
                {money(j.plan.estimate.cost)}
              </p>
            )}
            <p>
              {j.plan?.estimate?.profileName || "个人方案"} · {j.plan?.mode} ·{" "}
              {j.plan?.images ? "已授权本卷原图" : "未授权发送原图"}
            </p>
          </details>
          <details>
            <summary>文书目录 · {j.names.length} 份</summary>
            {j.names.map((name, i) => (
              <div key={i} className="row">
                <span>
                  <SourceLink
                    job={j}
                    position={String(i + 1) + ".1"}
                    label="查看"
                  />
                  {i + 1}　{name}
                </span>
                <button
                  className="rv-hide"
                  onClick={() => download(base + "/file/" + i, name)}
                >
                  下载原件
                </button>
              </div>
            ))}
          </details>
        </section>
        {!is51 && (
          <>
            <section className="panel padded stack">
              <h2>二　正式审查意见</h2>
              {missing > 0 && (
                <small>
                  {v4 ? "未完成分级" : "分类未返回"} {missing}{" "}
                  条，保留为未分类正式意见。
                </small>
              )}
              {fs.length === 0 && (
                <p>
                  {j.state === "已完成"
                    ? "本次已审范围内未出具问题。"
                    : "尚未出具正式意见。"}
                </p>
              )}
              {[...kinds, "未分类"].map((k) => {
                const items = fs.filter((f) => category(f) === k);
                if (!items.length) return null;
                return (
                  <div key={k}>
                    <h3>
                      {k}　{items.length}
                    </h3>
                    {items.map((f) =>
                      issueCard(f, a, j, fs[initialIndex] === f),
                    )}
                  </div>
                );
              })}
            </section>
            <section className="panel padded stack">
              <h2>三　{v4 ? "五板块核查明细" : "历史核查明细"}</h2>
              {v4 ? (
                <FiveSections job={j} />
              ) : (
                Object.entries(sections).map(([key, label], i) => {
                  const section = a.sections?.find((s) => s.section === key),
                    items = fs.filter((f) => f.section === key);
                  return (
                    <div className="rv-item" key={key}>
                      <h3>
                        {i + 1}　{label}
                        {items.length > 0 &&
                          " · " +
                            items.filter((f) => !f.otherRecord).length +
                            " 条"}
                        {items.some((f) => f.otherRecord) &&
                          "，另有记录独有问题 " +
                            items.filter((f) => f.otherRecord).length +
                            " 条"}
                      </h3>
                      <p>
                        {(a.publicationVersion === 312 ||
                          r.historicalOpinions?.length > 0) &&
                        section?.summary &&
                        ((!a.generalOnly && key !== "结论") ||
                          a.pendingIds?.length)
                          ? items.length
                            ? "已出具意见见下方明细。"
                            : "本板块暂无正式意见，具体范围见审查结论。"
                          : section?.summary ||
                            (a.generalOnly && key !== "通用"
                              ? "本次未选择"
                              : "未取得板块说明")}
                      </p>
                      {section?.uncovered?.length > 0 && (
                        <blockquote>
                          未覆盖　{section.uncovered.join("、")}
                        </blockquote>
                      )}
                      {items
                        .filter((f) => !f.otherRecord)
                        .map((f) => (
                          <p key={f.opinionId}>
                            {f.opinionId}　{f.title}
                          </p>
                        ))}
                      {items.some((f) => f.otherRecord) && (
                        <>
                          <h4>其他情况说明</h4>
                          {items
                            .filter((f) => f.otherRecord)
                            .map((f) => (
                              <p key={f.opinionId}>
                                {f.opinionId}　{f.title}
                              </p>
                            ))}
                        </>
                      )}
                      {key === "数据" &&
                        a.calculations?.map((x, n) => (
                          <details key={n}>
                            <summary>
                              {x.groupId} · {x.plan?.name} · 版本 {x.version}
                            </summary>
                            <Computation receipt={x} />
                          </details>
                        ))}
                    </div>
                  );
                })
              )}
              {a.standards && (
                <details>
                  <summary>版本、实施日期及替代关系</summary>
                  <Data value={a.standards} />
                </details>
              )}
              {a.lookupWarnings?.length > 0 && (
                <blockquote>
                  规范检索说明　{a.lookupWarnings.join("、")}
                </blockquote>
              )}
              {a.tools?.length > 0 && (
                <details className={professional ? "" : "for-print"}>
                  <summary>工具执行记录</summary>
                  <Data value={a.tools} />
                </details>
              )}
              {a.sourceExcerpts && (
                <details>
                  <summary>规范依据明细</summary>
                  <Data value={a.sourceExcerpts} />
                </details>
              )}
              {a.groupCoverage?.length > 0 && (
                <details>
                  <summary>试验组覆盖</summary>
                  <Data value={a.groupCoverage} />
                </details>
              )}
              {a.coverage?.length > 0 && (
                <details>
                  <summary>项目覆盖</summary>
                  <Data value={a.coverage} />
                </details>
              )}
              {a.dependencies && (
                <details className={professional ? "" : "for-print"}>
                  <summary>计算与问题版本</summary>
                  <Data value={a.dependencies} />
                </details>
              )}
              {!v4 && a.completed && (
                <details className={professional ? "" : "for-print"}>
                  <summary>已完成批次</summary>
                  <Data value={a.completed} />
                </details>
              )}
              {a.history?.length > 0 && (
                <details className={professional ? "" : "for-print"}>
                  <summary>更正历史 · 旧版已失效</summary>
                  <Data value={a.history} />
                </details>
              )}
            </section>
          </>
        )}
      </div>
    </div>
  );
}