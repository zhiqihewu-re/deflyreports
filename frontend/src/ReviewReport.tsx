import { useEffect } from "react";
import { SourceLink } from "./Original";
import { Handling } from "./Detail";
import "./review-report.css";

type Location = { text: string; links: { ref: string; label: string }[] };
type Issue = {
  listSummary?: string; notice?: string;
  key: string; section: number; grade: string; summary: string;
  detail: string; basis: string; location: Location; action: string;
};
type Standard = {
  code: string; cited: boolean;
  evidence: { status?: string; group?: string; purpose: string; scope: string; source: string; quote: string; location: Location }[];
};
type CoreRow = {
  item: string; reportedRequirement: string; indicator: string; compliance: string; transfer: string; requirement: string; reported: string; decision: string; recorded: string; recalculated: string;
  location: Location; issues: string[];
};
const sentences = (items: string[]) => items.filter(Boolean)
  .join("\n");
export type PublicReview = {
  fullText?: boolean; paginated?: boolean; versionChecks?: string[];
  name: string; state: string; generalOnly: boolean; completed: string;
  profiles: Record<string, string>[];
  documents: { name: string; pages: number; selected: number }[];
  materials: { name: string; pages: number }[];
  pageCount: number; overview: string; bounds: string; empty: string;
  counts: { grade: string; count: number }[];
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

function LocationLine({ location, job }: { location: Location; job?: PublicTask }) {
  if (!location.text && !location.links.length) return null;
  const original = job && { ...job, result: { pages: job.pages } };
  return <div className="review-sheet-secondary">
    {location.text && <p>{location.text}</p>}
    {original && location.links.map(({ ref, label }) =>
      <SourceLink key={ref} job={original} position={ref} label={label} />)}
  </div>;
}

function IssueDetail({ issue, job }: { issue: Issue; job?: PublicTask }) {
  return <article className="review-sheet-finding" id={"issue-" + issue.key} tabIndex={-1}>
    {issue.notice !== undefined ? <>
      <h4><span className="review-sheet-grade" data-grade={issue.grade}>{issue.grade}</span> · {issue.key}</h4>
      <p>{issue.listSummary}</p>
      {issue.notice && <p className="v-warning">{issue.notice}</p>}
    </> : <h4><span className="review-sheet-grade" data-grade={issue.grade}>{issue.grade}</span> · {issue.summary}</h4>}
    {issue.detail && issue.detail !== issue.summary && <p>{issue.detail}</p>}
    {issue.basis && <p className="review-sheet-secondary"><b>核查依据</b>　{issue.basis}</p>}
    <LocationLine location={issue.location} job={job} />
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

function Section({ report, index, job, documentView = false }: {
  report: PublicReview; index: number; job?: PublicTask; documentView?: boolean;
}) {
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
  const sections = report.generalOnly ? report.sections.slice(0, 1) : report.sections;
  const current = Math.min(Math.max(index, 0), sections.length - 1);
  useEffect(() => {
    const issue = selected && document.getElementById("issue-" + selected);
    if (issue) {
      issue.focus({ preventScroll: true });
      issue.scrollIntoView({ block: "center" });
    }
  }, [selected, current]);
  return <div className="review-sheet">
    <nav className="v-filters" aria-label="审查板块">
      {sections.map((section, i) => <a key={section.title} className="button"
        aria-current={current === i ? "page" : undefined}
        href={`#task/${job.id}/review/${i + 1}`}>{section.title}</a>)}
    </nav>
    <Section report={report} index={current} job={job} />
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
      {report.bounds && <p>{report.bounds}</p>}
    </section>
    <section>
      <h2>问题分级表</h2>
      {report.issues.length ? <table className="review-sheet-grades">
        <thead><tr>{report.problemColumns.map(label => <th scope="col" key={label}>{label}</th>)}</tr></thead>
        <tbody>{report.issues.map(issue => <tr key={issue.key}>
          <td className="review-sheet-grade" data-grade={issue.grade}>{issue.grade}{report.fullText && <><br />{issue.key}</>}</td><td>{issue.listSummary || issue.summary}{issue.notice && <p className="v-warning">{issue.notice}</p>}</td><td>{issue.location.text}</td>
        </tr>)}</tbody>
      </table> : <p>{report.empty}</p>}
    </section>
    <section>
      <h2>审查明细</h2>
      {report.sections.map((section, i) => <Section key={section.title} report={report} index={i} documentView />)}
    </section>
  </article>;
}
