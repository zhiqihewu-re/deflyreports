import { useState } from "react";
import {ModelService} from "./ModelService";
import { useQuery } from "@tanstack/react-query";
import { api, cache, useApp } from "./api";

export function useConfig(platform = false) {
  return useQuery({
    queryKey: platform ? ["review-config", "platform"] : ["review-config"],
    queryFn: () => api(platform ? "review/config/platform" : "review/config"),
  });
}
export const limitNames = {
  requests: "请求总数",
  tokens: "累计 Token",
  seconds: "总时长（秒）",
  cost: "估算费用提醒值（元）",
};
export function Fields({
  value,
  change,
  names = limitNames as any,
  readOnly = false,
}) {
  return (
    <div className="rv-fields">
      {Object.keys(names)
        .filter((k) => k in value)
        .map((k) => (
          <label key={k}>
            {names[k]}
            <input
              type="number"
              required
              min={k === "imagePatch" ? 8 : 0}
              max={k === "imagePatch" ? 128 : undefined}
              step={/cost|price/i.test(k) ? "any" : 1}
              readOnly={readOnly}
              value={value[k] ?? ""}
              onChange={(e) =>
                change({
                  ...value,
                  [k]: e.target.value === "" ? "" : +e.target.value,
                })
              }
            />
          </label>
        ))}
    </div>
  );
}
import "./Studio.css";
import { useEffect } from "react";

import { ChevronRight } from "lucide-react";
const areas = ["审查流程", "本地工具", "模型与预算", "执行调试", "方案版本"];
const description = {
  通用: ["① 通用审查", "全卷授权原图，按文书和页次标记。"],
  规范: ["② 规范号审查", "本地识别引用，按试验日期查询版本链。"],
  框架: ["前置资料提取", "全卷原图，用于文书分发和规范检索。"],
  技术: [
    "③ 独立技术审查",
    "本组记录及续页、试验参数、方法规范。",
  ],
  核心: [
    "④ 报告核心数据审查",
    "报告原图、核心数据、记录原值及状态、复算结果和判定资料。",
  ],
  结论: ["⑤ 报告结论审查", "本报告总结论与前四板块问题描述。"],
  分级: ["独立问题分级", "只发送正式问题编号及问题结论。"],
};
const roles = Object.keys(description).filter((r) => r !== "规范");
const isCurrentPlan = (plan: any) =>
  roles.every((r) => !!plan?.stages?.[r]) &&
  Object.keys(plan.stages).length === roles.length;
const clean = ({ url, key, hasKey, provider, ...rest }) => rest;
export const planStorage = (p) => "temporary:v4:five:" + p.tenant + ":" + p.id;
export function temporaryPlan(p: any) {
  try {
    const plan = p && JSON.parse(sessionStorage.getItem(planStorage(p)) || "null");
    return isCurrentPlan(plan) ? plan : null;
  } catch {
    return null;
  }
}
const comparable = (x) =>
  JSON.stringify(x, (_, v) =>
    v && typeof v === "object" && !Array.isArray(v)
      ? Object.fromEntries(
          Object.keys(v)
            .sort()
            .map((k) => [k, v[k]]),
        )
      : v,
  );
