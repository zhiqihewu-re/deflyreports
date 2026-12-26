import { readable, Data } from "./ReviewData";

export function CoverageSummary({ audit }) {
  if (audit.engine === "V5.1") return null;
  if (audit.engine === "V4.0") {
    if (audit.generalOnly) return null;
    const receipts = audit.receipts || [];
    return (
      <div className="judgment">
        技术回执 {receipts.length} 项 · 有效{" "}
        {receipts.filter((x) => x.有效).length} 项 · 异常或待核{" "}
        {receipts.filter((x) => !x.有效).length} 项。统计限于已取得回执。
      </div>
    );
  }
  return null;
}

export function Preparation({ audit, locate, showGroup }) {
  const prep = audit.preparation;
  if (audit.engine === "V5.1") return null;
  if (audit.engine === "V4.0")
    return (
      <>
        <CoverageSummary audit={audit} />
        {audit.receipts?.map((r, i) => (
          <div key={i}>
            <button onClick={() => showGroup(r.groupId)}>
              {r.groupId} · {r.项目} · {r.状态}
            </button>
            {r.位置 && (
              <button onClick={() => locate(r.位置)}>
                {r.位置}　记录值 {readable(r.记录值)}
              </button>
            )}
            <Data
              value={{
                原始值及位置: r.原始值及位置,
                试件: r.试件,
                条件: r.条件,
              }}
            />
          </div>
        ))}
        <h4>记录页与试验组</h4>

        {audit.groups?.map((g, n) => (
          <details key={n}>
            <summary>
              组 {n + 1} · {(g.记录页 || []).join("、")}
            </summary>
            {[...(g.记录页 || []), ...(g.附件页 || [])].map((ref) => (
              <button key={ref} onClick={() => locate(ref)}>
                {ref}
              </button>
            ))}
            <Data
              value={{
                试验: g.试验,
                关联说明: g.关联说明,
                未解决: g.回执?.未解决,
                本地补查: g.补查结果,
              }}
            />
          </details>
        ))}
        <Data value={prep || audit.groupCoverage} />
        <h4>未覆盖范围</h4>
        <Data
          value={
            audit.sections?.find((x) => x.section === "独立技术审查")?.gaps
          }
        />
      </>
    );
  return <details><summary>历史数据准备记录 · 只读</summary><Data value={prep} /></details>;
}
