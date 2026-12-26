import {copyText} from "./browserSupport"
import { useState, useEffect, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Plus,
  Search,
  Files,
  SlidersHorizontal,
  Palette,
  ArrowRight,
  Copy,
  UploadCloud,
} from "lucide-react";
import { api, date, elapsed, money, active, useApp } from "./api";
import { ownerKey } from "./Delivery";
import { listDrafts, DRAFT_EVENT } from "./IntakeDraft";
export function Brand() {
  return (
    <span className="df-brand">
      <img alt="" src="/wing.svg" />
      <span>
        Defly<small>工业检测审查</small>
      </span>
    </span>
  );
}
function stored(key, initial) {
  try {
    return JSON.parse(sessionStorage.getItem(key) || "null") || initial;
  } catch {
    return initial;
  }
}
export function Appearance({ prefs }) {
  const key = ownerKey(prefs) + ":look";
  const [v, set] = useState(() => {
    try {
      return (
        JSON.parse(localStorage.getItem(key) || "null") || {
          theme: "blue",
          density: "regular",
        }
      );
    } catch {
      return { theme: "blue", density: "regular" };
    }
  });
  const [pending, wait] = useState(false),
    rev = useRef(0),
    ref = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const apply = (x) => {
      set(x);
      localStorage.setItem(key, JSON.stringify(x));
    };
    api("workbench/appearance")
      .then((x) => {
        if (!rev.current) apply(x);
      })
      .catch(() => {});
    function sync(e) {
      if (e.key === key && e.newValue) {
        rev.current++;
        set(JSON.parse(e.newValue));
      }
    }
    function close(e) {
      if (ref.current && !ref.current.contains(e.target))
        ref.current.open = false;
    }
    window.addEventListener("storage", sync);
    document.addEventListener("pointerdown", close);
    return () => {
      window.removeEventListener("storage", sync);
      document.removeEventListener("pointerdown", close);
    };
  }, [key]);
  useEffect(() => {
    Object.assign(document.documentElement.dataset, {
      theme: v.theme,
      density: v.density,
      reduced: String(!!v.reduced),
    });
  }, [v]);
  async function change(patch) {
    rev.current++;
    const x = { ...v, ...patch };
    set(x);
    wait(true);
    try {
      await api("workbench/appearance", x, "PUT");
      localStorage.setItem(key, JSON.stringify(x));
    } catch {
      set(v);
    } finally {
      wait(false);
    }
  }
  return (
    <details
      className="df-look"
      ref={ref}
      onKeyDown={(e) => {
        if (e.key === "Escape" && ref.current) {
          ref.current.open = false;
          ref.current.querySelector("summary")?.focus();
        }
      }}
    >
      <summary aria-label="外观" title="外观">
        <Palette size={19} /><span>外观设置</span>
      </summary>
      <fieldset disabled={pending}>
        <b>外观</b>
        {Object.entries({
          blue: "科技蓝",
          silver: "银灰紫",
          ocean: "深海青",
        }).map(([k, n]) => (
          <button
            key={k}
            aria-pressed={v.theme === k}
            onClick={() => change({ theme: k })}
          >
            {n}
          </button>
        ))}
        <label>
          <input
            type="checkbox"
            checked={v.density === "compact"}
            onChange={(e) =>
              change({ density: e.target.checked ? "compact" : "regular" })
            }
          />{" "}
          紧凑布局
        </label>
        <label>
          <input
            type="checkbox"
            checked={!!v.reduced}
            onChange={(e) => change({ reduced: e.target.checked })}
          />{" "}
          减少动画
        </label>
      </fieldset>
    </details>
  );
}
const tabs = {
  list: ["全部", "total"],
  running: ["进行中", "running"],
  pending: ["需处理", "pending"],
  done: ["已完成", "done"],
  issues: ["有问题", "issues"],
};
const defaults = {
  tab: "list",
  q: "",
  days: "",
  category: "全部",
  state: "",
  mode: "",
  offset: 0,
  more: false,
};
export function Center({ prefs, page, start }) {
  const cost = page === "cost",
    key = ownerKey(prefs) + (cost ? ":usage" : ":center");
  const [v, set] = useState(() => ({
    ...defaults,
    ...stored(key, {}),
    ...(page in tabs && page !== "list" ? { tab: page, offset: 0 } : {}),
  }));
  const [count, drafts] = useState(() => listDrafts(prefs).length);
  const [q, debounce] = useState(v.q);
  const { notify } = useApp();
  useEffect(() => {
    let t = setTimeout(() => debounce(v.q), 240);
    return () => clearTimeout(t);
  }, [v.q]);
  useEffect(() => {
    sessionStorage.setItem(key, JSON.stringify(v));
  }, [key, v]);
  useEffect(() => {
    const change = () => drafts(listDrafts(prefs).length);
    window.addEventListener("storage", change);
    window.addEventListener(DRAFT_EVENT, change);
    return () => {
      window.removeEventListener("storage", change);
      window.removeEventListener(DRAFT_EVENT, change);
    };
  }, [key]);
  const patch = (x) => set({ ...v, offset: 0, ...x });
  const params = new URLSearchParams({
    q,
    page: v.tab,
    category: v.category,
    state: v.state,
    mode: v.mode,
    offset: String(v.offset),
    page_size: "20",
    since: v.days
      ? String(Math.floor(Date.now() / 60000) * 60 - 86400 * Number(v.days))
      : "0",
  });
  const { data, error, refetch } = useQuery({
    queryKey: ["board", key, params.toString()],
    queryFn: () => api("board?" + params),
    refetchInterval: 5000,
  });
  useEffect(() => {
    if (!data) return;
    const last = stored(key + ":last", null);
    if (last) {
      sessionStorage.removeItem(key + ":last");
      document.getElementById("job-" + last.id)?.focus({ preventScroll: true });
      window.scrollTo(0, last.y);
    }
  }, [!!data]);
  const stats = data?.stats || {};
  useEffect(()=>{if(data?.stats)window.dispatchEvent(new CustomEvent("df-count",{detail:data.stats["全部"]}))},[data]);
  const filter = (label, k, items) => (
    <select
      aria-label={label}
      value={v[k]}
      onChange={(e) => patch({ [k]: e.target.value })}
    >
      <option value={k === "category" ? "全部" : ""}>{label}</option>
      {items.map((n) => (
        <option key={n}>{n}</option>
      ))}
    </select>
  );
  return (
    <div className="df-center">
      <div className="df-heading">
        <h1>{cost ? "用量与费用" : "任务中心"}</h1>
        {!!count && <button onClick={() => start([])}>草稿 {count}</button>}
      </div>
      {cost && (
        <div className="df-stats">
          检索范围内共 {stats.total ?? "—"} 个任务　
          {(stats.tokens || 0).toLocaleString()} Token　费用估算 {money(stats.cost)}　
          <small>以服务商账单为准</small>
        </div>
      )}
      <div className="df-sheet">
        <div className="df-tabs">
          {Object.entries(tabs).map(([k, [n, field]]) => (
            <button
              key={k}
              aria-pressed={v.tab === k}
              onClick={() => patch({ tab: k, state: "" })}
            >
              {n}
              <span>{stats[field] ?? "–"}</span>
            </button>
          ))}
        </div>
        <div className="df-tools">
          <label>
            <Search size={17} />
            <input
              type="search"
              aria-label="搜索任务"
              placeholder="业务编号、任务 ID、报告编号或样品"
              value={v.q}
              onChange={(e) => patch({ q: e.target.value })}
            />
          </label>
          <select
            aria-label="创建时间"
            value={v.days}
            onChange={(e) => patch({ days: e.target.value })}
          >
            <option value="">全部时间</option>
            {[1, 7, 30, 90].map((n) => (
              <option key={n} value={n}>
                近 {n} 天
              </option>
            ))}
          </select>
          {filter("全部状态", "state", [
            "排队中",
            "审查中",
            "部分完成",
            "已完成",
            "失败",
            "已取消",
          ])}
          <button
            aria-expanded={v.more}
            onClick={() => set({ ...v, more: !v.more })}
          >
            <SlidersHorizontal />
            筛选{v.mode || v.category !== "全部" ? " · 已选" : ""}
          </button>
          <button onClick={() => set(defaults)}>重置</button>
        </div>
        {v.more && (
          <div className="df-tools">
            {filter("全部分类", "category", [
              "虚假",
              "不实",
              "不规范",
              "其他",
              "未分类",
            ])}
            {filter("审查范围", "mode", data?.modes || [])}
          </div>
        )}
        {error ? (
          <div role="alert">
            读取失败。<button onClick={() => refetch()}>重新加载</button>
          </div>
        ) : !data ? (
          <p role="status">读取任务中…</p>
        ) : data.rows.length ? (
          <div className="df-scroll">
            <table>
              <thead>
                <tr>
                  {[
                    "审查任务",
                    "创建时间",
                    "执行状态",
                    "审查范围",
                    "正式问题",
                    cost ? "用量 · tokens" : "耗时",
                    "估算费用",
                    "",
                  ].map((x) => (
                    <th key={x}>{x}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.rows.map((j) => {
                  const link = "#task/" + j.id;
                  function remember() {
                    sessionStorage.setItem(
                      key + ":last",
                      JSON.stringify({ id: j.id, y: window.scrollY }),
                    );
                    sessionStorage.setItem(
                      ownerKey(prefs) + ":return",
                      cost ? "cost" : "list",
                    );
                  }
                  return (
                    <tr key={j.id}>
                      <td>
                        <a onClick={remember} id={"job-" + j.id} href={link}>
                          {j.name}
                        </a>
                        <div>
                          <small title={j.id}>{j.businessId||j.id}</small>
                          <button
                            aria-label="复制任务号"
                            onClick={() =>
                              copyText(j.businessId||j.id)
                                .then(() => notify("任务号已复制"))
                                .catch(() => notify("请手动复制任务号"))
                            }
                          >
                            <Copy />
                          </button>
                        </div>
                        {(j.plan?.inactiveRevision || j.plan?.supersededBy) && (
                          <small>历史版本</small>
                        )}
                      </td>
                      <td>{date(j.created)}</td>
                      <td>
                        <span
                          className={
                            "df-state " +
                            (active(j)
                              ? "busy"
                              : ["失败", "部分完成"].includes(j.state)
                                ? "attention"
                                : "")
                          }
                        >
                          {j.state}
                        </span>
                      </td>
                      <td>
                        {j.plan?.mode || "未记录"}
                        <small>
                          {j.summary?.pages
                            ? " · " + j.summary.pages + " 页"
                            : ""}
                        </small>
                      </td>
                      <td>{j.summary?.count ?? "—"}</td>
                      <td>{cost ? j.tokens : j.started ? elapsed(j) : "—"}</td>
                      <td>{j.simulated ? "模拟 " : ""}{money(j.cost)}</td>
                      <td>
                        <a href={link} onClick={remember} aria-label="打开任务">
                          <ArrowRight size={18} />
                        </a>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div
            className="df-empty"
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              start(Array.from(e.dataTransfer.files));
            }}
          >
            {v.q ||
            v.days ||
            v.mode ||
            v.offset ||
            v.tab !== "list" ||
            v.category !== "全部" ||
            v.state ? (
              <>
                <Files />
                <h2>没有匹配的任务</h2>
                <button onClick={() => set(defaults)}>查看全部</button>
              </>
            ) : (
              <>
                <UploadCloud />
                <h2>还没有审查任务</h2>
                <p>将报告或记录拖到这里，核对范围与费用后再提交。</p>
                <button onClick={() => start([])}>选择文件</button>
              </>
            )}
          </div>
        )}
        <div className="df-pager">
          <span aria-live="polite">共 {data?.count ?? "—"} 个任务</span>
          <button
            disabled={!v.offset}
            onClick={() => patch({ offset: v.offset - 20 })}
          >
            上一页
          </button>
          {1 + v.offset / 20}
          <button
            disabled={!(data?.count > v.offset + 20)}
            onClick={() => patch({ offset: v.offset + 20 })}
          >
            下一页
          </button>
        </div>
      </div>
    </div>
  );
}
