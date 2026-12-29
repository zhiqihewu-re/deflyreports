import {useState} from "react";
import { useEffect } from "react";
import { Original, SourceLink } from "./Original";
import { Handling } from "./Detail";
import "./review-report.css";

type Location = { text: string; links: { ref: string; label: string }[] };
type Issue = {
  display?: Pick<Issue, "title" | "detail" | "basis" | "project" | "subproject" | "listSummary" | "location">;
  gradeLabel?: string; number?: number|string; rawLocation?: string; initialDetail?: string; title?: string; project?: string; subproject?: string; dimension?: string; listSummary?: string; notice?: string;
  key: string; section: number; grade: string; summary: string;
  detail: string; basis: string; location: Location; action: string;
};
type Standard = {
  code: string; cited: boolean;
  evidence: { status?: string; group?: string; purpose: string; scope: string; source: string; quote: string; location: Location }[];
};
type CoreRow = {
  recordLinks?: Location["links"];
  item: string; reportedRequirement: string; indicator: string; compliance: string; transfer: string; requirement: string; reported: string; decision: string; recorded: string; recalculated: string;
  location: Location; issues: string[];
};
const sentences = (items: string[]) => items.filter(Boolean)
  .join("\n");
export type PublicReview = {
  reading?: {
    three_section_analysis?: {id: string; title: string; text: string}[];
    citations?: Citation[];
    standardIssues?: {number: string; detail: string; basis: string; location: Location}[];
    calculations?: string[];
    excluded?: string[];
    versionReview?: {alerts?:Citation[];exceptions?:string[];period:string;summary:string;groups:{code:string;issueNumber?:string;issueLabel?:string;results:string[];references:Citation[]}[]};
    widths?: number[]; ranges: Record<string,string>; notice: string; standards: string[]; results: string[];
    process: {dimension: string; content: string}[];
  };
  fullText?: boolean; paginated?: boolean; versionChecks?: string[];
  name: string; state: string; generalOnly: boolean; completed: string;
  profiles: Record<string, string>[];
  documents: { name: string; pages: number; selected: number }[];
  materials: { name: string; pages: number }[];
  pageCount: number; overview: string; bounds: string; empty: string;
  counts: { label?: string; grade: string; count: number }[];
  standards: Standard[]; standardSummary: string;
  issues: Issue[]; sections: { title: string; state: string; message: string; gaps?: string[]; transfers?: string[]; facts?: string[] }[];
  technicalNotes: string[]; core: CoreRow[];
  coreColumns: string[]; problemColumns: string[];
  opinions: { report: string; kind: string; content: string }[];
  originals: { report: string; content: string; conditions: string; location: Location }[];
  actions: string[];
};
export type PublicTask = {
  id: string; name: string; created: number; state: string; canTrace: boolean;
  publicationVersion: string | null; report: PublicReview; names: string[];
  pages: { file: number; page: number; lines?: unknown[] }[];
  decisions: Record<string, unknown>;
};

export function reviewItems(report: PublicReview): Issue[] {
  const opinions = report.issues.map(i=>({...i,...i.display, rawLocation:i.location.text}));
  const versions = report.reading?.standardIssues ?? [];
  return [...opinions, ...versions.map(v=>({
    key:v.number, number:v.number, grade:"规范核查", section:2,
    summary:v.detail, detail:v.detail, basis:v.basis, location:v.location,
    notice:"", action:""
  }))];
}

// Preserve exact model text. Only style explicit page markers, never bare numbers.
export function ModelText({text}:{text:string}){
  return <>{text.split(/(页\s*ID\s*[:：]?\s*\d+\.\d+(?:\.\d+)*)/iu).map((part,i)=>
    i%2 ? <span key={i} className="model-page">{part}</span> : part)}</>;
}

