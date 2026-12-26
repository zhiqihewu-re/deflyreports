type CoverageItem = {
  section: number;
  group: number;
  label: string;
  pages: string[];
  match: string;
  basis: string;
  reason: string;
};

type Coverage = {
  schema: number;
  status: "ok" | "failed";
  version: string;
  items: CoverageItem[];
  sections: Array<{ section: string }>;
};

// Matching and evidence status are frozen together in the publication.
export function CoverageItems({
  status,
  section,
  printed,
}: {
  status?: Coverage;
  section?: number;
  printed?: boolean;
}) {
  if (status?.schema !== 2) return null;
  const failure = status.status === "failed" ? (
    <p role="alert" className="v-warning r51-gap">
      覆盖核对未完成。{status.items.length ? "仅列出已取得的核对结果。" : "无法确认逐项覆盖和依据情况。"}
    </p>
  ) : null;
  const rows = section
    ? status.items.filter((x) => x.section === section)
    : status.items;
  if (!rows.length) return failure;
  return (
    <>
      {failure}
      <details className="coverage-items" open={printed || (!!section && rows.length <= 6)}>
        <summary>逐项覆盖与依据 · {rows.length} 条</summary>
        <div>
          {rows.map((x, i) => (
            <div className="coverage-item" key={i}>
              <div>
                <strong>{x.label}</strong>
                <small>
                  {!section && status.sections[x.section - 1].section + " · "}
                  第 {x.group} 组 · {x.pages.join("、") || "未定位"}
                </small>
              </div>
              <div>
                <b>{x.match} · {x.basis}</b>
                {x.reason && <small>{x.reason}</small>}
              </div>
            </div>
          ))}
        </div>
      </details>
    </>
  );
}

type DispatchRow = { section: number; label: string; pages: string[]; detail: string };

export function DispatchRows({ rows = [], section }: { rows?: DispatchRow[]; section?: number }) {
  const shown = section ? rows.filter((x) => x.section === section) : rows;
  if (!shown.length) return null;
  return (
    <div className="v-dispatch">
      <b>模型关系与实际派发</b>
      {shown.map(({ label, pages, detail }, i) => (
        <p key={i}>
          <strong>{label}</strong>{pages.length > 0 && <span>　物理页 {pages.join("、")}</span>}
          <br />{detail}
        </p>
      ))}
    </div>
  );
}
