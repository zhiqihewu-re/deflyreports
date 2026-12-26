const names = {
  报告: "报告",
  记录: "原始记录表",
  委托: "委托单",
  任务: "任务单",
};

// Keep source diagnostics distinct from failures of the review itself.
export function sectionGaps(a, index: number) {
  const gaps: string[] = a.sections[index]?.gaps || [];
  const sources = (a.sources || []).filter((s) => s.板块 === index + 1);
  const image = /规范图未取得$|规范图超出本包容量$/;
  const capacity =
    /容量内只提供部分条文$|结构化资料容量不足，部分记录未纳入$|结构化指标资料超出容量$/;
  const match =
    /缺少同名项目或子项$|未唯一匹配$|方法候选不唯一，未采用未匹配项$|适用条件不唯一$/;
  const logs: string[] = [],
    visible: string[] = [];
  for (const gap of gaps) {
    if (
      (index === 2 || index === 3) &&
      (image.test(gap) || capacity.test(gap) || match.test(gap))
    )
      logs.push(gap);
    else visible.push(gap);
  }
  const empty = sources.filter(
    (s) => Array.isArray(s.资料) && !s.资料.length && !s.规范图?.length,
  );
  const notes: string[] = [];
  if (empty.length) {
    const scope = empty.length === sources.length ? "" : "部分组";
    notes.push(
      scope +
        (index === 3
          ? "未取得判定资料，相关技术要求未能通过规范资料核实。"
          : "未取得方法规范资料，相关试验要求未能通过规范资料核实。"),
    );
  }
  if (index === 3 && logs.some((g) => g.endsWith("缺少同名项目或子项")))
    notes.push(
      "产品指标表未找到同名项目或子项。请另核规范原文、报告要求和试验方法，不能据此判断规范缺失或产品不合格。",
    );
  const missing = [
    logs.some((g) => capacity.test(g)) && "部分条文未纳入",
    logs.some((g) => image.test(g)) && "部分规范配图未取得",
    logs.some(
      (g) =>
        match.test(g) && !(index === 3 && g.endsWith("缺少同名项目或子项")),
    ) && "部分项目未匹配到唯一的标准库记录",
  ].filter(Boolean);
  if (missing.length) notes.push(missing.join("，") + "。");
  return { logs, visible, summary: notes.join("") };
}

function absent(roles: Set<string>) {
  return Object.keys(names)
    .filter((role) => !roles.has(role))
    .map((role) => names[role])
    .join("、");
}

function limitations(roles: Set<string>) {
  const checks = [
    (!roles.has("报告") || !roles.has("记录")) && "原始数据传递",
    !roles.has("委托") && "委托范围",
    !roles.has("任务") && "任务分配",
  ].filter(Boolean);
  return checks.length ? "无法交叉核对" + checks.join("、") + "。" : "";
}

// Only selected, readable pages in the current dossier. Grouping's file-level
// role can be a filename fallback, so use the existing trusted page spans.
export function previewScope(plan, files, generalOnly) {
  const declared = new Map<string, Set<number>>();
  const detected = new Map<string, Set<number>>();
  const roles = new Set<string>();
  let unknown = false;
  for (const id of plan.pages) {
    const [index, page] = id.split(".").map(Number);
    const file = files[index - 1];
    const span = file?.spans?.find((s) => s.first <= page && page <= s.last);
    const role = file?.declared || span?.role;
    if (!role || role === "待确认") {
      unknown = true;
      continue;
    }
    const counts = file.declared ? declared : detected;
    if (!counts.has(role)) counts.set(role, new Set());
    counts.get(role)!.add(index);
    roles.add(role);
  }
  function list(counts: Map<string, Set<number>>, label: string) {
    return counts.size
      ? label +
          Array.from(
            counts,
            ([r, ids]) => (names[r] || r) + " " + ids.size + " 份",
          ).join("、") +
          "。"
      : "";
  }
  const lacking = absent(roles);
  const can = generalOnly
    ? "仅进行通用审查。"
    : roles.has("报告") && roles.has("记录")
      ? "可审查报告和记录并核对数据传递。"
      : roles.has("报告")
        ? "可审查报告本身。"
        : roles.has("记录")
          ? "可审查原始记录，无法审查报告数据和总结论。"
          : "";
  return (
    list(declared, "已声明：") +
    list(detected, "初步识别：") +
    (lacking ? "未识别到" + lacking + "。" : "") +
    (plan.unreadable?.length ? "部分页面未取得原图。" : "") +
    (unknown
      ? (generalOnly ? can : "") +
        "有文件用途待确认，请核对文书类型。实际范围以审查识别结果为准。"
      : can + limitations(roles) + (lacking ? "可补传或按现有资料继续。" : ""))
  );
}