function LocationLine({ location, job }: { location: Location; job?: PublicTask }) {
  if (!location.text && !location.links.length) return null;
  const original = job && { ...job, result: { pages: job.pages } };
  return <div className="review-sheet-secondary">
    {location.text && (!job || !location.links.length) && <p>{location.text}</p>}
    {original && location.links.map(({ ref, label }) =>
      <SourceLink key={ref} job={original} position={ref} label={label} sources={location.links} />)}
  </div>;
}

function IssueDetail({ issue, job, number }: { issue: Issue; job?: PublicTask; number?: number|string }) {
  return <article className="review-sheet-finding" data-grade={issue.grade} id={"issue-" + issue.key} tabIndex={-1}>
    {issue.notice !== undefined ? <>
      <h4><span className="review-sheet-grade" data-grade={issue.grade}>{number && number + ". "}{issue.gradeLabel ?? issue.grade}</span> {issue.dimension}</h4>
      <div className="finding-copy">
        {(issue.project || issue.subproject) && <span className="finding-context">{[issue.project,issue.subproject].filter(Boolean).join(" · ")}</span>}
        <strong className="finding-title"><ModelText text={issue.title || issue.detail}/></strong>
        {issue.title && issue.detail && <p><ModelText text={issue.detail}/></p>}
      </div>
      {issue.notice && <p className="v-warning">{issue.notice}</p>}
    </> : <h4><span className="review-sheet-grade" data-grade={issue.grade}>{issue.gradeLabel ?? issue.grade}</span> · {issue.summary}</h4>}
    {issue.notice === undefined && issue.detail && issue.detail !== issue.summary && <p>{issue.detail}</p>}
    <div className="finding-meta">
      {issue.basis && <span>依据　<ModelText text={issue.basis}/></span>}
      <div title={issue.rawLocation}><LocationLine location={issue.location} job={job} /></div>
    </div>
    {job && issue.initialDetail && <details><summary>查看补答前原文</summary><p>{issue.initialDetail}</p></details>}
    {job && <Handling record={job.decisions[issue.key]} />}
  </article>;
}

function Standards({ report, job, summary }: { report: PublicReview; job?: PublicTask; summary?: string }) {
  if (report.generalOnly) return <p>{report.sections[1].message}</p>;
  const standards = report.standards.filter(standard => standard.evidence.length);
  return <>
    <p>{summary || report.standardSummary}</p>
    {!!report.versionChecks?.length && <>
      <h4>原件引用与版本核查</h4>
      {report.versionChecks.map((row, i) => <p key={i}>{row}</p>)}
    </>}
    <h4>{report.fullText ? "模型引文与系统比对" : "正确适用规范"}</h4>
    {standards.length ? <p>{standards.map(row => row.code).join("、")}</p>
      : <p>{report.fullText ? "模型未提供规范引文。" : "未取得经规范原文确认的适用规范。"}</p>}
    {report.paginated && standards.map(row => row.evidence.map((e, i) =>
      <details key={row.code + ":" + i}>
        <summary>{row.code} · {e.purpose}{e.group && " 第" + e.group + "组"} · {e.scope}{e.status && " · " + e.status}</summary>
        <p>{e.source}　{e.quote}</p>
        <LocationLine location={e.location} job={job} />
      </details>))}
  </>;
}

