import { Preparation } from "./Preparation";
import { useState } from "react";
import { Original } from "./Original";
import { Computation, Data, readable } from "./ReviewData";
import { FiveSections, isV4 } from "./FiveSections";
import { BookOpen, Calculator, FileStack, ScrollText } from "lucide-react";

export function Professional({ job, initialIndex, handling = undefined as any }) {
  const v4 = isV4(job),
    r = job.result,
    a = r.professionalReview || {},
    fs = r.findings || [],
    groups = a.receipts ?? a.calculations ?? [],
    pages = r.pages || [];
  const [index, pick] = useState(Math.max(initialIndex, 0)),
    [group, selectGroup] = useState(
      fs[index]?.groupIds?.[0] || groups[0]?.groupId,
    ),
    [tab, choose] = useState(v4 && initialIndex < 0 ? "详细审查" : "问题"),
    [position, locate] = useState<string>(fs[index]?.refs?.[0] || "");
  const issue = fs[index],
    calc = groups.find((g) => g.groupId === group),
    coverage = a.groupCoverage || [];
  function showGroup(id) {
    const g = groups.find((x) => x.groupId === id);
    const address =
      Object.keys(g?.inputs?.原始读数 || {})[0] ||
      g?.位置 ||
      g?.plan?.refs?.[0] ||
      coverage.find((x) => x.groupId === id)?.refs?.[0];
    if (address) locate(address);
    selectGroup(id);
    choose("重算中心");
  }
  function open(i) {
    const f = fs[i];
    pick(i);
    choose("问题");
    if (f?.refs?.[0]) locate(f.refs[0]);
    selectGroup(f?.groupIds?.[0]);
  }
  return (
    <div className="pro-desk rv-hide">
      <section className="panel stack pro-index">
        <h3>
          <FileStack size={16} />
          卷内文书
        </h3>
        {job.names.map((name, i) => (
          <details key={i} open={position.startsWith(i + 1 + ".")}>
            <summary>
              {i + 1}　{name}
            </summary>
            {pages
              .filter((p) => p.file === i)
              .map((p) => {
                const ref = i + 1 + "." + p.page;
                return (
                  <button
                    className={
                      (position + ".").startsWith(ref + ".") ? "soft" : "plain"
                    }
                    key={ref}
                    onClick={() => locate(ref)}
                  >
                    {p.role} · 第 {p.page} 页
                  </button>
                );
              })}
          </details>
        ))}
        <h3>
          <Calculator size={16} />
          试验组
        </h3>
        {(coverage.length ? coverage : groups).map((g, i) => (
          <button
            key={i}
            className={group === g.groupId ? "soft" : "plain"}
            onClick={() => showGroup(g.groupId)}
          >
            {g.groupId}　{g.项目 || g.name || g.plan?.name}　{g.状态 || g.state}
          </button>
        ))}
        <h3>
          <ScrollText size={16} />
          正式意见
          {fs.length || job.state === "已完成" ? " · " + fs.length : "待出具"}
        </h3>
        {fs.map((f, i) => (
          <button
            key={f.opinionId}
            onClick={() => open(i)}
            className={i === index && tab === "问题" ? "soft" : "plain"}
          >
            {f.opinionId}　{f.title}
          </button>
        ))}
      </section>
      <section className="panel pro-original">
        <Original job={job} position={position} locate={locate} />
      </section>
      <section className="panel pro-detail stack">
        <div className="seg">
          {[
            "问题",
            "规范",
            ...(v4 ? ["详细审查"] : []),
            ...(a.preparation || v4 ? ["数据准备"] : []),
            ...(job.plan?.engine === "V5.1" || a.engine === "V5.1" ? [] : ["重算中心"]),
            "执行",
          ].map((k) => (
            <button
              key={k}
              onClick={() => choose(k)}
              className={tab === k ? "active" : ""}
            >
              {k}
            </button>
          ))}
        </div>
        {tab === "详细审查" && <FiveSections job={job} locate={locate} handling={handling} />}
        {tab === "数据准备" && (
          <Preparation audit={a} {...{ locate, showGroup }} />
        )}
        {tab === "问题" &&
          (issue ? (
            <>
              <div className="row">
                <b>
                  {issue.opinionId} · {issue.section}
                </b>
                <span className="tag blue">
                  {issue.classification === "classification_unavailable"
                    ? "未分类"
                    : issue.kind || "未分类"}
                </span>
              </div>
              <h3>{issue.title}</h3>
              <Data
                value={{
                  原文位置: issue.location,
                  actual:
                    v4 && issue.actual === issue.title
                      ? undefined
                      : issue.actual,
                  expected: issue.expected,
                  detail:
                    v4 && issue.detail === issue.title
                      ? undefined
                      : issue.detail,
                  impact: issue.impact,
                  action: issue.action,
                  reason: issue.reason,
                }}
              />
              <div className="wrap">
                {issue.refs?.map((ref) => (
                  <button
                    className={ref === position ? "soft" : ""}
                    key={ref}
                    onClick={() => locate(ref)}
                  >
                    {ref}
                  </button>
                ))}
              </div>
              {issue.basis && <p>{readable(issue.basis)}</p>}
              <button onClick={() => choose("规范")}>
                <BookOpen size={16} />
                查看依据
              </button>
              {issue.groupIds?.map((g) => (
                <button key={g} onClick={() => showGroup(g)}>
                  查看 {g} 计算与原始读数
                </button>
              ))}
            </>
          ) : (
            <p>当前尚未出具正式意见。</p>
          ))}
        {tab === "规范" && (
          <>
            <h3>适用依据</h3>
            {issue?.basis && (
              <p>
                {issue.status}　{readable(issue.basis)}
              </p>
            )}
            {issue?.quote && <blockquote>{issue.quote}</blockquote>}
            {[
              ...new Set([issue?.sourceKey, calc?.sourceKey].filter(Boolean)),
            ].map((key) => (
              <div key={key}>
                <b>{key}</b>
                <Data value={a.sourceExcerpts?.[key]} />
              </div>
            ))}
            <details>
              <summary>全卷规范依据</summary>
              <Data value={a.engine==="V5.1" ? a.sources : a.sourceExcerpts} />
              {a.groups?.map((g, n) => (
                <details key={n}>
                  <summary>技术组 {n + 1} · 规范证据</summary>
                  <Data value={g.证据} />
                </details>
              ))}
            </details>
            <details>
              <summary>版本与替代关系</summary>
              <Data value={a.standardRows ?? a.standards} />
            </details>
          </>
        )}
        {tab === "重算中心" && (
          <>
            {!groups.length && <p>本卷暂无数值工具执行记录。</p>}
            {groups.length > 0 && (
              <select
                aria-label="计算组"
                value={calc?.groupId || ""}
                onChange={(e) => showGroup(e.target.value)}
              >
                <option value="" disabled>
                  选择计算组
                </option>
                {groups.map((g) => (
                  <option key={g.groupId} value={g.groupId}>
                    {g.groupId} · {g.项目 || g.plan?.name}
                  </option>
                ))}
              </select>
            )}
            {coverage
              .filter((g) => g.groupId === group)
              .map((g, i) => (
                <p key={i}>
                  {g.state}　{g.reason}
                </p>
              ))}
            {calc && (
              <>
                <h3>
                  {calc.groupId} · 版本 {calc.version || 1}
                </h3>
                <Computation
                  receipt={calc}
                  locate={locate}
                  showGroup={showGroup}
                />
                {groups
                  .filter((x) =>
                    x.dependencies?.some((d) => d.groupId === group),
                  )
                  .map((x) => (
                    <button
                      key={x.groupId}
                      onClick={() => showGroup(x.groupId)}
                    >
                      被 {x.groupId} · 版本 {x.version || 1} 引用
                    </button>
                  ))}
                <h4>关联意见与对照</h4>
                {fs.map(
                  (f, i) =>
                    f.groupIds?.includes(group) && (
                      <button key={i} onClick={() => open(i)}>
                        {f.opinionId}　{f.title}　{f.actual}
                      </button>
                    ),
                )}
                {a.history?.map((h, i) => (
                  <details key={i}>
                    <summary>版本 {h.version} · 已失效</summary>
                    <p>{h.reason}</p>
                    {h.calculations
                      ?.filter((x) => x.groupId === group)
                      .map((x, n) => (
                        <Computation key={n} receipt={x} />
                      ))}
                  </details>
                ))}
              </>
            )}
          </>
        )}
        {tab === "执行" && (
          <>
            <h3>覆盖与执行记录</h3>
            {!!a.uncovered?.length && (
              <>
                <h4>未覆盖范围</h4>
                <Data value={a.uncovered} />
              </>
            )}
            <Data value={a.groupCoverage || a.coverage} />
            {v4 && (
              <>
                <Data value={a.sections} />
                {!!a.held?.length && (
                  <details>
                    <summary>未发布条目 · 仅供追溯</summary>
                    <Data value={a.held} />
                  </details>
                )}
              </>
            )}
            {job.events?.map((e) => (
              <details key={e.seq}>
                <summary>
                  {e.stage} · {e.message}
                </summary>
                <Data value={e.usage || e.reserved || e.limits} />
                {e.snapshot && <Data value={e.snapshot} />}
                {e.reviewResponse && <Data value={e.reviewResponse} />}
              </details>
            ))}
          </>
        )}
      </section>
    </div>
  );
}