export function resultScope(a, restricted: boolean) {
  const notes = ["", "", "", "", ""];
  const missing = a.未取到页 || [];
  const failures: string[] = [];
  for (const [i, role] of ["通用", "框架", "技术", "核心", "结论"].entries()) {
    const states = new Set(
      (a.requestStates || [])
        .filter(
          (r) =>
            r.role === role &&
            ["失败", "超时", "截断或结构异常", "未执行"].includes(r.state),
        )
        .map((r) => r.state),
    );
    if (states.size) {
      notes[i] = role + "请求" + [...states].join("、") + "。";
      failures.push(notes[i]);
    }
    if (missing.some((p) => p.阶段 === role)) notes[i] += "部分页面转图失败。";
  }
  let overview =
    (missing.length ? "部分页面未取得原图。" : "") + failures.join("");
  if (a.generalOnly || !a.页角色?.length) return { overview, notes };
  const roles = new Set<string>(a.页角色.map((p) => p.采用角色));
  const uncertain =
    roles.has("") ||
    notes[1] ||
    missing.length ||
    restricted ||
    roles.has("其他");
  const lacking = absent(roles);
  if (lacking && !notes[1]) {
    overview += (restricted ? "所选范围内" : "") + "未识别到" + lacking + "。";
    if (!notes[0]) {
      notes[0] = limitations(roles);
      overview += notes[0];
    }
  }
  const reason = (role: string) =>
    notes[1] ||
    (missing.length ? "部分页面未取得原图，" : "") +
      (uncertain ? "未识别到可用的" : "本次未提供") +
      names[role] +
      "。";
  if (a.sections[2]?.gaps?.includes("无明确记录组") && !notes[2]) {
    notes[2] =
      "未执行 · " + (roles.has("记录") ? "未形成明确记录组。" : reason("记录"));
    overview += "未开展记录核算。";
  }
  if (a.sections[3]?.gaps?.includes("无明确报告页") && !notes[3]) {
    notes[3] =
      "未执行 · " + (roles.has("报告") ? "未取得可用报告页。" : reason("报告"));
    overview += "未开展报告核心数据审查。";
  }
  if (a.coreRows?.length && !notes[3] && a.关联范围?.length) {
    const groups = new Set((a.modelResults || []).map((row) => row.组));
    const uncovered = a.关联范围.filter(
      (d) => d.报告页?.length && !d.记录组?.some((g) => groups.has(g)),
    );
    if (uncovered.length) {
      notes[3] =
        uncovered.length === a.关联范围.length
          ? "已审查报告本身 · 未核对原始记录。"
          : "部分报告未取得对应记录的核算结果。";
      overview += notes[3];
    }
  }
  if (a.sections[4]?.gaps?.includes("无可派发的总结论数据") && !notes[4])
    notes[4] =
      "未执行 · " + (roles.has("报告") ? "未取得可用总结论。" : reason("报告"));
  if (roles.has("") && !notes[1]) overview += "部分页面的文书类型无法确认。";
  return { overview, notes };
}