const fmt = (x) => JSON.stringify(x, null, 2);
function Box({ title, value, open = false }) {
  return (
    <details open={open} className="sr-box">
      <summary>{title}</summary>
      <pre>{typeof value === "string" ? value : fmt(value)}</pre>
    </details>
  );
}
export function Studio({ settings = false, platform = false, prefs }: any) {
  const { data, error } = useConfig(platform);
  return data ? (
    <Editor
      key={`${settings}-${platform}`}
      initial={data}
      settings={settings}
      platform={platform}
      prefs={prefs}
    />
  ) : (
    <p>{error?.message || "正在读取模型配置…"}</p>
  );
}
function Editor({ initial, settings: personal, platform, prefs }) {
  const [extended, expand] = useState(false);
  const settings = personal && !extended;
  const [c, set] = useState<any>({
    ...initial,
    key: "",
  });
  const [tab, show] = useState(location.hash === "#studio/versions" ? 4 : 0),
    [role, choose] = useState("通用"),
    [busy, wait] = useState(false);
  const [view, render] = useState<any>(null),
    [error, fail] = useState(""),
    [job, pick] = useState("");
  const { notify } = useApp();
  const dirty =
    comparable(clean(c)) !== comparable(clean(initial)) ||
    !!c.key ||
    c.url !== initial.url ||
    c.provider !== initial.provider;
  const update = (k, v) => set({ ...c, [k]: v });
  const versions = useQuery({
    queryKey: ["versions", prefs.id],
    queryFn: () => api("review/versions"),
    enabled: !platform && (settings || tab === 4),
  });
  const jobs = useQuery({
    queryKey: ["jobs"],
    queryFn: () => api("jobs"),
    enabled: !settings,
  });
  const detail = useQuery({
    queryKey: ["studio-job", job],
    queryFn: () => api("jobs/" + job + "?trace=true"),
    enabled: !!job,
    refetchInterval: (q) =>
      ["审查中", "排队中"].includes(q.state.data?.state) ? 3000 : false,
  }).data;
  const active = view?.stages?.[role],
    history = detail?.result?.professionalReview;
  const events: any[] = detail?.events || [],
    calls = events.filter((e) => e.snapshot);
  useEffect(() => {
    if (settings) return;
    render((old) => old && { ...old, stages: {} });
    let current = true;
    const timer = setTimeout(
      () =>
        api("review/preview", { ...c, key: "" })
          .then((v) => {
            if (current) {
              render(v);
              fail("");
            }
          })
          .catch((e) => {
            if (current) {
              fail(e.message);
            }
          }),
      400,
    );
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [c, settings]);
  function applied(next) {
    cache.setQueryData(platform ? ["review-config", "platform"] : ["review-config"], next);
    if (platform) cache.invalidateQueries({ queryKey: ["review-config"], exact: true });
    cache.invalidateQueries({ queryKey: ["prefs"] });
    set({ ...next, key: "" });
    if (!platform && (settings || tab === 4)) versions.refetch();
    notify("配置已保存，新卷生效");
  }
  async function save() {
    wait(true);
    try {
      applied(await api(platform ? "review/config/platform" : "review/config", c, "PUT"));
    } catch {
    } finally {
      wait(false);
    }
  }
  async function inherit() {
    wait(true);
    try {
      await api("review/config", {}, "DELETE");
      applied(await api("review/config"));
    } catch {
    } finally {
      wait(false);
    }
  }
  async function store(audience) {
    try {
      await api("review/versions", {
        plan: { ...c, key: "", url: "" },
        audience,
      });
      if (tab === 4) versions.refetch();
      notify(audience + "已保存");
    } catch {}
  }
  const service = (
    <section className="panel padded stack">
      <h3>{platform ? "平台默认模型服务" : "机构模型服务"}</h3>
      <ModelService c={c} set={set} endpoint={platform ? "review/models/platform" : "review/models"} />
      <Fields
        names={{
          inputPrice: "每百万输入单价（元）",
          outputPrice: "每百万输出单价（元）",
        }}
        value={c}
        change={set}
      />
      <small>
        更换服务地址时请重新输入密钥。价格用于预估，最终费用以服务商账单为准。
      </small>
      {platform && (
        <>
          <label><input type="checkbox" checked={c.generalOnly} onChange={(e) => update("generalOnly", e.target.checked)} /> 仅通用审查</label>
          <Fields value={c.limits} change={(limits) => update("limits", limits)} />
        </>
      )}
    </section>
  );
  const selector = (
    <label className="sr-picker">
      关联任务
      <select value={job} onChange={(e) => pick(e.target.value)}>
        <option value="">当前方案 · 未关联任务</option>
        {(jobs.data || [])
          .filter((j) => j.plan?.owner === prefs.id)
          .map((j) => (
            <option key={j.id} value={j.id}>
              {j.name} · {j.state} · {j.id.slice(0, 6)}
            </option>
          ))}
      </select>
    </label>
  );
  function node(r) {
    return (
      <button
        key={r}
        className="sr-node"
        aria-pressed={role === r}
        onClick={() => choose(r)}
      >
        <span>
          <b>{description[r][0]}</b>
          <small>{description[r][1]}</small>
        </span>
        <ChevronRight />
      </button>
    );
  }
  return (
    <div className="rv stack sr">
      <div className="row title">
        <div>
          <h1>{platform ? "平台默认模型" : settings ? "模型与 API" : "AI 工作室"}</h1>
          <small>
            {c.profileName} · {dirty ? "有未保存修改" : platform ? "平台生效方案" : prefs.config?.source === "platform" ? "继承平台默认" : "机构生效方案"}
            {temporaryPlan(prefs) ? " · 临时方案待使用" : ""}
          </small>
        </div>
        <div className="row">
          {personal && prefs.platform && <a href={platform ? "#settings" : "#settings/platform"}>{platform ? "机构模型设置" : "平台默认模型设置"}</a>}
          {settings && !platform && prefs.config?.source === "organization" && (
            <button disabled={busy} onClick={() => { if (confirm("恢复平台默认模型？此后新卷继承平台配置。")) void inherit(); }}>恢复平台默认</button>
          )}
          {personal && !platform && (
            <button onClick={() => expand(!extended)}>
              {extended ? "返回模型设置" : "机构高级配置"}
            </button>
          )}
          {!settings && <button onClick={() => store("草稿")}>存为草稿</button>}
          <button className="primary" disabled={busy} onClick={save}>
            保存配置
          </button>
        </div>
      </div>
      {settings ? (
        <>
          {service}
          {versions.data
            ?.filter(
              (v) => v.audience === "全机构" || v.audience === "机构审核员",
            )
            .map((v) => (
              <section className="panel padded stack" key={v.id}>
                <Box
                  title={
                    v.audience +
                    " · " +
                    v.plan.profileName +
                    " · " +
                    new Date(v.created * 1000).toLocaleString()
                  }
                  value={v.plan}
                />
                <button
                  disabled={v.legacy || !isCurrentPlan(v.plan)}
                  onClick={async () => {
                    if (confirm("用此方案替换机构生效方案？服务地址和密钥保留。"))
                      applied(
                        await api("review/versions/" + v.id + "/apply", {}),
                      );
                  }}
                >
                  {v.legacy || !isCurrentPlan(v.plan)
                    ? "历史方案 · 只读"
                    : "启用机构方案"}
                </button>
              </section>
            ))}
        </>
      ) : (
        <>
          <div className="sr-tabs">
            {areas.map((a, i) => (
              <button key={i} aria-pressed={tab === i} onClick={() => show(i)}>
                {a}
              </button>
            ))}
          </div>
          {error && <blockquote role="alert">{error}</blockquote>}
          {tab === 0 && (
            <div className="sr-grid">
              <div className="sr-flow panel padded stack">
                <h3>V5.1 · 五板块</h3>
                <small>①与五类提取并行。②本地核查，各组取得方法资料后并行执行③，④使用核算结果。</small>
                {Object.keys(description).map(node)}
              </div>
              <section className="panel padded stack" key={role}>
                <h3>{description[role][0]}</h3>
                {role === "规范" ? (
                  <p>
                    只读查询规范库，分别核对原始写法、试验日期、实施日期和适用版本。无模型、提示词或模型费用。
                  </p>
                ) : (
                  <>
                    <small>
                      只读预览 · {active?.parameters?.model ?? c.model} · 无额外全局提示或技能
                    </small>
                    {active ? (
                      <>
                        <Box
                          title={
                            role === "分级" ? "分级专用提示词" : "定稿提示词"
                          }
                          value={active.system}
                          open
                        />
                        {active.protocol && (
                          <Box title="工具协议" value={active.protocol} />
                        )}
                        <Box title="输出字段与类型" value={active.schema} />
                        <Box
                          title="实际请求参数"
                          value={active.parameters ?? active.stage}
                        />
                      </>
                    ) : (
                      <p>正在读取预览…</p>
                    )}
                  </>
                )}
              </section>
            </div>
          )}
          {tab === 1 && <Tools view={view} />}
          {tab === 2 && (
            <>
              {service}
              <section className="panel padded stack">
                <h3>每卷授权</h3>
                <label>
                  <input
                    type="checkbox"
                    checked={!!c.generalOnly}
                    onChange={(e) => update("generalOnly", e.target.checked)}
                  />
                  默认仅通用审查
                </label>
                <Fields value={c.limits} change={(x) => update("limits", x)} />
                <small>
                  整卷预算和收尾预留仅作提醒，实际费用可超出参考值。未结算请求仍保留预留。
                </small>

                <small>
                  按服务商声明配置容量和组合能力。图片仍需逐卷授权。未知或不支持的必要能力将阻止提交。
                </small>
                {roles.map((r) => {
                  const stage = c.stages[r];
                  if (!stage) return null;
                  const patch = (x) =>
                    update("stages", { ...c.stages, [r]: { ...stage, ...x } });
                  const images = !["结论","分级"].includes(r);
                  return (
                    <details className="sr-box" key={r}>
                      <summary>{description[r][0]}</summary>
                      <div className="rv-fields">
                        {([
                          ["contextWindow", "contextManual", "本地上下文上限", 128000],
                          ["maxCompletion", "completionManual", "本地输出上限（含思考）", 16384],
                        ] as const).map(([key, manual, title, fallback]) => {
                          const policy = view?.stages?.[r]?.stage?.capacityAdvisory;
                          const custom = stage[manual] || stage[key] !== fallback;
                          return <label key={key}>{title}
                            <input type="number" min={1} step={1}
                              placeholder={!policy ? "正在核对配置" : policy.includes(key) ? "由百炼校验" : "默认 " + fallback}
                              value={custom ? stage[key] : ""}
                              onChange={(e) => patch({
                                [manual]: e.target.value !== "",
                                [key]: e.target.value === "" ? fallback : Number(e.target.value),
                              })} />
                          </label>;
                        })}
                      </div>
                      <small>手填值按整包估算限制派发，清空恢复默认。输出预留用于估算费用。</small>
                      <Fields
                        names={{
                          ...(images
                            ? { imagePatch: "视觉词元像素块边长（8–128）" }
                            : {}),
                        }}
                        value={stage}
                        change={patch}
                      />
                      <label>
                        API 输出上限 max_tokens（可选）
                        <input type="number" min={1} step={1} value={stage.outputLimit ?? ""}
                               placeholder="留空由供应商决定"
                               onChange={(e) => patch({outputLimit: e.target.value === "" ? null : Number(e.target.value)})}/>
                      </label>
                      {images && (
                        <label>
                          <input
                            type="checkbox"
                            checked={!!stage.vision}
                            onChange={(e) =>
                              patch({ vision: e.target.checked })
                            }
                          />
                          模型支持图片
                        </label>
                      )}
                      <div className="rv-fields">
                        {Object.entries({
                          jsonMode: "结构化输出",
                          ...(images ? { imageJson: "图片与结构化输出" } : {}),
                          ...(stage.thinking
                            ? { thinkingJson: "思考与结构化输出" }
                            : {}),
                        }).map(([key, label]) => (
                          <label key={key}>
                            {label}
                            <select
                              value={stage[key]}
                              onChange={(e) => patch({ [key]: e.target.value })}
                            >
                              <option value="configured">随方案配置</option>
                              <option value="supported">支持</option>
                              <option value="unsupported">不支持</option>
                              <option value="unknown">未知</option>
                            </select>
                          </label>
                        ))}
                      </div>
                      <Box
                        title="实际请求参数"
                        value={view?.stages?.[r]?.parameters}
                      />
                    </details>
                  );
                })}
              </section>
            </>
          )}
          {tab === 3 && (
            <section className="panel padded stack">
              {selector}
              <h3>执行记录</h3>
              <small>
                仅显示本人任务。调试查看已有回执，不发起重跑。请求预留与回执结算分别列示，未返回用量时不能视为免费。
              </small>
              {detail && (
                <p>
                  请求 {calls.length} 次 · 已结算{" "}
                  {events.filter((e) => e.usage).length} 次
                </p>
              )}
              <Trace events={events} calls={calls} />
              {detail && (
                <>
                  {["V4.0","V5.0","V5.1"].includes(history?.engine) ? (
                    <>
                      <Box title="五板块执行状态" value={history.sections} />
                      {["V4-D1.6","V5.0","V5.1"].includes(history.合同版本) && <Box title="记录图识读与模型核算" value={history.modelResults} />}
                      <Box title="逐项核心数据" value={history.coreRows} />
                      <Box
                        title="分级与结算"
                        value={{
                          分级: history.classificationStatus,
                          结算: history.settlementStatus,
                          未结算: detail.pending,
                        }}
                      />
                    </>
                  ) : (
                    <Box title="计划校验与修正" value={history?.planChecks} />
                  )}
                  <Box title="专业数据准备" value={history?.preparation} />
                  <Box
                    title="分组与计算覆盖"
                    value={history?.technicalGroups ?? history?.groups ?? history?.groupCoverage}
                  />
                  <Box
                    title="数值工具输入及结果"
                    value={history?.receipts ?? history?.calculations}
                  />
                  <Box title="实际工具记录" value={history?.tools} />
                  <Box title="阶段异常与缺项" value={history?.errors} />
                  <Box
                    title="依据与来源"
                    value={{
                      历史版本: history?.standardRows ?? history?.standards,
                      引用位置: history?.librarySections,
                      原文及索引: history?.sourceExcerpts,
                      检索提示: history?.lookupWarnings,
                    }}
                  />
                </>
              )}
              {events.map((e) => (
                <div className="sr-event" key={e.seq}>
                  <small>{new Date(e.stamp * 1000).toLocaleTimeString()}</small>
                  <b>{e.stage}</b> {e.message}
                  {e.category && (
                    <Box
                      title="请求诊断"
                      value={{
                        批次: e.batch,
                        类别: e.category,
                        HTTP: e.httpStatus,
                        供应商错误码: e.providerCode,
                        摘要: e.safeSummary,
                        追踪号: e.traceId,
                        本地请求号: e.requestId,
                      }}
                    />
                  )}
                </div>
              ))}
            </section>
          )}
          {tab === 4 && (
            <Versions {...{ c, set, versions, view, prefs, store }} />
          )}
        </>
      )}
    </div>
  );
}
function Trace({ calls, events }) {
  if (!calls.length) return <small>暂无对应请求</small>;
  return calls.map((e) => {
    const s = e.snapshot,
      receipt = events.find(
        (r) =>
          (s.requestId || e.requestId) &&
          r.requestId === (s.requestId || e.requestId) &&
          (r.reviewResponse !== undefined || r.error || r.category || r.usage),
      );
    return (
      <details className="sr-box" key={e.seq}>
        <summary>
          {s.role}
          {s.subtask && " · " + s.subtask} · 第 {s.batch} 批 ·{" "}
          {s.model} ·{" "}
          {receipt?.usage?.cost != null
            ? "回执估算 ¥" + receipt.usage.cost
            : "未取得结算详情"}
        </summary>
        {receipt?.error && (
          <p role="alert">
            {receipt.message} · {receipt.error}
          </p>
        )}
        {receipt?.usage?.structured === false && (
          <p role="alert">答复结构不完整</p>
        )}
        {receipt?.usage && (
          <p>
            本次输入 {receipt.usage.input} · 输出 {receipt.usage.output} ·
            其中思考 {receipt.usage.reasoningTokens ?? "未返回"} · 图片{" "}
            {s.images?.length || 0} 页。按每百万输入 {receipt.usage.inputPrice}{" "}
            元、输出 {receipt.usage.outputPrice} 元估算，以供应商账单为准。
          </p>
        )}
        <Box title="请求预留" value={e.reserved} />
        {receipt?.usage?.estimatedInput != null && (
          <p>
            预估输入 {receipt.usage.estimatedInput} · 输入偏差{" "}
            {receipt.usage.inputDelta ??
              receipt.usage.input - receipt.usage.estimatedInput}{" "}
            词元
          </p>
        )}
        <Box title="实际系统提示词" value={s.system} />
        <Box
          title={
            s.templateVersion === "V4.0" ? "用户数据字段摘要" : "实际用户输入"
          }
          value={s.user}
        />
        <Box
          title="参数及图片页"
          value={{
            ...s.parameters,
            模板版本: s.templateVersion,
            规范证据: s.evidence,
            缺口: s.gaps,
            原图尺寸: s.dimensions,
            局部图: s.clips,
            请求编号: s.requestId || e.requestId,
            images: s.images,
            timeout: s.timeout,
            contextWindow: s.contextWindow,
            maxCompletion: s.maxCompletion,
            estimatedInput: s.estimatedInput,
          }}
        />
        <Box title="服务答复" value={receipt?.reviewResponse} />
        <Box title="实际用量" value={receipt?.usage} />
      </details>
    );
  });
}
const examples = {
  calculator: ["compute", { operation: "平均", values: [10, 12] }],
  round_value: [
    "compute/round",
    { basis: "本地试算", value: "2.45", step: "0.1", mode: "四舍六入五成双" },
  ],
  screen_outliers: [
    "compute/outliers",
    {
      basis: "本地试算",
      values: [10, 10, 13],
      center: "中位数",
      deviation: "绝对差",
      threshold: 2,
      comparison: ">",
      strategy: "仅标记",
      max_remove: 1,
      min_remaining: 2,
    },
  ],
  convert_unit: [
    "compute",
    { operation: "单位换算", values: [10], unit: "mm", target: "m" },
  ],
};

function Tools({ view }) {
  const [test, select] = useState("calculator"),
    [data, edit] = useState(fmt(examples.calculator[1])),
    [result, set] = useState<any>();
  return (
    <section className="panel padded stack">
      <h3>技能与工具分工</h3>
      <p>
        ①和前置提取读取全卷可用原图。②本地核对规范版本和试验日期。③仅阅读本组记录和方法资料，④按报告核对指标、实测和错录。⑤和分级仅接收各自的文本资料。
      </p>

      <details>
        <summary>各板块技能 · {view?.skills?.length || 0} 项</summary>
        {view?.skills?.map(([name, roles, note]) => (
          <p key={name}>
            {name}　{roles} · {note}
          </p>
        ))}
      </details>
      <details>
        <summary>程序工具权限 · {view?.tools?.length || 0} 项</summary>
        {view?.tools?.map(([type, name, roles, enabled]) => (
          <p key={name}>
            {type} · {name}　{roles}　{enabled ? "可用" : "关闭"}
          </p>
        ))}
      </details>
      <p>以下试算只在本机执行，不进入审查请求。</p>
      <div className="sr-pills">
        {Object.entries({
          calculator: "算式运算",
          round_value: "修约",
          screen_outliers: "取舍",
          convert_unit: "单位换算",
        }).map(([k, label]) => (
          <button
            key={k}
            aria-pressed={test === k}
            onClick={() => {
              select(k);
              edit(fmt(examples[k][1]));
              set(null);
            }}
          >
            {label}
          </button>
        ))}
      </div>
      <label>
        独立数值试算 · {test}
        <textarea
          rows={6}
          value={data}
          onChange={(e) => edit(e.target.value)}
        />
      </label>
      <button
        onClick={async () => {
          try {
            set(await api(examples[test][0], JSON.parse(data)));
          } catch (e) {
            set(String(e));
          }
        }}
      >
        本机试算 · 不调用模型
      </button>
      {result && <Box title="试算结果" value={result} open />}
    </section>
  );
}
function Versions({ c, set, versions, view, prefs, store }) {
  const [selected, pick] = useState<any>(),
    [temp, mark] = useState(!!temporaryPlan(prefs)),
    { notify } = useApp();
  const plan = clean(c);
  function load(obj) {
    if (
      !isCurrentPlan(obj) ||
      Object.keys(obj).some((k) => !(k in plan)) ||
      !obj.limits
    )
      return notify("仅支持完整 V5.1 方案，不能导入额外提示、规则或技能");
    api("review/preview", { ...obj, provider: c.provider })
      .then(({ defaults }) => {
        const stages = Object.fromEntries(
          roles.map((r) => [r, { ...defaults.stages[r], ...obj.stages[r] }]),
        );
        set({
          ...c,
          ...defaults,
          ...obj,
          stages,
          limits: { ...defaults.limits, ...obj.limits },
        });
        notify("已载入编辑区，保存后生效");
      })
      .catch(() => {});
  }
  function download() {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(
      new Blob([fmt(plan)], { type: "application/json" }),
    );
    a.download = "review-plan.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  const rename = {
    stages: "阶段参数",
    limits: "整卷预算（仅提醒）",
    model: "模型",
    profileName: "名称",
    generalOnly: "仅通用",
    inputPrice: "输入价",
    outputPrice: "输出价",
  };
  return (
    <section className="panel padded stack">
      <h3>方案版本</h3>
      <label>
        方案名称
        <input
          value={c.profileName}
          onChange={(e) => set({ ...c, profileName: e.target.value })}
        />
      </label>
      <small>
        保存配置发布到本人账号。机构方案由获授权用户自行启用。导出和复制不包含服务地址、供应商及密钥。
      </small>
      <div className="sr-pills">
        <button
          onClick={() => set({ ...c, profileName: c.profileName + "副本" })}
        >
          复制方案
        </button>
        <button onClick={download}>导出方案</button>
        <label>
          导入方案
          <input
            type="file"
            accept=".json"
            onChange={async (e) => {
              try {
                const f = e.target.files?.[0];
                if (f) load(JSON.parse(await f.text()));
              } catch {
                notify("文件格式无效");
              }
            }}
          />
        </label>
      </div>
      <div className="sr-pills">
        <button
          onClick={async () => {
            try {
              await api("review/preview", { ...plan, provider: c.provider });
              sessionStorage.setItem(planStorage(prefs), fmt(plan));
              mark(true);
              notify("当前标签页下次上传使用此方案");
            } catch {}
          }}
        >
          仅下次上传使用
        </button>
        {temp && (
          <button
            onClick={() => {
              sessionStorage.removeItem(planStorage(prefs));
              mark(false);
            }}
          >
            取消临时覆盖
          </button>
        )}
        {prefs.role === "admin" &&
          ["机构审核员", "全机构"].map((a) => (
            <button
              key={a}
              onClick={() => {
                if (confirm("将当前方案共享给" + a + "？请确认无敏感内容。"))
                  store(a);
              }}
            >
              发布给{a}
            </button>
          ))}
      </div>
      {selected && (
        <div className="sr-card stack">
          <b>版本与编辑区差异 · {selected.profileName}</b>
          {Object.keys(plan)
            .filter((k) => comparable(plan[k]) !== comparable(selected[k]))
            .map((k) => (
              <Box
                key={k}
                title={rename[k] || k}
                value={{ 版本: selected[k], 编辑区: plan[k] }}
              />
            ))}
          {comparable(plan) === comparable(selected) && <small>内容一致</small>}
          <button onClick={() => load(selected)}>
            载入此版本 · 保存后生效
          </button>
        </div>
      )}
      {[
        ...(view?.defaults
          ? [{ id: "system", audience: "系统", plan: view.defaults }]
          : []),
        ...(versions.data || []),
      ].map((v) => (
        <div key={v.id} className="sr-event">
          <b>{v.plan.profileName}</b>
          <span>
            {v.audience} ·{" "}
            {v.created ? new Date(v.created * 1000).toLocaleString() : "默认值"}
          </span>
          {v.legacy || !isCurrentPlan(v.plan) ? (
            <Box title="历史方案 · 只读" value={v.plan} />
          ) : (
            <button onClick={() => pick(v.plan)}>对比与恢复</button>
          )}
        </div>
      ))}
    </section>
  );
}
