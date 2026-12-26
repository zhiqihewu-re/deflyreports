import { Review51 } from "./Review51";
import { readable, Computation } from "./ReviewData";
import { SourceLink } from "./Original";
import { money, active } from "./api";

export const sections = [
  "通用审查",
  "规范号审查",
  "独立技术审查",
  "报告核心数据审查",
  "报告结论审查",
];
export const isV4 = (j) =>
  [j.plan?.engine, j.result?.professionalReview?.engine].some((v) => ["V4.0", "V5.0", "V5.1"].includes(v));

function conclusionLabel(c) {
  return c?.审查结果 === "依据不足" ? "依据不足 · 待核" : c?.审查结果 || "未取得";
}

export function PendingNotice({ pending }) {
  return (
    <>
      {!!pending?.requests && (
        <blockquote>
          待结算 {pending.requests} 次 · 预留 {pending.tokens} 词元、
          {money(pending.cost)}，实际扣费未知。
        </blockquote>
      )}
      {pending?.untyped > 0 && (
        <blockquote>旧格式待核记录 {pending.untyped} 项，金额未确认</blockquote>
      )}
    </>
  );
}

export function ReviewProgress({ job }) {
  const a = job.result?.professionalReview || {},
    pending = job.pending,
    scope = job.studio?.scope;
  return (
    <section className="panel padded stack" aria-label="五板块执行状态">
      <b>
        {job.plan?.engine || "V4.0"} ·{" "}
        {a.generalOnly || job.studio?.generalOnly || job.plan?.mode === "仅通用"
          ? "仅通用审查 · 未执行完整五板块"
          : scope?.length
            ? "限定记录页范围"
            : "五板块审查"}
      </b>
      <div className="v4-progress">
          {sections.map((name, i) => {
          const stage = a.sections?.find((x) => x.section === name);

          const stages = [
            ["通用"],
            ["规范号"],
            ["框架", "技术"],
            ["核心"],
            ["结论"],
          ][i];
          const inProgress =
            active(job) && job.events?.some((e) => stages.includes(e.stage));
          const excluded =
            (a.generalOnly ||
              job.studio?.generalOnly ||
              job.plan?.mode === "仅通用") &&
            i > 0;
          return (
            <div className="judgment" key={name}>
              <small>
                {i + 1}　{name}
              </small>
              <b>
                {stage?.state ||
                  (excluded
                    ? "未选择"
                    : inProgress
                      ? "已启动"
                      : active(job)
                        ? "等待中"
                        : "未取得状态")}
              </b>
              {a.engine==="V5.1" && stage && <small>{stage.progress ? stage.progress+" · " : ""}{stage.count} 项问题</small>}
              {!!stage?.gaps?.length && (
                <small>{stage.gaps.length} 项缺口</small>
              )}
            </div>
          );
        })}
      </div>
      <div className="wrap">
        <span>任务执行 · {job.state}</span>
        <span>报告结论 · {a.engine==="V5.1"?a.sections[4].state:conclusionLabel(a.conclusion)}</span>
        <span>问题分级 · {a.classificationStatus || "未取得"}</span>
        <span>
          费用结算 ·{" "}
          {pending?.requests ? "待结算" : pending?.untyped > 0 ? "待核" : a.settlementStatus || "未取得"}
        </span>
      </div>

      {!!a.classificationMissingIds?.length && (
        <details>
          <summary>未分类问题 {a.classificationMissingIds.length} 条</summary>
          {a.classificationMissingIds.join("、")}
        </details>
      )}
      {!!a.held?.length && (
        <p>另有 {a.held.length} 条未通过发布校验，未计入正式问题。</p>
      )}
      <PendingNotice pending={pending} />
    </section>
  );
}

