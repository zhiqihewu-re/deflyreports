import { useEffect, useRef, useState } from "react";
import { api } from "./api";

const feedback = {
  invalid: "请检查 HTTPS 地址、端口或密钥格式。",
  keyRequired: "当前连接无法复用已存密钥，请重新输入。",
  auth: "目录认证失败，请核对密钥和目录权限。",
  unsupported: "服务未提供兼容目录，可手填模型 ID。",
  rate: "目录请求受限，请稍后刷新。",
  redirect: "服务要求跳转，已阻止。请填写最终地址。",
  timeout: "目录请求超时，可稍后重试。",
  network: "连接失败，请检查网络、域名与证书。",
  http: "目录服务返回异常，可稍后重试。",
  format: "目录格式无法识别，可手填模型 ID。",
  empty: "目录为空，可手填模型 ID。",
  loading: "正在读取模型目录…",
};
const preset = "qwen3.8-flash";
export function ModelService({ c, set, endpoint = "review/models" }) {
  const [result, show] = useState<any>({});
  const [rev, refresh] = useState(0);
  const [filter, search] = useState("");
  const [editing, focus] = useState(false);
  const epoch = useRef(0);
  const patchStages = (delta) =>
    Object.fromEntries(
      Object.keys(c.stages).map((r) => [r, { ...c.stages[r], ...delta }]),
    );
  function change(delta) {
    if ("key" in delta || "url" in delta) {
      epoch.current++;
      show({});
      search("");
    }
    if ("url" in delta) delta.key = "";
    const model = delta.model ?? c.model;
    const reset =
      ("model" in delta && model !== c.model) ||
      "url" in delta ||
      "provider" in delta;
    const state = model === preset ? "configured" : "unknown";
    set({
      ...c,
      ...delta,
      ...(reset
        ? {
            confirmedModel: "",
            stages: patchStages({
              vision: model === preset,
              jsonMode: state,
              imageJson: state,
              thinkingJson: state,
              ...(model === preset && c.model !== preset
                ? { contextWindow: 128000, maxCompletion: 16384, contextManual: false, completionManual: false }
                : {}),
            }),
          }
        : {}),
    });
  }
  useEffect(() => {
    const seq = ++epoch.current;
    show({});
    if (!c.url.trim()) return;
    const preview = editing;
    const timer = setTimeout(
      async () => {
        if (!preview) show({ status: "loading" });
        try {
          const data = await api(endpoint, {
            url: c.url,
            key: preview ? "" : c.key,
            hasKey: c.hasKey,
            preview,
          });
          if (epoch.current === seq) show(data);
        } catch {
          if (epoch.current === seq) show({ status: "network" });
        }
      },
      rev && !preview ? 100 : 500,
    );
    return () => {
      clearTimeout(timer);
      epoch.current++;
    };
  }, [c.url, c.key, c.hasKey, rev, editing, endpoint]);
  const models: string[] = result.models || [];
  const matching = models.filter((x) =>
    x.toLowerCase().includes(filter.toLowerCase()),
  );
  const capacity = c.stages["通用"];
  return (
    <div className="stack model-service">
      <label>
        API 地址
        <input
          type="url"
          autoComplete="off"
          placeholder="https://…/compatible-mode/v1"
          value={c.url}
          onFocus={() => focus(true)}
          onBlur={() => focus(false)}
          onChange={(e) => change({ url: e.target.value })}
        />
      </label>
      <small>
        可填 https://api.example.com/v1 或
        https://api.example.com/v1/chat/completions，末尾斜线可省略。
      </small>
      {result.endpoint && (
        <small style={{ overflowWrap: "anywhere" }}>
          审查请求　{result.endpoint}
        </small>
      )}
      <label>
        API 密钥
        <input
          type="password"
          value={c.key}
          autoComplete="new-password"
          placeholder={
            c.hasKey ? "已保存 · 同一连接留空复用" : "粘贴个人 API Key"
          }
          onFocus={() => focus(true)}
          onBlur={() => focus(false)}
          onChange={(e) => change({ key: e.target.value })}
        />
      </label>
      <small>
        仅供服务器访问你的模型目录及已授权审查。离开输入框后自动查询目录，不发起推理。换地址需重新输入密钥。
      </small>
      <div className="row" style={{ justifyContent: "flex-start", gap: 10 }}>
        <button disabled={!c.url} onClick={() => refresh((v) => v + 1)}>
          测试连接
        </button>
        <button disabled={!c.url} onClick={() => refresh((v) => v + 1)}>
          刷新模型列表
        </button>
      </div>
      <div role="status" style={{ overflowWrap: "anywhere" }}>
        {result.status === "ok"
          ? "目录可访问，已加载 " +
            models.length +
            " 个模型建议。" +
            (result.usesKey ? "请求已携带密钥。" : "未携带密钥。")
          : feedback[result.status]}
        {result.directory && <small> GET {result.directory}</small>}
      </div>
      <small>
        目录可能仅列出部分或公开模型。目录可达不能证明推理权限、读图或结构化输出能力。
      </small>
      {models.length > 0 && (
        <div className="rv-fields">
          <label>
            搜索模型
            <input
              type="search"
              value={filter}
              onChange={(e) => search(e.target.value)}
            />
          </label>
          <label>
            目录建议
            <select
              value={matching.includes(c.model) ? c.model : ""}
              onChange={(e) => change({ model: e.target.value })}
            >
              <option value="" disabled>
                {matching.length ? "选择模型" : "无匹配项"}
              </option>
              {matching.map((id) => (
                <option key={id} value={id}>
                  {id}
                </option>
              ))}
            </select>
          </label>
        </div>
      )}
      <div className="rv-fields">
        <label>
          模型 ID
          <input
            value={c.model}
            maxLength={120}
            placeholder="provider/model-name"
            onChange={(e) => change({ model: e.target.value })}
          />
        </label>
        <label>
          请求协议
          <select
            value={c.provider}
            onChange={(e) => change({ provider: e.target.value })}
          >
            <option value="auto">自动（百炼默认模型 / 通用）</option>
            <option value="generic">OpenAI 兼容 · 通用</option>
            <option value="qwen">百炼 · 支持思考参数</option>
          </select>
        </label>
      </div>
      <small>
        默认 qwen3.8-flash。可手填完整 ID，保留提供商前缀，例如
        provider/model-name。通用协议不发送百炼思考参数。
      </small>
      {c.model === preset && (
        <small>
          北京百炼直连使用默认千问和自动或百炼协议时，⑤和分级使用 deepseek-v4.1-flash-1214，
          按每百万输入 2 元、输出 8 元预估。其余阶段沿用下方单价。
          百炼直连并使用自动或百炼协议时，默认由服务端校验容量。网关和通用协议保留本地限制。
          各阶段可另设本地上限。输出预留仅用于估算，默认不发送 max_tokens。
        </small>
      )}
      {c.model !== preset && (
        <>
          <div className="rv-fields">
            {[
              ["contextWindow", "本地上下文上限"],
              ["maxCompletion", "本地输出上限（含思考）"],
            ].map(([key, title]) => (
              <label key={key}>
                {title}（Token）
                <input
                  type="number"
                  min={1}
                  value={capacity[key]}
                  onChange={(e) =>
                    set({
                      ...c,
                      confirmedModel: "",
                      stages: patchStages({ [key]: Number(e.target.value) }),
                    })
                  }
                />
              </label>
            ))}
          </div>
          <label>
            <input
              type="checkbox"
              checked={!!c.model && c.confirmedModel === c.model}
              onChange={(e) => {
                const ok = e.target.checked,
                  state = ok ? "supported" : "unknown";
                set({
                  ...c,
                  confirmedModel: ok ? c.model : "",
                  stages: patchStages({
                    vision: ok,
                    jsonMode: state,
                    imageJson: state,
                    thinkingJson: state,
                  }),
                });
              }}
            />{" "}
            我已核对上述容量并确认该模型支持图文与 JSON 组合输出
            {c.provider === "qwen" ? "，含思考模式" : ""}
          </label>
          <small>
            未确认可先保存，审查预估会提示能力缺口并阻止提交。请同步核对单价。
          </small>
        </>
      )}
    </div>
  );
}
