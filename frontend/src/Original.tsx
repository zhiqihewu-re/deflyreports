import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, download } from "./api";
import * as Modal from "@radix-ui/react-dialog";
import worker from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import {
  ZoomIn,
  ZoomOut,
  Download,
  X,
  ChevronLeft,
  ChevronRight,
} from "lucide-react";

const pageKey = (p) => [p.file + 1, p.page].join(".");
const pageRef = (pos) =>
  String(pos || "").match(/(?:^|[^\d.])(\d+\.\d+)(?!\d)/)?.[1] || "";
function Facsimile({ path, page, pdf, box, zoom }) {
  const highlight = useRef<HTMLSpanElement>(null),
    canvas = useRef<HTMLCanvasElement>(null),
    [ready, mark] = useState(false),
    [src, set] = useState(""),
    [error, fail] = useState("");
  const {
    data,
    isFetching,
    error: fetchError,
  } = useQuery({
    queryKey: ["original", path],
    queryFn: () => api(path, undefined, "GET", true),
    staleTime: 0,
    gcTime: 0,
    refetchOnMount: "always",
  });
  useEffect(() => {
    if (!data || isFetching) return;
    fail("");
    mark(false);
    let alive = true,
      task: any,
      painting: any,
      url = "";
    async function render() {
      if (!pdf) {
        url = URL.createObjectURL(data);
        set(url);
        return;
      }
      const lib = await import("pdfjs-dist");
      if (!alive) return;
      lib.GlobalWorkerOptions.workerSrc = worker;
      const raw = await data.arrayBuffer();
      if (!alive) return;
      task = lib.getDocument({ data: raw });
      const doc = await task.promise;
      const sheet = await doc.getPage(page);
      const base = sheet.getViewport({ scale: 1 });
      const viewport = sheet.getViewport({
        scale: Math.min(1800 / base.width, 2800 / base.height, 3),
      });
      const c = canvas.current;
      if (!alive || !c) return;
      c.width = viewport.width;
      c.height = viewport.height;
      painting = sheet.render({ canvas: c, viewport });
      await painting.promise;
      if (alive) mark(true);
    }
    render().catch(() => {
      if (alive) fail("原件预览失败，请下载核对。");
    });
    return () => {
      alive = false;
      painting?.cancel();
      void task?.destroy();
      if (url) URL.revokeObjectURL(url);
    };
  }, [data, page, pdf, isFetching]);
  const coordinates = box?.join(",");
  useEffect(() => {
    if (!ready || !highlight.current) return;
    const frame = highlight.current.closest(".paper-scroll");
    if (!frame) return;
    const mark = highlight.current.getBoundingClientRect();
    const view = frame.getBoundingClientRect();
    frame.scrollTop += mark.top - view.top + (mark.height - view.height) / 2;
    frame.scrollLeft += mark.left - view.left + (mark.width - view.width) / 2;
  }, [ready, coordinates, zoom]);
  if (error || fetchError) return <p>{error || fetchError?.message}</p>;
  if (!data || isFetching) return <p>载入原件…</p>;
  return (
    <div className="paper-scroll">
      <div style={{ position: "relative", width: zoom + "%" }}>
        {pdf ? (
          <canvas ref={canvas} />
        ) : (
          src && (
            <img
              alt="原件"
              src={src}
              onLoad={() => mark(true)}
              onError={() => fail("图片预览失败，请下载核对。")}
            />
          )
        )}
        {box && ready && (
          <span
            ref={highlight}
            className="source-box"
            style={{
              left: 100 * box[0] + "%",
              top: 100 * box[1] + "%",
              width: 100 * (box[2] - box[0]) + "%",
              height: 100 * (box[3] - box[1]) + "%",
            }}
          />
        )}
      </div>
    </div>
  );
}
export function Original({ job, position, locate }) {
  const pages = job.result?.pages || [];
  const p =
    pages.find((x) => pageKey(x) === pageRef(position)) ||
    (!position ? pages[0] : null);
  const [zoom, resize] = useState(100);
  const [showImage, toggle] = useState(true);
  const selected = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    selected.current?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [position]);
  if (!pages.length) return <p>暂未取得可定位的原件。</p>;
  const current = pages.indexOf(p);
  const hasTable = p?.lines?.some(line => line.c?.length);
  const name = job.names?.[p?.file] || "",
    pdf = /\.pdf$/i.test(name),
    preview = pdf || /\.(png|jpe?g)$/i.test(name);
  const path = "jobs/" + encodeURIComponent(job.id) + "/file/" + p?.file;
  const row = position?.replace(/\.c\d+$/, "");
  const line = p?.lines?.find((l) => l.id === row);
  const valid = (v: unknown): v is number[] =>
    Array.isArray(v) &&
    v.length === 4 &&
    v.every(Number.isFinite) &&
    v[0] < v[2] &&
    v[1] < v[3];
  let box = line?.box;
  const col = Number(position?.split(".c")[1]) - 1;
  const cell = line?.fieldGrid?.boxes?.[col],
    bounds = line?.fieldGrid?.bounds;
  if (
    valid(cell) &&
    valid(bounds) &&
    valid(box) &&
    cell[0] >= bounds[0] &&
    cell[1] >= bounds[1] &&
    cell[2] <= bounds[2] &&
    cell[3] <= bounds[3]
  )
    box = cell.map((v, i) => {
      const d = i % 2;
      return (
        box[d] +
        ((v - bounds[d]) * (box[d + 2] - box[d])) / (bounds[d + 2] - bounds[d])
      );
    });
  else if (Number.isFinite(col)) box = undefined;
  box = line?.cellBoxes?.[col] ?? box;
  if (
    !valid(box) ||
    box.some((v) => v < 0 || v > 1) ||
    line?.verified === false
  )
    box = undefined;
  return (
    <div className="source-view stack">
      <div className="row">
        <select
          value={p ? pageKey(p) : ""}
          aria-label="文书页"
          onChange={(e) => locate(e.target.value)}
        >
          {!p && <option value="">请选择页面</option>}
          {pages.map((x) => (
            <option value={pageKey(x)} key={pageKey(x)}>
              {job.names?.[x.file] || "受审文件"} · 第 {x.page} 页
            </option>
          ))}
        </select>
        {p && (
          <button
            title="下载原件"
            onClick={() => void download(path, name).catch(() => {})}
          >
            <Download size={16} />
          </button>
        )}
      </div>
      {!p ? (
        <blockquote>未定位到原件，请选择文件和页码。</blockquote>
      ) : (
        <>
          <div className="wrap">
            <button
              aria-label="上一页原件"
              disabled={current <= 0}
              onClick={() => locate(pageKey(pages[current - 1]))}
            >
              <ChevronLeft />
            </button>
            <b aria-live="polite">第 {p.page} 页</b>
            <button
              aria-label="下一页原件"
              disabled={current < 0 || current >= pages.length - 1}
              onClick={() => locate(pageKey(pages[current + 1]))}
            >
              <ChevronRight />
            </button>
            {preview && (
              <>
                {hasTable && (
                  <button onClick={() => toggle(!showImage)}>
                    {showImage ? "仅看表格" : "显示原图"}
                  </button>
                )}
                <button
                  aria-label="放大"
                  onClick={() => resize(Math.min(300, zoom + 25))}
                >
                  <ZoomIn size={15} />
                </button>
                <button
                  aria-label="缩小"
                  onClick={() => resize(Math.max(75, zoom - 25))}
                >
                  <ZoomOut size={15} />
                </button>
              </>
            )}
          </div>
          {preview && !box && <small>已定位到页，具体位置待核。</small>}
          {preview && (showImage || !hasTable) && (
            <Facsimile
              key={path + ":" + p.page}
              path={path}
              page={p.page}
              pdf={pdf}
              box={box}
              zoom={zoom}
            />
          )}
          {!preview && (
            <small>按原件提取的行列显示，原始版式请下载查看。</small>
          )}
          {row?.split(".").length >= 3 && !line && (
            <blockquote>未匹配到该行，请核对页面。</blockquote>
          )}
          <div className="source-grid">
            {(!preview || !showImage) && p.lines?.map((l, index) => (
              <div
                key={l.id}
                className={l.id === row ? "gridline focus-row" : "gridline"}
              >
                <button
                  onClick={() => locate(l.id)}
                  ref={row === l.id && isNaN(col) ? selected : null}
                >
                  第 {index + 1} 行
                </button>
                {l.c?.map((v, i) => {
                  const addr = l.id + ".c" + (i + 1);
                  return (
                    <button
                      key={addr}
                      aria-label={
                        "第 " + (i + 1) + " 列 " + (v === "" || v == null ? "空白" : v)
                      }
                      className={addr === position ? "focus-cell" : ""}
                      ref={position === addr ? selected : null}
                      onClick={() => locate(addr)}
                    >
                      {v ?? "　"}
                    </button>
                  );
                })}
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
export function SourceLink({ job, position, label = "", sources = [] as { ref: string; label: string }[] }) {
  const [pos, locate] = useState(position);
  const [other, compare] = useState("");
  return (
    <Modal.Root>
      <Modal.Trigger asChild>
        <button className="soft rv-hide" onClick={() => {locate(position);compare("")}}>
          {label || "查看原件"}
        </button>
      </Modal.Trigger>
      <Modal.Portal>
        <Modal.Overlay className="overlay source-shade" />
        <Modal.Content
          className={"dialog original-dialog stack"+(other?" paired":"")}
          aria-describedby={undefined}
        >
          <div className="row">
            <Modal.Title>原件定位</Modal.Title>
            <Modal.Close aria-label="关闭">
              <X />
            </Modal.Close>
          </div>
          {sources.length > 1 && <div className="v-filters source-tabs" aria-label="切换原件来源">
            {sources.map(s => <button key={s.ref} aria-pressed={pos===s.ref} onClick={() => {if(other===s.ref)compare(pos);locate(s.ref)}}>{s.label}</button>)}
          </div>}
          {sources.length>1&&<button className="compare-sources" onClick={()=>compare(other?"":sources.find(s=>s.ref!==pos)?.ref||"")}>{other?"单页查看":"并排对照"}</button>}
          <div className="source-pair"><Original job={job} position={pos} locate={locate} />
          {other&&<Original job={job} position={other} locate={compare}/>}</div>
        </Modal.Content>
      </Modal.Portal>
    </Modal.Root>
  );
}
