import { permitted } from "./Workspace";
import { Studio } from "./Studio";
import { Issues } from "./Issues";
import { Recovery, ownerKey } from "./Delivery";
import "./defly.css";
import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { QueryClientProvider, useQuery } from "@tanstack/react-query";

import { BatchUpload as NewJob } from "./BatchUpload";
import { Account, Admin, isAdminRegistration, isInstitutionJoin, Login } from "./Account";
import { PlatformAccounts } from "./PlatformAccounts";
import { Knowledge } from "./Knowledge";
import { cache, api, useApp, money, date, elapsed, active } from "./api";
import { TaskPage } from "./TaskPage";
import { Options } from "./Options";
import "./style.css";
import "./review.css";
import "./workbench.css";
import { Center, Appearance, Brand } from "./Center";
import "./workplace.css";
import "./task-page.css";
import "./r2.css";
import {
  Plus,
  LayoutList,
  ListChecks,
  Library,
  Microscope,
  FlaskConical,
  Wallet,
  Settings,
  Shield,
  PanelLeftClose,
  PanelLeftOpen,
  Menu,
  Pin,
} from "lucide-react";
function Rail({ prefs, page, space, route, start }) {
  const key = "df.rail." + ownerKey(prefs);
  const [pin, setPin] = useState(() => {
    try {
      return localStorage.getItem(key) || "";
    } catch {
      return "";
    }
  });
  const [manual, setManual] = useState(""),
    [open, drawer] = useState(false);
  const [w, size] = useState(innerWidth);
  useEffect(() => {
    const update = () => size(innerWidth),
      escape = (e) => {
        if (e.key === "Escape") drawer(false);
      };
    addEventListener("resize", update);
    addEventListener("keydown", escape);
    return () => {
      removeEventListener("resize", update);
      removeEventListener("keydown", escape);
    };
  }, []);
  useEffect(() => {
    drawer(false);
    setManual("");
  }, [route]);
  const [amount, updateCount] = useState(0);
  useEffect(() => {
    const update = (e: any) => updateCount(e.detail);
    window.addEventListener("df-count", update);
    return () => window.removeEventListener("df-count", update);
  }, []);
  const allow = permitted(prefs),
    small = w < 1024;
  const collapsed =
    !small &&
    (manual ||
      pin ||
      (w < 1280 || (w < 1440 && route.includes("/review/"))
        ? "mini"
        : "full")) === "mini";
  function change(k) {
    sessionStorage.setItem("review-space", k);
    window.dispatchEvent(new Event("workspacechange"));
    drawer(false);
    if (page !== "task" || k === "ordinary") location.hash = "home";
  }
  function item(label, Icon, active, action, primary = false) {
    return (
      <button
        className={"rail-item" + (primary ? " rail-new" : "")}
        aria-label={label}
        data-tip={label}
        aria-current={active ? "page" : undefined}
        onClick={() => {
          drawer(false);
          action();
        }}
      >
        <Icon size={19} />
        <span>{label}</span>
        {label === "问题与整改" && amount > 0 && (
          <span className="rail-number" title="列表统计中的正式问题数">
            {amount}
          </span>
        )}
      </button>
    );
  }
  const home = ["home", "task", "list", "running", "pending", "done"].includes(
    page,
  );
  const link = (id, label, icon) =>
    item(label, icon, page === id, () => (location.hash = id));
  return (
    <>
      {small && (
        <button
          className="rail-open"
          aria-label="打开导航"
          onClick={() => drawer(true)}
        >
          <Menu />
        </button>
      )}
      {small && open && (
        <button
          className="rail-mask"
          aria-label="关闭导航"
          onClick={() => drawer(false)}
        />
      )}
      <nav
        aria-label="主导航"
        className={
          "rail " +
          (collapsed ? "rail-small " : "") +
          (small && !open ? "closed" : "")
        }
      >
        <a href="#home" aria-label="Defly">
          <Brand />
        </a>
        {item("新建审查", Plus, false, () => start([]), true)}
        <div className="rail-list">
          <h3>审查</h3>
          {item("任务中心", LayoutList, home && space === "ordinary", () =>
            change("ordinary"),
          )}
          {link("issues", "问题与整改", ListChecks)}
          {link("knowledge", "规范资料", Library)}
          {(allow.includes("professional") || allow.includes("studio")) && (
            <h3>专业工具</h3>
          )}
          {allow.includes("professional") &&
            item(
              "专业工作台",
              Microscope,
              home && space === "professional",
              () => change("professional"),
            )}
          {allow.includes("studio") &&
            link("studio", "AI 工作室", FlaskConical)}
          <h3>管理</h3>
          {link("cost", "用量与费用", Wallet)}
          {allow.includes("admin") &&
            prefs.role === "admin" &&
            item(prefs.platform ? "平台账户管理" : "管理工作台", Shield, false, () => (location.href = prefs.platform ? "/platform/accounts" : "/admin"))}
        </div>
        <Appearance prefs={prefs} />
        {link("settings", "个人设置", Settings)}
        <Account prefs={prefs} />
        {!small && (
          <div className="rail-foot">
            {item(
              collapsed ? "展开导航" : "收起导航",
              collapsed ? PanelLeftOpen : PanelLeftClose,
              false,
              () => {
                const next = collapsed ? "full" : "mini";
                setManual(next);
                if (pin) {
                  setPin(next);
                  try {
                    localStorage.setItem(key, next);
                  } catch {}
                }
              },
            )}
            {!collapsed && (
              <button
                title="固定导航状态"
                aria-label="固定导航状态"
                aria-pressed={!!pin}
                onClick={() => {
                  const next = pin ? "" : "full";
                  setPin(next);
                  try {
                    localStorage.setItem(key, next);
                  } catch {}
                }}
              >
                <Pin size={16} />
              </button>
            )}
          </div>
        )}
      </nav>
    </>
  );
}
export function Status({ state }) {
  return (
    <span
      className={
        "tag " +
        (active({ state })
          ? "blue"
          : state === "失败" || state === "部分完成"
            ? "amber"
            : state === "已完成"
              ? "green"
              : "gray")
      }
    >
      <i />
      {state}
    </span>
  );
}
function App() {
  const [workspace, switchTo] = useState(
    sessionStorage.getItem("review-space") || "ordinary",
  );
  useEffect(() => {
    function sync() {
      switchTo(sessionStorage.getItem("review-space") || "ordinary");
    }
    window.addEventListener("workspacechange", sync);
    return () => window.removeEventListener("workspacechange", sync);
  }, []);
  const [route, routeSet] = useState(location.hash.slice(1) || "home"),
    [newFiles, start] = useState<File[] | null>(null),
    [q, search] = useState("");
  useEffect(() => {
    window.onhashchange = () => {
      routeSet(location.hash.slice(1) || "home");
      if (location.hash !== "#list") search("");
      window.scrollTo(0, 0);
    };
  }, []);
  const [page, id, selected] = route.split("/");
  const { toast, go } = useApp();
  const { data: prefs, error } = useQuery({
    queryKey: ["prefs"],
    queryFn: () => api("settings"),
  });
  const { data: jobs = [] } = useQuery({
    queryKey: ["jobs"],
    queryFn: () => api("jobs"),
    enabled: !!prefs && location.pathname.startsWith("/admin"),
    refetchInterval: 5000,
  });
  if (!prefs)
    return error ? <Login /> : <div className="empty">正在连接工作台…</div>;
  if (isInstitutionJoin()) return (
    <div className="ac-login"><section className="ac-card">
      <h1>你已登录 {prefs.organization}</h1>
      <p>要使用邀请码注册另一个账号，请先退出当前账号。</p>
      <Account prefs={prefs} />
      <a href="/">返回工作台</a>
    </section></div>
  );
  const admin = prefs.role === "admin";
  const allowed = permitted(prefs);
  const isStudio = page === "studio";
  const space =
    isStudio && allowed.includes("studio")
      ? "studio"
      : workspace === "professional" && allowed.includes(workspace)
        ? "professional"
        : "ordinary";
  const professional = space === "professional";

  const registration = isAdminRegistration();
  if (location.pathname.replace(/\/$/, "") === "/platform/accounts")
    return admin && prefs.platform ? (
      <><PlatformAccounts prefs={prefs} />{toast && <div className="toast">{toast}</div>}</>
    ) : <p>此页面仅向平台管理员开放。<a href="/">返回工作台</a></p>;
  if (location.pathname.replace(/\/$/, "") === "/admin" || registration)
    return admin && (!registration || prefs.platform) ? (
      <>
        <Admin prefs={prefs} jobs={jobs} />
        {toast && <div className="toast">{toast}</div>}
      </>
    ) : (
      <p>
        {registration ? "只有平台管理员可以创建管理员。" : "没有管理权限。"}
        <a href="/">返回工作台</a>
      </p>
    );
  return (
    <div
      className={"df-shell " + (selected === "document" ? "paper-only" : "")}
    >
      <a
        className="skip-main"
        href="#content"
        onClick={(e) => {
          e.preventDefault();
          document.getElementById("content")?.focus();
        }}
      >
        跳到正文
      </a>
      <Rail key={ownerKey(prefs)} {...{ prefs, page, space, route, start }} />
      <main
        tabIndex={-1}
        id="content"
        className={page === "task" ? "wide" : ""}
      >
        {page === "issues" && (
          <input
            type="search"
            className="df-find"
            aria-label="搜索问题库"
            placeholder="搜索报告、问题或说明"
            value={q}
            onChange={(e) => search(e.target.value)}
          />
        )}
        {!prefs.config?.configured && page !== "settings" && (
          <div className="df-bar" role="status">
            <b>尚未配置机构模型服务</b>
            {admin ? <a href="#settings">打开模型设置</a> : <span>请联系机构管理员配置。</span>}
          </div>
        )}
        <Recovery key={ownerKey(prefs)} prefs={prefs} />
        {page === "settings" ? (
          admin ? <Studio prefs={prefs} settings={true} platform={Boolean(prefs.platform && id === "platform")} /> : (
            <section className="panel padded stack">
              <h1>机构模型</h1>
              <p>{prefs.config?.configured ? `${prefs.config.source === "platform" ? "沿用平台默认模型" : "沿用机构设置的模型"} · ${prefs.config.model}` : "请联系机构管理员配置模型。"}</p>
            </section>
          )
        ) : isStudio ? (
          allowed.includes("studio") ? (
            <Studio prefs={prefs} />
          ) : (
            <p>此账号未开放 AI 工作室</p>
          )
        ) : page === "issues" ? (
          <Issues query={q} prefs={prefs} />
        ) : page === "knowledge" ? (
          <Knowledge prefs={prefs} />
        ) : page === "task" ? (
          <TaskPage
            route={route}
            professional={professional}
            prefs={prefs}
            key={route}
            id={id}
          />
        ) : ["home", "list", "pending", "running", "done", "cost"].includes(
            page,
          ) ? (
          <Center
            key={ownerKey(prefs) + page}
            prefs={prefs}
            page={page}
            start={start}
          />
        ) : (
          <Options key={page} page="kb" prefs={prefs} />
        )}
      </main>
      {newFiles && (
        <NewJob
          professional={professional}
          files={newFiles}
          setFiles={start}
          prefs={prefs}
          close={() => start(null)}
        />
      )}
      {toast && <div className="toast">{toast}</div>}
    </div>
  );
}
createRoot(document.getElementById("root")!).render(
  <QueryClientProvider client={cache}>
    <App />
  </QueryClientProvider>,
);
