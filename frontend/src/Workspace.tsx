export const spaces = {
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
export function SwitchSpace({ prefs, current }) {
  const allowed = permitted(prefs);
  if (allowed.length < 2) return <strong>{spaces[current]}</strong>;
  return (
    <select
      className="space-switch"
      aria-label="切换工作区"
      value={current}
      onChange={(e) => {
        const key = e.target.value;
        const hash = location.hash.slice(1);
        if (key === "admin") {
          location.href = "/admin";
          return;
        }
        const route =
          key === "ordinary" || key === "professional"
            ? hash.startsWith("task/")
              ? hash
              : "home"
            : key;
        sessionStorage.setItem("review-space", key);
        location.href = "/#" + route;
        window.dispatchEvent(new Event("workspacechange"));
      }}
    >
      {allowed.map((k) => (
        <option key={k} value={k}>
          {spaces[k]}
        </option>
      ))}
    </select>
  );
}