function Assessment({ title, item, job, locate }) {
  if (!item) return null;
  const refs = [...new Set([item.原件引用, item.记录位置, item.判定位置].filter(Boolean))];
  return <details className="assessment" data-assessment={title} data-state={item.状态}>
    <summary>{title} · {item.状态}</summary>
    {item.核验结论 && <div>核实结果判为{item.核验结论}，报告判为{item.明示判定}</div>}
    {item.方式 && <div>{item.方式}</div>}
    {item.要求摘录 && <div>条文要求　{item.要求摘录}</div>}
    <small>{item.识读状态}　{item.依据} {item.证据版本}</small>
    {item.适用条件?.length > 0 && <small>适用条件　{item.适用条件.join("、")}</small>}
    {item.填报依据 && <small>填报依据　{item.填报依据} {item.填报版本} {item.填报摘录}</small>}
    {refs.map(ref=>locate ? <button key={ref} onClick={()=>locate(ref)}>{ref}</button> :
      <SourceLink key={ref} job={job} position={ref} label={ref} />)}
  </details>
}

function Grid({ rows, columns, job, locate, direct = false }) {
  if (!rows?.length) return <p>未取得明细，不能据此判定通过。</p>;
  const v5 = job.result?.professionalReview?.engine === "V5.0";
  return (
    <div className="rv-scroll v4-grid">
      <table>
        <thead>
          <tr>
            {columns.map((c) => (
              <th scope="col" key={c}>
                {direct && c==="记录值" && !v5 ? "程序回读记录值" : c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {columns.map((c, k) => {
                const pos = c==="记录位置" ? r.记录原件?.格ID || r.记录位置 || [] :
                  r.报告原件?.格ID || r.位置 || r.原件页ID || r.原件位置 || r.记录要点与位置 || r.refs || [];
                const values = Array.isArray(pos) ? pos : [pos];
                const refs = v5 ? [...new Set(values.flatMap((value) =>
                  typeof value === "string" ? [...value.matchAll(/(?<![\d.])\d+\.\d+(?![\d.])/g)].map((m) => m[0]) : [],
                ))] : values.filter(
                  (x) =>
                    typeof x === "string" &&
                    /^\d+\.\d+(?:\.\d+)?(?:\.c\d+)?$/.test(x),
                );
                return (
                  <td key={c}
                    data-fact={c==="报告值" ? r.报告原件?.格ID : c==="记录值" ? r.记录原件?.格ID : undefined}
                    title={c==="报告值" && r.报告原件 ? r.报告原件.格ID+" · "+r.报告原件.状态 : undefined}>
                    {c === "检测项目" && (r.编号 ?? i + 1) + "　"}
                    {c==="模型核算值" ? <strong className="tag blue">{readable(r[c]) || "未核算"}</strong> :
                     c==="模型记录值" ? readable(r[c]) || (r.模型识读状态 === "有值" ? "回执未填写已读结果" : r.模型识读状态 || "未读到") :
                     c==="记录位置" ? v5 ? readable(r[c]) || "未取得" : (!refs.length && "待核") : c==="复算值" && ["直接","定性"].includes(r.计算状态) ? "无需复算" : r[c] === "" ? ((c==="复算值" && r.计算状态) || (c==="记录值" && r.原件状态) || (c==="报告值" && r.报告原件状态) || (c==="报告指标" && r.报告字段状态?.报告指标) || "未取得") : readable(r[c])}
                    {c === "审查意见" && <Assessment title="指标填报" item={r.指标填报} job={job} locate={locate} />}
                    {c === "审查意见" && <Assessment title="实测符合性" item={r.实测符合性} job={job} locate={locate} />}
                    {c === "检测项目" && (
                      <small>
                        {[r.样品 && "样品 "+r.样品, r.批次 && "批次 "+r.批次, r.试件 && "试件 "+r.试件, r.子项, r.龄期, r.单位, r.条件]
                          .filter(Boolean)
                          .join(" · ")}
                      </small>
                    )}
                    {c==="复算值" && r.独立结果?.来源==="独立复算" && <small>独立复算 · {r.独立结果.规范判定可用?"已核判定":"判定待核"}</small>}
                    {c === "审查意见" && r.专业推理 && <aside data-testid="professional-inference">{r.专业推理.类型} · {r.专业推理.证据状态} · {r.专业推理.说明}</aside>}
                    {c === "记录值" && r.原始值缺口?.map((x,n)=><small key={n}>{x.位置} · {x.状态} {x.原因}</small>)}
                    {c === "核查结果" && r.原因 && (
                      <small>{readable(r.原因)}</small>
                    )}
                    {(k === 0 || c==="记录位置") &&
                      refs.map((ref, n) => (
                        <div key={n}>
                          {locate ? (
                            <button onClick={() => locate(ref)}>{ref}</button>
                          ) : (
                            <SourceLink job={job} position={ref} label={ref} />
                          )}
                        </div>
                      ))}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function TechnicalEvidence({ audit, items, job, locate, renderIssues }) {
  const processColumns = ["项目","记录方法","记录要点与位置","适用条款与条件","核查状态","核查说明"];
  if (audit.technicalMethods?.some((row) => row.记录要点与适用条款与条件)) {
    processColumns.push("记录要点与适用条款与条件");
  }
  const groups = [
    { key: "样品", rows: audit.technicalSamples, columns: ["项目","样品","批次","取样与制样","样品状态","试验条件","原件位置","方法要求","核查状态","说明"] },
    { key: "设备", rows: audit.technicalEquipment, columns: ["项目","覆盖试验项目","设备归属证据","设备类别","记录方法","设备要求","设备依据状态","规范位置","原件设备原文","原件页ID","原件位置","设备证据状态","替代与条件","替代凭据状态","替代条件核对","核查状态"] },
    { key: "过程", rows: audit.technicalMethods, columns: processColumns },
    { key: "参数", rows: audit.technicalParameters, columns: ["项目","位置","原始输入","取舍与异常","修约与依据","核查状态","说明"] },
  ];
  const dimensions = new Set(groups.map((group) => group.key));
  const pending = audit.technicalPending || [];
  const uncategorized = items.filter((item) => !dimensions.has(item.original?.核查维度));
  function source(position: string) {
    if (!position) return null;
    return locate ? <button onClick={() => locate(position)}>{position}</button>
      : <SourceLink job={job} position={position} label={position} />;
  }
  return (
    <>
      <div className="technical-coverage" aria-label="技术核查覆盖">
        {groups.map(({key, rows = []}) => {
          const relevant = items.filter((item) => item.original?.核查维度 === key);
          const gaps = pending.filter((item) => item.核查维度 === key);
          const missingRows: Array<Record<string, string>> = [];
          const counts = {已核: 0, 证据不足: 0, 不适用: 0, 未核: 0};
          for (const row of rows) {
            const receiptState = row.替代凭据状态;
            if (row.核查状态 === "证据不足" || receiptState === "未取得" || receiptState === "不可辨认") {
              counts.证据不足++;
              missingRows.push(row);
            }
            else if (row.核查状态 === "不适用") counts.不适用++;
            else if (row.核查状态 === "已核" && row.替代条件核对 !== "未核" && receiptState !== "未核") counts.已核++;
            else {
              counts.未核++;
              missingRows.push(row);
            }
          }
          const scope = Array.from(new Set(rows.flatMap((row) =>
            Array.isArray(row.覆盖试验项目) && row.覆盖试验项目.length ? row.覆盖试验项目 : [row.项目]
          ).filter(Boolean)));
          return (
            <div className="technical-coverage-item" key={key}>
              <strong>{key}</strong>
              <span>正式问题 {relevant.length} 条 · 缺证记录 {counts.证据不足} 条</span>
              <small>{rows.length ? "已核 " + counts.已核 + " · 未核 " + counts.未核 + " · 不适用 " + counts.不适用 : "未取得该类核查记录"}</small>
              {!!scope.length && <small>{scope.join("、")}</small>}
              {renderIssues(relevant)}
              {!!missingRows.length && (
                <ul className="technical-gap-list">{missingRows.slice(0, 2).map((row, index) => (
                  <li key={index}>
                    <b>{readable(row.项目 || row.设备类别 || "核查条目")}</b>
                    {source(row.原件位置 || row.位置 || row.原件页ID || row.记录要点与位置)}
                    {row.原件设备原文 && <p>原件　{readable(row.原件设备原文)}</p>}
                    {(row.设备要求 || row.方法要求 || row.适用条款与条件) &&
                      <p>{row.设备依据状态 || "核查要求"}　{readable(row.设备要求 || row.方法要求 || row.适用条款与条件)}</p>}
                    <p>{readable(row.替代与条件 || row.设备证据状态 || row.核查说明 || row.说明 || row.修约与依据 || row.核查状态)}</p>
                  </li>
                ))}</ul>
              )}
              {missingRows.length > 2 && <small>其余 {missingRows.length - 2} 条见{key}核查明细</small>}
              {!!gaps.length && <details>
                <summary>核查限制与待核事项 · {gaps.length} 条</summary>
                <ul className="technical-gap-list">{gaps.map((gap, index) =>
                  <li key={index}>{source(gap.位置)}<p>{readable(gap.说明)}</p></li>
                )}</ul>
              </details>}
            </div>
          );
        })}
      </div>
      {!!uncategorized.length && <><small>{uncategorized.length} 条正式问题未标注核查维度</small>{renderIssues(uncategorized)}</>}
      {!!audit.technicalEvidenceWarnings?.length && (
        <details>
          <summary>技术意见证据提示 {audit.technicalEvidenceWarnings.length} 条</summary>
          <Grid job={job} locate={locate} rows={audit.technicalEvidenceWarnings}
                columns={["技术组","问题描述","原文位置","原件事实","方法要求","校验缺口"]}/>
        </details>
      )}
      {!!audit.technicalRecordFacts?.length && (
        <details>
          <summary>记录原图独立取证 · {audit.technicalRecordFacts.length} 条</summary>
          <Grid job={job} locate={locate} rows={audit.technicalRecordFacts}
                columns={["技术组","页ID","位置","试验项目","原件状态","原文"]}/>
        </details>
      )}
      {groups.map(({key, rows = [], columns}) => {
        const gaps = pending.filter((item) => item.核查维度 === key);
        if (!rows.length && !gaps.length) return null;
        return (
          <details key={key}>
            <summary>{key}核查明细</summary>
            {!!rows.length && <Grid job={job} locate={locate} rows={rows} columns={columns}/>}
            {!!gaps.length && <Grid job={job} locate={locate} rows={gaps} columns={["技术组","位置","说明"]}/>}
          </details>
        );
      })}
      {pending.some((item) => !dimensions.has(item.核查维度)) && (
        <details>
          <summary>尚未归类的技术待核事项</summary>
          <Grid job={job} locate={locate} rows={pending.filter((item) => !dimensions.has(item.核查维度))}
                columns={["技术组","位置","说明"]}/>
        </details>
      )}
    </>
  );
}

export function FiveSections({ job, locate = undefined as any, selected=undefined as any, handling=undefined as any }) {
  if(job.result?.professionalReview?.engine==="V5.1") return <Review51 job={job} locate={locate} selected={selected} Handling={handling}/>;
  const a = job.result?.professionalReview || {},
    v5 = a.engine === "V5.0",
    direct = a.合同版本 === "V4-D1.6" || v5,
    fs = job.result?.findings || [];
  function issues(items) {
    return items.map((f, i) => {
      const originalEvidence = f.original?.原文证据;
      const quotes = v5 && f.section === "独立技术审查" && Array.isArray(originalEvidence)
        ? originalEvidence.filter((entry) => typeof entry?.逐字引文 === "string" && entry.逐字引文.trim())
        : [];
      return (
      <article className="rv-item" key={f.opinionId}>
        <b>
          {i + 1}　{f.opinionId}{!quotes.length && <> · {f.title}</>}
        </b>
        {f.original?.核查维度 && <small>{readable(f.original.核查维度)}</small>}
        {quotes.map((entry, index) => (
          <p key={index} className="technical-original-quote">
            {entry.位置 && (locate ? (
              <button onClick={() => locate(entry.位置)}>{entry.位置}</button>
            ) : (
              <SourceLink job={job} position={entry.位置} label={entry.位置}/>
            ))}
            <span>原文　「{entry.逐字引文}」</span>
          </p>
        ))}
        {!!quotes.length && <p>回执问题描述　{readable(f.title)}</p>}
        {f.original?.证据校验提示 && <p>证据校验提示　{readable(f.original.证据校验提示)}</p>}
        {f.detail && f.detail !== f.title && <p>{readable(f.detail)}</p>}
        {f.original?.原件事实 && <p>原件事实　{readable(f.original.原件事实)}</p>}
        {f.original?.方法要求 && <p>方法要求　{readable(f.original.方法要求)}</p>}
        {f.original?.排除合规解释的依据 && <p>差异依据　{readable(f.original.排除合规解释的依据)}</p>}
        {f.basis && <p>规范依据　{readable(f.basis)}</p>}
        {f.original?.核查维度 && f.impact && <p>影响　{readable(f.impact)}</p>}
        {f.original?.核查维度 && f.action && <p>建议　{readable(f.action)}</p>}
        <p>原文位置　{readable(f.location || f.refs)}</p>
        <div className="wrap">
          {(f.refs || []).map((ref, n) =>
            locate ? (
              <button key={n} onClick={() => locate(ref)}>
                {ref}
              </button>
            ) : (
              <SourceLink key={n} job={job} position={ref} label={ref} />
            ),
          )}
        </div>
      </article>
      );
    });
  }
  return (
    <div className="stack v4-sections">
      {v5 && ["已完成", "部分完成", "失败", "已取消"].includes(job.state) &&
        <a href={`/api/jobs/${job.id}/review.xlsx`} download>导出五板块审查</a>}
      {v5 && a.未取到页?.length > 0 && <details><summary>原图缺失与不可读</summary>
        <Grid job={job} locate={locate} rows={a.未取到页} columns={["页","来源","状态","阶段"]}/>
      </details>}
      {a.requestStates?.length > 0 && <details><summary>模型请求与结算 · {a.requestStates.length} 包</summary>
        {a.requestStates.map((x,n)=><p key={n}>{x.role} {x.batch} · {x.state} · {x.settlement} · {x.scope} {x.reason} · {x.elapsedSeconds} 秒</p>)}
      </details>}
      {sections.map((name, i) => {
        const stage = a.sections?.find((s) => s.section === name);
        const items = fs.filter((f) => f.section === name),
          c = a.conclusion;
        const other = items.filter((f) => f.otherRecord);
        const gaps = stage?.gaps?.filter((g) => i !== 4 || g !== c?.审查意见);
        return (
          <section key={name} className="stack">
            <div className="wrap">
              <h3>
                {"①②③④⑤"[i]} {name}
              </h3>
              <span className="tag blue">{stage?.state || "未取得状态"}</span>
              <small>正式问题 {items.length} 条</small>
            </div>
            {i === 0 && a.页角色?.length > 0 && (
              <details><summary>原图页角色与派发依据 · {a.页角色.length} 页</summary>
                <Grid job={job} locate={locate} rows={a.页角色} columns={["页ID","授权角色","识别角色","采用角色","状态"]}/>
              </details>
            )}
            {i === 2 && v5 && !a.generalOnly && (
              <TechnicalEvidence audit={a} items={items} job={job} locate={locate} renderIssues={issues}/>
            )}
            {i === 2 && direct && !a.generalOnly && (
              <details data-testid="model-results" open={!v5}>
                <summary>记录图识读与模型核算</summary>
                <small>{v5 ? "分别展示记录原值、模型核算值和代入式未修约复算值。采用公式和输入仍需对照原件及规范。" : "下表为模型从记录图提取的内容及核算意见。原件空栏保持为空，④另列程序回读的原件值。"}</small>
                <Grid
                  rows={a.modelResults?.map((m) => ({
                    ...m,
                    模型记录值: m.记录值,
                    模型识读状态: m.原件状态,
                    模型位置: m.位置,
                  }))}
                  columns={["项目","样品","龄期","单位","模型位置","模型识读状态","模型记录值","模型核算值", ...(v5 ? ["代入式复算值"] : []),"一致性","关键输入","依据状态","依据","来源", ...(v5 ? ["记录结果原文","记录结果位置","原值证据校核","原始读数","计算式","设备核查","结果编号","结果类型","算术检查"] : [])]}
                  job={job} locate={locate} direct
                />
              </details>
            )}
            {i === 2 && !direct && a.readingStats && (
              <details><summary>取数与核验 · {Object.entries(a.readingStats).map(([k,v])=>k+" "+v).join(" / ")}</summary>
              {a.groups?.map((group,g)=><div key={g}><b>技术组 {g+1}</b>
                {group.取数跟踪?.map((t,n)=><p key={n}>{t.编号 || t.序号} · {t.位置} · {t.状态} {t.原因} {t.原件状态} {t.原始值缺口?.map((x,k)=><small key={k}>{x.位置} · {x.状态} {x.原因}</small>)}</p>)}
              </div>)}</details>
            )}
            {a.professionalPending?.some(x=>x.板块===i+1) && (
              <div><b>专业推断 · 待人工核实，未计入正式问题</b>
              {a.professionalPending.filter(x=>x.板块===i+1).map((x,n)=><details key={n}>
                <summary>{x.设备 || x.问题描述} · {x.证据状态}</summary>
                <p>{x.问题描述} · {x.原因}</p>
                <p>{x.来源} · {x.规范依据} · {x.定位?.join("、") || x.原文位置}</p>
              </details>)}</div>
            )}
            {!!gaps?.length && (
              <blockquote>
                {gaps.map((g, n) => (
                  <p key={n}>{readable(g)}</p>
                ))}
              </blockquote>
            )}
            {!(a.generalOnly && i > 0) && (
              <>
                {i === 0 && a.generalPending?.some((p) => p.指标核对?.length) && (
                  <details>
                    <summary>待核意见与核心表对照</summary>
                    {a.generalPending.filter((p) => p.指标核对?.length).map((p,n) => (
                      <div key={n}>
                        <p>{p.问题描述} · {p.原因}</p>
                        <Grid rows={p.指标核对} columns={["检测项目","位置","规范要求","指标状态","报告指标","报告值","单项结论"]} job={job} locate={locate} />
                      </div>
                    ))}
                  </details>
                )}
                {i === 1 && (
                  <Grid
                    rows={a.standardRows}
                    columns={[
                      "引用规范",
                      ...(v5 ? ["试验起日", "试验止日", "日期栏名称"] : ["试验日期"]),
                      "引用版实施日期",
                      ...(v5 ? ["实施日核查", "实施日核查依据", "位置", "引用原栏", "目录检索规范号", "栏内序号", "关联项目", "日期来源", "日期证据原文",
                        "日期核查状态", "试验日候选版本", "原文检索版本", "过渡条款状态", "适用性"] : ["试验时适用版本"]),
                      "核查结果",
                    ]}
                    job={job}
                    locate={locate}
                  />
                )}
                {i === 3 && (
                  <Grid
                    rows={a.coreRows} direct={direct}
                    columns={[
                      "检测项目",
                      "要求类型",
                      "规范要求",
                      "分项方法依据",
                      "报告指标",
                      "报告值",
                      "记录值",
                      "记录位置",
                      ...(direct
                        ? ["模型记录值", "模型核算值", "模型来源", "模型位置", "核算依据状态"]
                        : ["计算状态", "复算值"]),
                      "单项结论",
                      ...(v5 ? ["位置","报告原件状态","原件状态","指标填报状态","实测符合性状态","报告数值对照填报限值","报告数值对照正确限值","记录数值对照正确限值","错录核对","原值一致性校验","使用分量","核算执行状态"] : []),
                      "审查意见",
                    ]}
                    job={job}
                    locate={locate}
                  />
                )}
                {i === 3 && v5 && (!!a.corePageChecks?.length || !!a.coreReverseChecks?.length) && (
                  <details>
                    <summary>报告页覆盖与记录结果回查</summary>
                    <Grid rows={a.corePageChecks || []} columns={["页ID","页面状态","对应行号","原图定位"]} job={job} locate={locate}/>
                    <Grid rows={a.coreReverseChecks || []} columns={["结果编号","状态","对应行号","依据或原因"]} job={job} locate={locate}/>
                  </details>
                )}
                {i === 4 && c?.审查结果 && (
                  <>
                    <p>
                      原结论　{c.原结论 || "未可靠提取"}{" "}
                      {c.位置 &&
                        (locate ? (
                          <button onClick={() => locate(c.位置)}>
                            {c.位置}
                          </button>
                        ) : (
                          <SourceLink
                            job={job}
                            position={c.位置}
                            label={c.位置}
                          />
                        ))}
                    </p>
                    {!!c.关联问题?.length && (
                      <details>
                        <summary>关联前序问题 {c.关联问题.length} 条</summary>
                        {c.关联问题.join("、")}
                      </details>
                    )}
                    <b data-testid="conclusion-status">{conclusionLabel(c)}</b>
                    {!!c.正式问题编号?.length && (
                      <p>结论问题编号　{c.正式问题编号.join("、")}</p>
                    )}
                    <p>审查意见　{readable(c.审查意见 || "未返回")}</p>
                    {v5 && (a.conclusionOpinions || [c]).map((entry, index) => (
                      <div key={index} className="conclusion-evidence">
                        {index > 0 && <p>{readable(entry.位置)} · {readable(entry.原结论)} · {readable(entry.审查结果)} · {readable(entry.审查意见)}</p>}
                        {["判定范围", "实测与依据", "判定影响", "更正或复验"].map((field) =>
                          entry[field] && <p key={field}><b>{field}</b>　{readable(entry[field])}</p>
                        )}
                      </div>
                    ))}
                    {v5 && a.conclusionImpacts?.length > 0 && (
                      <details>
                        <summary>前序问题对结论的影响 · {a.conclusionImpacts.length} 条</summary>
                        <Grid job={job} locate={locate} rows={a.conclusionImpacts} columns={["问题编号","影响判断","实际相符时","实际偏离时","更正或复验"]}/>
                      </details>
                    )}
                    {v5 && a.conclusionOpinions?.map((entry, index) => {
                      const fields = Object.entries(entry.回执额外字段 || {});
                      return fields.length > 0 && (
                        <details key={index}>
                          <summary>第 {index + 1} 条结论意见的回执额外字段</summary>
                          {fields.map(([field, value]) => <p key={field}>{field}　{readable(value)}</p>)}
                        </details>
                      );
                    })}
                    {c.审查结果 === "存在问题" && c.建议结论 && (
                      <p>建议结论　{c.建议结论}</p>
                    )}
                  </>
                )}
              </>
            )}
            {!(i === 2 && v5) && issues(items.filter((f) => !f.otherRecord))}
            {!(i === 2 && v5) && other.length > 0 && (
              <>
                <h4>其他记录表数据问题</h4>
                {issues(other)}
              </>
            )}
            {i === 2 && !direct &&
              a.receipts?.map((x, n) => (
                <details key={n}>
                  <summary>
                    {x.groupId} · {x.项目} · {x.状态} · 版本 {x.version}
                  </summary>
                  <Computation receipt={x} locate={locate} />
                </details>
              ))}
          </section>
        );
      })}
    </div>
  );
}
