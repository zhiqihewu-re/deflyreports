import { useState, useRef, useEffect } from "react";
import { useQuery } from "@tanstack/react-query";

import { BookOpen, ArrowUpRight, Search, Database } from "lucide-react";
import { api, refresh, useApp, date } from "./api";
import { Options } from "./Options";
import "./knowledge.css";
import "katex/dist/katex.min.css";

function load(path: string, enabled = true, poll = 0) {
  return useQuery({
    queryKey: ["knowledge", path],
    queryFn: () => api(path),
    enabled,
    refetchInterval: poll || false,
  });
}
function url(path: string, q: Record<string, any>) {
  return path + "?" + new URLSearchParams(q).toString();
}
function Json({ value }) {
  return <pre className="kn-pre">{JSON.stringify(value, null, 2)}</pre>;
}
function FormulaView({ value }: { value: string }) {
  const node = useRef<HTMLSpanElement>(null);
  const block = value.startsWith("$$");
  useEffect(() => {
    const el = node.current;
    if (!el) return;
    let active = true;
    import("katex")
      .then(({ default: math }) => {
        if (!active) return;
        try {
          math.render(value.slice(block ? 2 : 1, block ? -2 : -1), el, {
            displayMode: block,
            trust: false,
            strict: "ignore",
            throwOnError: true,
            maxSize: 20,
          });
        } catch {
          el.textContent = value;
        }
      })
      .catch(() => {
        if (active) el.textContent = value;
      });
    return () => {
      active = false;
    };
  }, [value, block]);
  return (
    <span ref={node} title={value}>
      {value}
    </span>
  );
}
function Text({ value }: { value: string }) {
  return (
    <div className="kn-text">
      {value
        .split(/(\$\$[\s\S]*?\$\$|\$[^$\n]+\$|!\[[^\]\n]*\]\([^\n)]+\))/g)
        .map((chunk, i) => {
          if (i % 2 === 0) return chunk;
          if (chunk.startsWith("!["))
            return (
              <span className="tag" key={i} title={chunk}>
                图像引用 · 可展开查看原始路径
              </span>
            );
          return <FormulaView key={i} value={chunk} />;
        })}
    </div>
  );
}
function Reader({ doc, section = "", preview = false }) {
  const [selected, pick] = useState(section),
    toc = load(url("library/sources/" + doc, { preview })),
    active = selected || toc.data?.[0]?.id,
    body = load(
      url("library/sources/" + doc, { section: active, preview }),
      !!active,
    );
  const rows = toc.data || [],
    n = rows.findIndex((r) => r.id === active);
  return (
    <div className="kn-reader">
      <div className="kn-flex">
        <button disabled={n < 1} onClick={() => pick(rows[n - 1].id)}>
          上一节
        </button>
        <select
          aria-label="章节目录"
          value={active}
          onChange={(e) => pick(e.target.value)}
        >
          {rows.map((r) => (
            <option value={r.id} key={r.id}>
              行 {r.first}　{r.heading}
            </option>
          ))}
        </select>
        <button
          disabled={n < 0 || n >= rows.length - 1}
          onClick={() => pick(rows[n + 1].id)}
        >
          下一节
        </button>
      </div>
      {(body.data || []).map((b) => (
        <article key={b.id}>
          <div className="kn-label">
            {b.source} · {b.state} · 第 {b.first}–{b.last} 行
          </div>
          <b>{b.file}</b>
          <p>
            {[
              b.code,
              b.versionInfo?.state,
              b.metadata?.missingImages && "源资料含缺图",
              b.metadata?.conflict && "编号冲突",
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
          <article className="kn-paper">
            <Formatted text={b.text} />
          </article>
          <details>
            <summary>原始 Markdown · 保留源行</summary>
            <pre className="kn-pre">
              {b.original
                .split("\n")
                .map((x, i) => i + b.first + "   " + x)
                .join("\n")}
            </pre>
          </details>
          <details>
            <summary>版本与质量记录</summary>
            <Json value={{ version: b.versionInfo, ...b.metadata }} />
          </details>
        </article>
      ))}
    </div>
  );
}
function Formatted({ text }: { text: string }) {
  return (text || "")
    .split(/(<table\b[^>]*>[\s\S]*?<\/table>)/gi)
    .map((block, i) => {
      if (!/^<table\b/i.test(block)) return <Text key={i} value={block} />;
      // Recreate table layout from text, never insert uploaded HTML or load its image/link URLs.
      const rows = Array.from(block.matchAll(/<tr\b[^>]*>([\s\S]*?)<\/tr>/gi));
      if (!rows.length) return <Text value={block} key={i} />;
      return (
        <div className="scroll" key={i}>
          <table>
            <tbody>
              {rows.map((m, r) => (
                <tr key={r}>
                  {Array.from(
                    m[1].matchAll(/<t[dh]\b([^>]*)>([\s\S]*?)<\/t[dh]>/gi),
                  ).map((c, k) => (
                    <td
                      key={k}
                      rowSpan={Number(
                        c[1].match(/rowspan=['"]?(\d+)/i)?.[1] || 1,
                      )}
                      colSpan={Number(
                        c[1].match(/colspan=['"]?(\d+)/i)?.[1] || 1,
                      )}
                    >
                      <Text
                        value={c[2]
                          .replace(
                            /<\/?(?:p|b|div|span|br|sup|sub|i|strong)\b[^>]*>/gi,
                            " ",
                          )
                          .replaceAll("&lt;", "<")
                          .replaceAll("&gt;", ">")}
                      />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    });
}
function Hit({ hit: b, preview = false }) {
  const [open, set] = useState(false);
  return (
    <details className="kn-hit" onToggle={(e) => set(e.currentTarget.open)}>
      <summary>
        {b.ref && <b>[{b.ref}] </b>}
        {b.code || b.file}　{b.heading || b.source}{" "}
        {b.first && (
          <small>
            {" "}
            行 {b.first}–{b.last}
          </small>
        )}{" "}
        {b.state && b.state !== "已发布" && (
          <span className="tag">{b.state} · 仅预览</span>
        )}
      </summary>
      {open &&
        (b.doc ? (
          <Reader doc={b.doc} section={b.id} preview={preview} />
        ) : (
          <Json value={b} />
        ))}
    </details>
  );
}
function Filters({ filters: v, set }) {
  return (
    <div className="kn-flex">
      {["code", "material", "day"].map((key, i) => (
        <input
          key={key}
          aria-label={["标准版本", "材料", "试验日期"][i]}
          placeholder={["标准编号与年份", "文件名含材料名", "试验日期"][i]}
          type={i === 2 ? "date" : "text"}
          value={v[key]}
          onChange={(e) => set({ ...v, [key]: e.target.value })}
        />
      ))}
    </div>
  );
}
function SearchDocs({
  initial = "",
  code = "",
  preview = false,
  auto = false,
}) {
  const [q, type] = useState(initial),
    [fields, set] = useState({ code, material: "", day: "" }),
    [search, find] = useState(
      auto ? url("library/search", { q: initial, ...fields, preview }) : "",
    );
  const result = load(search, !!search);
  return (
    <div className="kn">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          const next = url("library/search", { q, ...fields, preview });
          if (next === search) result.refetch();
          else find(next);
        }}
      >
        <div className="kn-flex">
          <input
            aria-label="检索条文"
            value={q}
            onChange={(e) => type(e.target.value)}
            placeholder="输入条号、参数、设备或适用条件"
          />
          <button className="primary">
            <Search size={15} />
            检索正文
          </button>
        </div>
        <Filters filters={fields} set={set} />
      </form>
      {result.isFetching && <p>正在检索标准及相邻章条…</p>}
      {result.data && (
        <>
          <small>{result.data.trace.join(" · ")}</small>
          {result.data.items.length === 0 && (
            <p>没有命中公开正文，可调整版本或关键词，也可直接向模型提问。</p>
          )}
          {result.data.items.map((b) => (
            <Hit key={b.id} hit={b} preview={preview} />
          ))}
        </>
      )}
    </div>
  );
}
export function Source({ code = "", keyword = "" }) {
  const [visible, set] = useState(false);
  return (
    <>
      <button
        type="button"
        className="soft"
        onClick={(e) => {
          e.stopPropagation();
          set(!visible);
        }}
      >
        <BookOpen size={14} />
        {visible ? "收起原文" : "查阅原文"}
      </button>
      {visible && (
        <div className="kn-source" onClick={(e) => e.stopPropagation()}>
          <SearchDocs key={code + keyword} initial={keyword} code={code} auto />
        </div>
      )}
    </>
  );
}
function Catalog({ admin, preview }) {
  const [q, type] = useState(""),
    [status, pick] = useState(""),
    [offset, move] = useState(0);
  const result = load(url("library", { q, preview, status, offset })),
    build = load("library/builds", admin, 6000);
  const b = build.data?.history[0];
  const run = async (path) => {
    await api("library/" + path, {});
    useApp.getState().notify("操作已提交");
    refresh();
  };
  return (
    <div className="stack kn">
      {admin && (
        <section className="panel padded">
          <div className="row wrap">
            <b className="kn-flex">
              <Database size={15} />
              平台标准资料
            </b>
            <div className="kn-flex">
              {["样本验证", "扫描入库", "重试未完成"].map((s, i) => (
                <button
                  key={s}
                  onClick={() =>
                    run("builds/" + ["sample", "scan", "retry"][i])
                  }
                >
                  {s}
                </button>
              ))}
            </div>
          </div>
          <p>
            {[
              b?.state || "未启动",
              ...Object.entries(build.data?.docs || {}).map(
                ([k, v]) => k + " " + v,
              ),
              (build.data?.indexed || 0) + " 个已验证向量",
            ].join(" · ")}
          </p>
          <details>
            <summary>入库记录与质量统计</summary>
            {build.data?.history.map((x) => (
              <article key={x.id}>
                {date(x.stamp)} · {x.state} {x.error}
                <Json value={x.stats} />
              </article>
            ))}
          </details>
        </section>
      )}
      <section className="panel padded">
        <div className="kn-flex">
          <input
            placeholder="筛选文件名或标准编号"
            value={q}
            onChange={(e) => {
              type(e.target.value);
              move(0);
            }}
          />
          <select
            aria-label="资料状态"
            value={status}
            onChange={(e) => {
              pick(e.target.value);
              move(0);
            }}
          >
            <option value="">全部状态</option>
            {[
              "已发布",
              ...(preview ? ["已切块", "失败", "清洗隔离"] : []),
              "缺图",
              "冲突",
              "重复",
              "OCR异常",
              "格式异常",
            ].map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
          <small>{result.data?.total || 0} 份</small>
        </div>
        {result.data?.items.map((d) => (
          <Doc key={d.id} d={d} preview={preview} run={run} admin={admin} />
        ))}
        <div className="row wrap">
          <button disabled={!offset} onClick={() => move(offset - 50)}>
            上一页
          </button>
          <small>第 {1 + offset / 50} 页</small>
          <button
            disabled={offset + 50 >= (result.data?.total || 0)}
            onClick={() => move(offset + 50)}
          >
            下一页
          </button>
        </div>
      </section>
    </div>
  );
}
function Quality({ id }) {
  const [open, toggle] = useState(false);
  const { data: q, isFetching } = load("library/quality/" + id, open);
  const s = q?.summary;
  return (
    <details onToggle={(e) => toggle(e.currentTarget.open)}>
      <summary>清洗差异、图片与识别疑点</summary>
      {isFetching && <p>正在逐行比对本次入库副本…</p>}
      {q?.error ? (
        <p>{q.error}</p>
      ) : (
        s && (
          <>
            <p>
              规则 {s.ruleVersion} · 原始 {s.lines} 行 · 清洗改动 {s.removed} 行
              · 保持源行号
            </p>
            <p>
              去噪后比对 {q.tokens} 个技术标记，差异 {q.mismatch.length}{" "}
              行。表格 {s.htmlCells} 个单元格，含 {s.spans} 个合并单元格。
            </p>
            <p>
              原件中有 {s.sourceHtmlErrors} 个表格结构疑点，{s.sourceMathErrors}{" "}
              个公式定界疑点，{s.ocr} 个文字识别疑点。
            </p>
            <details>
              <summary>查看改动 {s.removed} 行</summary>
              <div className="kn-paper">
                {Object.entries(q.diff).map(([line, v]: [string, any]) => (
                  <div key={line}>
                    <b>
                      行 {line} · {v.reason}
                    </b>
                    <Text value={v.removed} />
                    {v.after && <p>清洗后　{v.after}</p>}
                  </div>
                ))}
              </div>
            </details>
            <details>
              <summary>
                图片 {s.images} 条 · 推广 {s.adImages} 条 · 其余缺图{" "}
                {s.missingTechnical} 条
              </summary>
              <div className="kn-paper">
                {q.pictures.map((p, i) => (
                  <p key={i}>
                    行 {p.line} · {p.kind} · {p.missing ? "缺图" : "可用"}　
                    {p.target}
                  </p>
                ))}
              </div>
            </details>
            {q.suspects.length > 0 && (
              <details>
                <summary>查看文字识别和公式疑点行</summary>
                <div className="kn-paper">
                  {q.suspects.map((v) => (
                    <p key={v.line}>
                      行 {v.line}　{v.text}
                    </p>
                  ))}
                </div>
              </details>
            )}
          </>
        )
      )}
    </details>
  );
}
function Doc({ d, preview, run, admin }) {
  const [open, set] = useState(false);
  return (
    <details className="kn-hit" onToggle={(e) => set(e.currentTarget.open)}>
      <summary>
        {d.file}{" "}
        <small>
          {d.state} · {d.count} 节　{d.meta.missingImages && "缺图 "}
          {d.meta.conflict && "编号冲突 "}
          {(d.meta.ocr > 0 || d.meta.quality?.ocr > 0) && "OCR疑点"}
        </small>
      </summary>
      {open && (
        <>
          {preview && !["已发布", "清洗隔离"].includes(d.state) && (
            <button onClick={() => run("publish/" + d.id)}>验证并发布</button>
          )}
          <p>{d.error}</p>
          {admin && <Quality id={d.id} />}
          <details>
            <summary>版本登记与清洗信息</summary>
            <Json value={d.meta} />
          </details>
          {d.count > 0 && <Reader doc={d.id} preview={preview} />}
        </>
      )}
    </details>
  );
}
export function Knowledge({ prefs }) {
  const start = decodeURIComponent(location.hash.split("/").slice(1).join("/"));
  const [tab, choose] = useState(start ? 1 : 0),
    [preview, toggle] = useState(false),
    [legacy, switchTo] = useState(false);
  return (
    <div className="stack">
      <div className="row wrap">
        <h1>知识中心</h1>
        <div className="seg">
          {["资料库", "标准检索"].map((t, i) => (
            <button
              key={i}
              className={i === tab ? "active" : ""}
              onClick={() => choose(i)}
            >
              {t}
            </button>
          ))}
        </div>
      </div>
      {prefs.platform && !legacy && (
        <label>
          <input
            type="checkbox"
            checked={preview}
            onChange={(e) => toggle(e.target.checked)}
          />{" "}
          管理员预览未发布的资料
        </label>
      )}
      {tab === 0 ? (
        <Catalog admin={prefs.platform} preview={preview} />
      ) : (
        <section className="panel padded">
          <div className="row wrap">
            <b>
              {legacy
                ? "原标准数据库 · 只读"
                : "用户提供 Markdown · 版本信息关联原标准数据库"}
            </b>
            <button className="soft" onClick={() => switchTo(!legacy)}>
              {legacy ? "查看资料库全文" : "查原标准数据库"}
              <ArrowUpRight size={15} />
            </button>
          </div>
          {legacy ? (
            <Options page="kb" prefs={prefs} />
          ) : (
            <SearchDocs
              key={String(preview)}
              code={start}
              preview={preview}
              auto={!!start}
            />
          )}
        </section>
      )}
    </div>
  );
}
