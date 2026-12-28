const documentNames: Record<string, string> = {
  报告: "检测报告", 检测报告: "检测报告",
  记录: "记录表", 原始记录: "记录表", 试验记录: "记录表", 检测记录: "记录表",
  委托: "委托单", 委托单: "委托单",
  任务: "任务单", 任务单: "任务单", 任务分配单: "任务单",
  附件: "附件", 其他: "附件", 证书: "证书",
};

export function sourcePageLabel(ref: string, display) {
  const address = /^([1-9]\d*)\.([1-9]\d*)(?:\.\d+(?:\.c\d+)?)?$/.exec(ref);
  if (!address) return "";
  const [, file, page] = address;
  const doc = display?.documents?.[Number(file) - 1];
  const physical = file + "." + page;
  const role = display?.documentRoles?.find(item => item.pages?.includes(physical))?.role
    || (doc?.roles?.length === 1 ? doc.roles[0] : "");
  const kind = documentNames[role];
  const ambiguous = kind && display?.documents?.filter(item =>
    Array.isArray(item.roles) && item.roles.some(r => documentNames[r] === kind),
  ).length > 1;
  return `${(kind && !ambiguous ? kind : doc?.name) || "受审文件"}第 ${page} 页`;
}

export function sourceLocation(value, refs, display) {
  const parts = Array.isArray(value) ? value : typeof value === "string" ? [value] : [];
  const pages = Array.isArray(refs) ? refs : [];
  const labels = [...new Set(pages.map(ref => sourcePageLabel(String(ref), display)).filter(Boolean))];
  const available = (ref: string) => pages.includes(ref) || display?.scope?.includes(ref.split(".").slice(0, 2).join("."));
  const descriptions = parts.flatMap(part => String(part).split(/\n+/)).map(part =>
    part.trim().replace(/(?:页ID\s*|页\s*)([1-9]\d*\.[1-9]\d*(?:\.\d+(?:\.c\d+)?)?)(?![\d.])/g,
      (whole, ref) => available(ref) ? sourcePageLabel(ref, display) : whole),
  ).filter(part => part && !/^(?:页(?:ID)?\s*)?\d+(?:\.\d+)+(?:\.c\d+)?(?:\s*[、,，;；]\s*(?:页(?:ID)?\s*)?\d+(?:\.\d+)+(?:\.c\d+)?)*$/.test(part));
  const description = [...new Set(descriptions)].join("、");
  const extra = labels.filter(label => !description.includes(label));
  return [description, extra.join("、")].filter(Boolean).join(" · ");
}

const gradeNames: Record<string, string> = { 虚假: "虚假风险", 不实: "不实风险", 不规范: "不规范行为", 其他: "其他" };
export const gradeLabel = (key: string) => gradeNames[key] || key;
