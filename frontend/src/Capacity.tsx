import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, cache, money } from "./api";

const names = {
  tokens: "累计 Token",
  requests: "请求次数",

  seconds: "时长（秒）",
};
const tiers = { images: "带图卷", large: "超大卷" };
export function CapacityAdmin() {
  const { data, error } = useQuery({
    queryKey: ["capacity"],
    queryFn: () => api("review/capacity"),
  });
  const [draft, set] = useState<any>(),
    [message, tell] = useState(""),
    [busy, wait] = useState(false);
  const values = draft ?? data;
  if (!values) return <p>{error?.message || "读取机构配置…"}</p>;
  function update(k, field, v) {
    set({ ...values, [k]: { ...values[k], [field]: v } });
    tell("");
  }
  return (
    <form
      className="stack"
      onSubmit={async (e) => {
        e.preventDefault();
        wait(true);
        try {
          const saved = await api("review/capacity", values, "PUT");
          cache.setQueryData(["capacity"], saved);
          set(saved);
          tell("已保存。重新预估后生效，已提交任务沿用原配置。");
        } catch (err: any) {
          tell(err.message);
        } finally {
          wait(false);
        }
      }}
    >
      <div className="row title">
        <h1>审查容量</h1>
        <button className="primary" disabled={busy}>
          保存机构配置
        </button>
      </div>
      <section className="panel padded">
        <b>常规卷 · 优先使用个人方案</b>
        <p>
          V5.1
          按本卷预估量推荐参考档位，仅作提醒。档位不改变付费授权、原图许可、模型能力或审查范围。
        </p>
      </section>
      {Object.entries(tiers).map(([k, title]) => (
        <section key={k} className="panel padded stack">
          <label>
            <input
              type="checkbox"
              checked={values[k].enabled}
              onChange={(e) => update(k, "enabled", e.target.checked)}
            />{" "}
            <b>{title}</b>
          </label>
          <div className="rv-fields">
            {Object.entries(names).map(([field, name]) => (
              <label key={field}>
                {["seconds", "requests", "tokens"].includes(field)
                  ? "整卷"
                  : ""}
                {name}
                <input
                  type="number"
                  min={1}
                  required
                  disabled={!values[k].enabled}
                  value={values[k][field] ?? ""}
                  onChange={(e) =>
                    update(
                      k,
                      field,
                      e.target.value === "" ? "" : Number(e.target.value),
                    )
                  }
                />
              </label>
            ))}
          </div>
        </section>
      ))}
      {message && <p role="status">{message}</p>}
    </form>
  );
}
export function CapacityNotice({ plan }) {
  const cap = plan.capacity;
  const lim = cap?.limits;
  const budget = plan.closing && (
    <p>
      其中收尾预留（仅提醒）　{plan.closing.requests} 次 · {money(plan.closing.cost)} ·{" "}
      {plan.closing.tokens} Token
    </p>
  );
  if (!cap) return budget || null;
  return (
    <div>
      {budget}
      <b>本卷建议使用{cap.name}方案</b>
      <p>
        参考值为 {lim.requests} 次请求、{lim.tokens} Token、{lim.seconds} 秒。仅作提醒，实际费用可能超过估算。
      </p>
      <details>
        <summary>查看本卷参考档位差异</summary>
        {cap.changes.map((r, i) => (
          <p key={i}>
            {r.scope} · {names[r.field] || r.field}　{r.before.toLocaleString()}{" "}
            → {r.after.toLocaleString()}
          </p>
        ))}
      </details>
    </div>
  );
}
