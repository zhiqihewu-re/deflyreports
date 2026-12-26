const names = {
  decidedBy: "负责裁决阶段",
  evidenceCheck: "本地证据核对",
  ids: "负责编号",
  missing: "缺失裁决",
  candidateId: "候选编号",
  decision: "裁决",
  category: "错误类别",
  httpStatus: "HTTP 状态",
  providerCode: "供应商错误码",
  safeSummary: "诊断摘要",
  traceId: "供应商追踪号",
  requestId: "本地请求号",
  estimatedInput: "预估输入",
  inputDelta: "输入偏差",
  groupId: "试验组",
  groupIds: "关联试验组",
  source: "来源",
  rawValues: "原始计算值",
  raw: "修约前",
  converted: "换算后",
  aggregate: "统计方法",
  basis: "依据",
  uses: "用途",
  exceptions: "例外",
  refs: "定位",
  sourceKey: "规范来源",
  quote: "原文",
  stage: "阶段",
  issues: "关联意见",
  inputs: "输入数据",
  unit: "单位",
  method: "方法",
  summaryVersion: "结论版本",
  calculation: "计算版本",
  batch: "批次",
  pages: "页码",
  standard: "方法规范",
  version: "版本",
  state: "状态",
  reason: "理由",
  result: "结果",
  name: "名称",
  mode: "方式",
  step: "修约间隔",
  plan: "计算方案",
  expressions: "计算式",
  steps: "运算步骤",
  rounding: "最终修约",
  singleRounding: "单值修约",
  screen: "取舍",
  singles: "单值",
  unitFactor: "单位换算系数",
  threshold: "阈值",
  retainedIndices: "保留序号",
  values: "读数",
  correction: "更正记录",
  calculations: "计算记录",
  findings: "问题",
  summary: "结论",
  sections: "核查明细",
  title: "标题",
  kind: "类别",
  detail: "说明",
  actual: "原件事实",
  expected: "正确要求",
  impact: "影响",
  action: "修改建议",
  section: "板块",
  opinionId: "问题编号",
  uncovered: "未覆盖",
  count: "条数",
  error: "未执行原因",
  role: "环节",
  itemId: "意见编号",
  args: "操作数",
  op: "操作",
  id: "编号",
  status: "依据类型",
  otherRecord: "记录独有",
  classification: "分类状态",
  test: "试验",
  retest: "复测",
  deviation: "偏差",
  strategy: "取舍方式",
  comparison: "比较方式",
  deviations: "偏差结果",
  min_remaining: "最低保留数",
  max_remove: "最多剔除数",
  center: "中心值",
  methodVersion: "方法版本",
  price: "单价",
  requests: "请求次数",
  tokens: "用量",
  seconds: "秒",
  cost: "费用",
  model: "模型",
  scope: "范围",
  output: "输出",
  input: "输入",
  tools: "工具",
  value: "数值",
  type: "类型",
  formula: "计算式",
  conditions: "条件",
  reported: "报告值",
  recorded: "记录值",
  note: "说明",
};
export function readable(value: any): string {
  if (value == null) return "—";
  if (Array.isArray(value)) return value.map(readable).join("、");
  if (typeof value === "object")
    return Object.entries(value)
      .map(([k, v]) => (names[k] || k) + "　" + readable(v))
      .join(" · ");
  return typeof value === "boolean" ? (value ? "是" : "否") : String(value);
}
export function Data({ value }) {
  if (Array.isArray(value) && value.some((v) => v && typeof v === "object"))
    return (
      <ol className="review-sequence">
        {value.map((v, i) => (
          <li key={i}>
            <Data value={v} />
          </li>
        ))}
      </ol>
    );
  if (!value || typeof value !== "object" || Array.isArray(value))
    return <span>{readable(value)}</span>;
  return (
    <dl className="review-kv">
      {Object.entries(value)
        .filter(
          ([_, v]) => v !== "" && v != null && (!Array.isArray(v) || v.length),
        )
        .map(([k, v]) => (
          <div key={k}>
            <dt>{names[k] || k}</dt>
            <dd>
              <Data value={v} />
            </dd>
          </div>
        ))}
    </dl>
  );
}
export function Computation({
  receipt: x,
  locate = undefined as any,
  showGroup = undefined as any,
}) {
  const p = x.plan || {},
    raw = x.inputs?.原始读数 || {};
  return (
    <div className="stack">
      {x.状态 && (
        <>
          <h4>
            {x.项目} · {x.状态} · {x.有效 ? "有效" : "有效性未确认"}
          </h4>
          <Data
            value={{
              项目键: x.项目键,
              记录值: x.记录值,
              位置: x.位置,
              复算值: x.复算值,
              原始值及位置: x.原始值及位置,
              依据: x.依据,
              依据版本: x.依据版本,
              试件异常: x.试件异常,
              取舍及修约: x.取舍及修约,
            }}
          />
        </>
      )}
      <b>
        {p.name || x.groupId}　{p.unit}
      </b>
      <p>
        {p.standard}　{x.source}
      </p>
      {p.basis && <p>{p.basis}</p>}
      {p.quote && x.sourceKey && <blockquote>{p.quote}</blockquote>}
      {Object.keys(raw).length > 0 && (
        <div>
          <h4>原始观测</h4>
          {Object.entries(raw).map(([k, v]) =>
            locate ? (
              <button key={k} className="plain" onClick={() => locate(k)}>
                {k}　{readable(v)}
              </button>
            ) : (
              <p key={k}>
                {k}　{readable(v)}
              </p>
            ),
          )}
        </div>
      )}
      {!!x.dependencies?.length && (
        <div>
          <h4>跨组引用</h4>
          {x.dependencies.map((d, i) => {
            const label =
              d.alias +
              " ← " +
              d.groupId +
              " · 版本 " +
              d.version +
              " · 第 " +
              d.result +
              " 个结果 " +
              (d.unit || "");
            return showGroup ? (
              <button
                key={i}
                className="plain"
                onClick={() => showGroup(d.groupId)}
              >
                {label}
              </button>
            ) : (
              <p key={i}>{label}</p>
            );
          })}
        </div>
      )}
      {p.steps?.length > 0 && (
        <div>
          <h4>计算步骤</h4>
          <Data value={p.steps} />
        </div>
      )}
      {x.steps?.length > 0 && (
        <div>
          <h4>逐步结果</h4>
          <Data value={x.steps} />
        </div>
      )}
      <Data
        value={{
          expressions: p.expressions,
          rawValues: x.rawValues,
          unitFactor: p.unitFactor,
          converted: x.converted,
          singleRounding: p.singleRounding,
          singles: x.singles,
          screen: x.screen || p.screen,
          retest: p.retest,
          aggregate: p.aggregate,
          raw: x.raw,
          rounding: p.rounding,
          result: x.result,
          recorded: x.recorded,
          reported: x.reported,
          exceptions: p.exceptions,
          uses: p.uses,
          sourceKey: x.sourceKey,
          refs: p.refs,
          correction: x.correction,
        }}
      />
      {x.error && <blockquote>{x.error}</blockquote>}
    </div>
  );
}
