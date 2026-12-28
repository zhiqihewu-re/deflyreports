const spaces = {
  ordinary: "审查工作台",
  professional: "专业工作台",
  studio: "AI 工作室",
  admin: "管理工作台",
};
export function permitted(prefs) {
  return (
    prefs.workspaces ??
    (prefs.role === "admin"
      ? Object.keys(spaces)
      : prefs.role === "reviewer"
        ? ["ordinary", "professional"]
        : ["ordinary"])
  );
}