function checkSummary(row: PublicReview["core"][number], fallback: string) {
  if (!/^(一致|判定错误|待核实|未列)(?:[，。；：、（(\s]|$)/.test(fallback)) return fallback;
  const checks = [
    [row.indicator, "一致", "存在差异", "技术指标错误"],
    [row.transfer, "一致", "抄录错误", "抄录错误"],
    [row.compliance, "复算一致", "复算不一致", "复算不一致"],
    [fallback, "一致", "判定错误", "判定错误"],
  ];
  const notes: string[] = [];
  let matched = false;
  for (const [value, ok, error, label] of checks) {
    const status = value?.trim().split(/[，。；：、 ·（(\s]/)[0];
    if (status === ok) {
      matched = true;
    } else if (status === error ||
        (label === "技术指标错误" && ["指标错误", "填报错误", "不一致"].includes(status)) ||
        (label === "抄录错误" && ["错录", "不一致", "存在错录"].includes(status))) {
      notes.push(label);
    } else if (!["无要求", "无可比原值", "无可比复算值"].includes(status)) {
      notes.push(value || "待核实");
    }
  }
  return [...new Set(notes)].join("、") || (matched && !row.issues.length ? "核对一致" : fallback);
}

function Core({ report, job }: { report: PublicReview; job?: PublicTask }) {
  if (!report.core.length) return <p>{report.sections[3].message}</p>;
  return <>
    <div className="review-sheet-table"><table className="review-sheet-core">
      <thead><tr>{report.coreColumns.map(label => <th scope="col" key={label}>{label}</th>)}</tr></thead>
      <tbody>{report.core.map((row, i) => <tr key={i}>
        {[row.item, row.reportedRequirement, row.requirement, row.reported, row.recorded, row.recalculated]
          .map((value, n) => <td key={n}>{value || "—"}</td>)}
      </tr>)}</tbody>
    </table></div>
    {report.core.map((row, i) => <div className="review-sheet-finding" key={i}>
      <h4>{row.item}</h4>
      {([["指标填报", row.indicator], ["实测符合性", row.compliance],
        ["单项判定", row.decision], ["错录核对", row.transfer]]).map(([label, content]) =>
        content && <p key={label}><b>{label}</b>　{content}</p>)}
      <LocationLine location={row.location} job={job} />
    </div>)}
  </>;
}

type Citation = {number?:string;period?:string;dateScope?:string;dateSources?:Location;code:string;field:string;effective:string;replaced:string;result:string;location:Location};
function EvidenceDesk({job,items,citations,selected}:{job:PublicTask;items:Issue[];citations:Citation[];selected?:string}){
  const grouped = job.report.reading?.versionReview?.groups;
  const groups = citations.length && grouped?.length ? grouped : citations.map(r=>({code:r.number||r.code,results:[r.result],references:[r]}));
  const issueRows=items.map(x=>({key:x.key,caption:(x.grade==="规范核查"?"规范核查 ":"问题 ")+x.number,location:x.location}));
  const rows=[...issueRows,...citations.map((x,i)=>({key:"std-"+i,caption:x.field||"规范引用",location:x.location}))];
  const initial=rows.find(x=>x.key===selected) || rows.find(x=>x.location.links.length) || rows[0];
  const [key,pick]=useState(initial?.key);
  const [expanded,expand]=useState(-1);
  const [pos,locate]=useState(initial?.location.links[0]?.ref||"");
  const [wide,resize]=useState(()=>window.matchMedia("(min-width: 1120px)").matches);
  useEffect(()=>{
    const q=window.matchMedia("(min-width: 1120px)");
    const sync=()=>resize(q.matches);
    q.addEventListener("change",sync);
    return ()=>q.removeEventListener("change",sync);
  },[]);
  const [show,toggle]=useState(true);
  if(!initial)return null;
  const row=rows.find(r=>r.key===key)||initial;
  const links=row.location.links;
  const source={...job,result:{pages:job.pages}};
  const related=issueRows.filter(r=>r.location.links.some(l=>l.ref.split(".").slice(0,2).join(".")===pos.split(".").slice(0,2).join(".")));
  function activate(r:typeof row,ref=r.location.links[0]?.ref||""){
    pick(r.key);locate(ref);toggle(true);
  }
  const split=wide&&show&&!!job.pages.length;
  return <>
    {wide && !!job.pages.length && <button className="desk-toggle" aria-pressed={show} onClick={()=>toggle(!show)}>{show?"收起原件":"展开原件"}</button>}
    <div className={"evidence-desk"+(split?" split":"")}>
      <div>
        {items.map(x=><div key={x.key} className="desk-item" data-current={split&&key===x.key}
          onClick={()=>{if(show)activate(issueRows.find(r=>r.key===x.key)!)}} onFocus={()=>{if(split&&key!==x.key)activate(issueRows.find(r=>r.key===x.key)!)}}>
          <IssueDetail issue={x} number={x.number} job={job}/>
        </div>)}
        {!!citations.length && <div className="citation-list">
          {groups.map((group,g)=>{
            const open=expanded===g;
            const dates=Array.from(new Set(group.references.map(x=>x.effective).filter(Boolean)));
            return <section className="standard-group" key={g}>
              <button className="standard-toggle" aria-expanded={open} onClick={()=>{
                expand(open?-1:g);
                if(!open)activate(rows[items.length+citations.indexOf(group.references[0])]);
              }}>
                <span><b>{group.code||"未列编号"}</b><small>{group.references.length} 处引用{dates.length===1?" · "+dates[0]+" 实施":""}</small></span>
                <span>{group.results.join("、")}</span><span aria-hidden="true">{open?"−":"+"}</span>
              </button>
              {open && group.references.map(x=>{
                const r=rows[items.length+citations.indexOf(x)];
                return <div key={r.key} data-current={split&&key===r.key}>
                  <button className="citation-pick" aria-pressed={split&&key===r.key} onClick={()=>activate(r)}>
                    <span><b>{x.field||"原文引用"}</b><small>{x.code}</small></span>
                    <span>{x.result||"无核查结果"}</span>
                  </button>
                  <LocationLine location={x.location} job={job}/>
                  {x.period && <small>试验日期　{x.period} · {x.dateScope}</small>}
                  {x.dateSources?.links.length && x.dateSources.text!==x.location.text ? <div className="date-source">日期依据<LocationLine location={x.dateSources} job={job}/></div> : null}
                  {x.replaced && <small>替代日期　{x.replaced}</small>}
                </div>
              })}
            </section>
          })}
        </div>}
      </div>
      {split && <aside aria-label="关联原件">
        <div className="desk-title"><strong>{row.caption} · 原件对照</strong>
          {links.length>0&&<SourceLink job={source} position={links.some(l=>l.ref===pos)?pos:links[0].ref} label={links.length>1?"放大与并排对照":"放大查看"} sources={links}/>}</div>
        {links.length ? <>
          {links.length>1 && <div className="desk-links">{links.map(l=><button key={l.ref} aria-pressed={pos===l.ref} onClick={()=>locate(l.ref)}>{l.label}</button>)}</div>}
          <Original job={source} position={pos} locate={locate}/>
          {!!related.length&&<div className="desk-links"><small>本页问题</small>{related.map(r=><button key={r.key} aria-pressed={r.key===key} onClick={()=>{
            activate(r,r.location.links.find(l=>l.ref.split(".").slice(0,2).join(".")===pos.split(".").slice(0,2).join("."))?.ref);
            const target=document.getElementById("issue-"+r.key);
            target?.scrollIntoView({block:"center"});
          }}>{r.caption}</button>)}</div>}
        </>:<p>该项没有可定位的原件页。</p>}
      </aside>}
    </div>
  </>;
}

function ReadingSection({report, index, job,selected}: {selected?:string;report: PublicReview; index: number; job?: PublicTask}) {
  const [sourceRow, rememberRow] = useState<HTMLButtonElement|null>(null);
  const reading = report.reading!;
  const section = report.sections[index];
  const items = reviewItems(report).filter(i => i.section === index + 1);
  const conclusion = index === 4 ? report.opinions.filter(o => !report.issues.some(i => i.section === 5 && [i.detail,i.summary].includes(o.content))) : [];
  const process = index === 2 && job ? reading.process : [];
  const core = index === 3 ? report.core : [];
  const citations = index===1 ? reading.versionReview?.groups.flatMap(g=>g.references) || reading.citations||[] : [];
  for (const item of items) {
    const refs=core.filter(r=>r.issues.includes(item.key)).flatMap(r=>r.recordLinks||[]);
    if(refs.length) item.location={...item.location,links:[...new Map([...item.location.links,...refs].map(l=>[l.ref,l])).values()]};
  }
  const inline = !job && index === 4;
  return <section className="reading-section">
    <h3>{"一二三四五"[index]}、{section.title}{items.length > 0 && <small>{items.length} 条问题</small>}</h3>
    {!!core.length && <div className="review-sheet-table" tabIndex={0}><table className="review-sheet-core adaptive-core">
      {reading.widths && <colgroup>{reading.widths.map((w,i) => <col key={i} style={{width:w+"%"}} />)}</colgroup>}
      <thead><tr>{[...report.coreColumns,"核对结果"].map(h => <th scope="col" key={h}>{h}</th>)}</tr></thead>
      <tbody>{core.map((row,i) => <tr key={i}>
        {[row.item,row.reportedRequirement,row.requirement,row.reported,row.recorded,row.recalculated,checkSummary(row, reading.results[i])]
          .map((v,j) => <td key={j} data-label={j===6 ? "核对结果" : report.coreColumns[j]}>
            <div>{v || "—"}
              {j===6 && row.issues.map(id=>{
                const linked = items.find(x=>x.key===id);
                if(!linked)return null;
                return <button key={id} className="core-ref" onClick={e=>{
                  rememberRow(e.currentTarget);
                  const target=document.getElementById("issue-"+id);
                  target?.click();
                  target?.focus({preventScroll:true});
                  target?.scrollIntoView({block:"center"});
                }}>详见问题 {linked.number}</button>;
              })}
            </div></td>)}
      </tr>)}</tbody>
    </table></div>}
    {!!citations.length && (reading.versionReview ? <>
      <p>{reading.versionReview.period && <>试验日期 {reading.versionReview.period}　</>}{reading.versionReview.summary}</p>
      {!reading.standardIssues && reading.versionReview.exceptions?.map((note,i)=><p key={i} className="version-alert">{note}</p>)}
    </> : <p>{section.message}</p>)}
    {index===1 && !!reading.standards.length && <p><b>模型列出的适用规范</b>　{reading.standards.join('、')}</p>}
    {!citations.length && !items.length && !core.length && !process.length && !conclusion.length && <p>{section.message}</p>}

    {sourceRow?.isConnected && <button className="return-data" onClick={()=>{sourceRow.focus({preventScroll:true});sourceRow.scrollIntoView({block:"center"});rememberRow(null)}}>↑ 返回对应数据行</button>}
    {inline ? <p>{items.map(x => <span key={x.key}><b>{x.number ?? report.issues.indexOf(x)+1}. 【{x.gradeLabel ?? x.grade}】</b>
      {[x.listSummary || x.detail,x.basis,x.location.text].filter(Boolean).join("　")}　</span>)}
      {conclusion.map((o,i) => <span key={i}>{o.report}　{o.content}　</span>)}</p> :
      <>{job ? <EvidenceDesk key={index+":"+(selected||"")} {...{job,items,citations,selected}}/> : items.map(x => <IssueDetail key={x.key} issue={x} number={x.number ?? report.issues.indexOf(x)+1} job={job} />)}
        {conclusion.map((o,i) => <p key={i}>{o.report}　{o.content}</p>)}</>}
    {job && index===1 && report.standards.some(s=>s.evidence.length) && <section className="review-support">
      <h4>适用规范与引用条文</h4>
      {report.standards.map((s,i)=>s.evidence.length>0 && <details key={i}>
        <summary>{s.code || "未列编号"}　{s.evidence.length} 条引文</summary>
        {s.evidence.map((e,j)=><div key={j} className="review-excerpt">
          <b>{[e.purpose,e.scope].filter(Boolean).join(" · ")}</b>
          <p>{e.quote}</p>
          <div className="finding-meta"><span>{e.source}</span><LocationLine location={e.location} job={job}/></div>
        </div>)}
      </details>)}
    </section>}
    {job && index===2 && <section className="review-support">
      {[{label:"试验过程说明",rows:process.map(r=>r.dimension+"　"+r.content)},
        {label:"独立复算",rows:reading.calculations ?? report.technicalNotes},
        {label:"已排除的疑点",rows:reading.excluded ?? []}
      ].map(({label,rows})=>rows.length>0 && <details key={label}>
        <summary>{label}　{rows.length} 条</summary>
        {rows.map((t,i)=><p className="review-excerpt" key={i}>{t}</p>)}
      </details>)}
    </section>}
    {job && index===3 && !!section.facts?.length && <details>
      <summary>不符合事实　{section.facts.length} 条</summary>
      {section.facts.map((fact,i)=><p key={i}>{fact}</p>)}
    </details>}
    {job && !!core.length && <details><summary>查看逐项对照与原件</summary>
      {core.map((r,i) => <div className="review-sheet-finding" key={i}><h4>{r.item}</h4>
        {[r.indicator,r.compliance,r.decision,r.transfer].map((v,j) => v && <p key={j}><b>{["指标填报","实测符合性","单项判定","错录核对"][j]}</b>　{v}</p>)}
        <LocationLine location={r.location} job={job} /></div>)}</details>}
    {job && index===4 && !!report.originals.length && <details open><summary>核对原报告结论</summary>
      {report.originals.map((r,i) => <div key={i}><p>{r.report}　{r.content}　{r.conditions}</p>
        <LocationLine location={r.location} job={job} /></div>)}</details>}
  </section>;
}

function Section({ report, index, job, documentView = false }: {
  report: PublicReview; index: number; job?: PublicTask; documentView?: boolean;
}) {
  if (report.reading) return <ReadingSection {...{report,index,job}} />;
  const section = report.sections[index];
  const issues = report.issues.filter(issue => issue.section === index + 1 &&
    (index !== 3 || !report.core.some(row => row.issues.includes(issue.key))));
  const inline = documentView && (index === 1 || index === 4);
  const standardSummary = inline && index === 1 ? sentences([
    report.standardSummary,
    ...issues.map(issue => [...new Set([issue.summary, issue.detail, issue.basis, issue.location.text].filter(Boolean))].join(" · ")),
  ]) : undefined;
  const opinions = report.opinions.map(item => item.content);
  const conclusion = inline && index === 4 ? sentences([
    ...report.opinions.map(item => [opinions.length > 1 ? item.report : "", item.content].filter(Boolean).join("　")),
    ...issues.filter(issue => !opinions.includes(issue.detail) && !opinions.includes(issue.summary))
      .map(issue => issue.detail || issue.summary),
  ]) : "";
  return <section>
    <h3>{documentView ? "一二三四五"[index] + "、" : ""}{section.title}</h3>
    {section.facts?.map((t, i) => <p key={"fact-" + i}>{t}</p>)}
    {section.transfers?.map((t, i) => <p key={"transfer-" + i} className="review-sheet-secondary">{t}</p>)}
    {section.gaps?.map(gap => <p className="v-warning" key={gap}>范围说明　{gap}</p>)}
    {!inline && index !== 3 && issues.map(issue => <IssueDetail key={issue.key} issue={issue} job={job} />)}
    {index === 0 && !issues.length && <p>{section.message}</p>}
    {index === 1 && <Standards report={report} job={job} summary={standardSummary} />}
    {index === 2 && (report.technicalNotes.length
      ? report.technicalNotes.map((note, i) => <p key={i}>{note}</p>)
      : !issues.length && <p>{section.message}</p>)}
    {index === 3 && <><Core report={report} job={job} />{issues.map(issue => <IssueDetail key={issue.key} issue={issue} job={job} />)}</>}
    {index === 4 && (documentView ? <p>{conclusion || section.message}</p> : <>
      {report.opinions.length ? report.opinions.map((row, i) =>
        <p key={i}>{[row.report, row.kind, row.content].filter(Boolean).join(" · ")}</p>)
        : <p>{section.message}</p>}
      {report.originals.length > 0 && <details>
        <summary>核对原报告结论</summary>
        {report.originals.map((r, i) => <div key={i}>
          <p>{[r.report, r.content, r.conditions].filter(Boolean).join(" · ")}</p>
          <LocationLine location={r.location} job={job} />
        </div>)}
      </details>}
    </>)}
  </section>;
}

export function ReviewDetails({ job, index, selected }: { job: PublicTask; index: number; selected?: string }) {
  const report = job.report;
  const all = reviewItems(report);
  const sections = report.generalOnly ? report.sections.slice(0, 1) : report.sections;
  const current = Math.min(Math.max(index, 0), sections.length - 1);
  useEffect(() => {
    const issue = selected && document.getElementById("issue-" + selected);
    if (issue) {
      issue.focus({ preventScroll: true });
      issue.scrollIntoView({ block: "center" });
    }
  }, [selected, current]);
  return <div className="review-sheet review-desk">
    <nav className="v-filters" aria-label="审查板块">
      {sections.map((section, i) => <a key={section.title} className="button"
        aria-current={current === i ? "page" : undefined}
        href={`#task/${job.id}/review/${i + 1}`}>{section.title}{!!all.filter(x=>x.section===i+1).length && <span className="desk-count">{all.filter(x=>x.section===i+1).length}</span>}</a>)}
    </nav>
    {report.reading ? <ReadingSection key={current} report={report} index={current} job={job} selected={selected}/> : <Section report={report} index={current} job={job} />}
  </div>;
}

export function ReportSheet({ report }: { report: PublicReview }) {
  const metadata = [
    ["受审文件", report.documents.map(doc => doc.name).join("、")],
    ["材料页数", report.materials.map(row => `${row.name} ${row.pages} 页`).join(" · ")],
    ["审查完成时间", report.completed],
    ["材料引用规范", report.standards.filter(row => row.cited).map(row => row.code).join("、")],
  ];
  return <article className="review-sheet">
    <p className="review-sheet-brand">Defly</p>
    <h1>{report.name} 审查意见</h1>
    <section>
      <h2>受审材料信息</h2>
      {report.profiles.map((profile, i) => <dl key={i}>
        {Object.entries(profile).map(([key, value]) => <div className={key === "工程名称" ? "wide" : ""} key={key}><dt>{key}</dt><dd>{value}</dd></div>)}
      </dl>)}
      <dl>{metadata.filter(([, value]) => value).map(([label, value]) =>
        <div className="wide" key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
      </dl>
    </section>
    <section>
      <h2>审查概述</h2>
      <p className="review-sheet-overview">{report.overview}</p>
      {(report.reading?.notice ?? report.bounds) && <p>{report.reading?.notice ?? report.bounds}</p>}
      {report.reading && (!!report.issues.length || !!report.reading.standardIssues?.length) && <dl className="report-distribution">
        {report.counts.map(g => <div key={g.grade}><dt data-grade={g.grade}>{g.label ?? g.grade}</dt><dd>{g.count}</dd></div>)}
        {!!report.reading.standardIssues?.length && <div><dt>规范核查</dt><dd>{report.reading.standardIssues.length}</dd></div>}
      </dl>}
    </section>
    {!report.reading && <section>
      <h2>问题分级表</h2>
      {report.issues.length ? <table className="review-sheet-grades">
        <thead><tr>{report.problemColumns.map(label => <th scope="col" key={label}>{label}</th>)}</tr></thead>
        <tbody>{report.issues.map(issue => <tr key={issue.key}>
          <td className="review-sheet-grade" data-grade={issue.grade}>{issue.grade}{report.fullText && <><br />{issue.key}</>}</td><td>{issue.listSummary || issue.summary}{issue.notice && <p className="v-warning">{issue.notice}</p>}</td><td>{issue.location.text}</td>
        </tr>)}</tbody>
      </table> : <p>{report.empty}</p>}
    </section>}
    <section>
      {!report.reading && <h2>审查明细</h2>}
      {report.sections.map((section, i) => (!report.reading || !report.generalOnly || !i) && <Section key={section.title} report={report} index={i} documentView />)}
    </section>
  </article>;
}
