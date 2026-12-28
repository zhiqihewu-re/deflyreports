import { PlatformAccounts } from "./PlatformAccounts";

import { Knowledge } from "./Knowledge";
import { IntegrationAdmin } from "./IntegrationAdmin";
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import * as Dialog from "@radix-ui/react-dialog";
import {
  CircleUserRound,
  ShieldCheck,
  ArrowLeft,
  X,
  Building2,
  ChevronDown,
} from "lucide-react";
import { api, cache, date, elapsed, money, refresh, useApp } from "./api";
import { Options } from "./Options";
import "./accounts.css";

function sessionChanged() {
  const bus = new BroadcastChannel("metra-session");
  bus.postMessage("reload");
  bus.close();
}

export function isAdminRegistration() {
  return location.pathname.replace(/\/$/, "") === "/admin/register";
}

export function isInstitutionJoin() {
  return location.pathname.replace(/\/$/, "") === "/join";
}

const labels = {
  login: "登录",
  register: "注册账号",
  reset: "重置密码",
  token: "访问令牌",
  password: "修改密码",
  logout: "退出登录",
  policy: "修改注册方式",
  invite: "发放邀请",
  create: "创建账号",
  org: "创建机构",
  role: "修改角色",
  revoke: "撤销会话",
  toggle: "调整账号状态",
  "toggle-org": "调整机构状态",
  grant: "更改报告授权",
};
function fields(form) {
  return Object.fromEntries(new FormData(form).entries());
}
function Password({ label = "密码", name = "password", current = false }) {
  return (
    <label>
      {label}
      <input
        required
        type="password"
        name={name}
        minLength={current ? 1 : 8}
        maxLength={512}
        autoComplete={current ? "current-password" : "new-password"}
        placeholder={current ? "请输入密码" : "至少 8 个字符"}
      />
    </label>
  );
}
function Username() {
  return (
    <label>
      用户名
      <input
        name="name"
        required
        minLength={3}
        maxLength={80}
        autoComplete="username"
        placeholder="3 至 80 个字符"
      />
    </label>
  );
}

export function Login() {
  const joining = isInstitutionJoin();
  const info = useQuery({
    queryKey: ["auth-info"],
    queryFn: () => api("auth/info"),
  }).data;
  const [mode, change] = useState(joining ? "register" : "login"),
    [error, setError] = useState(""),
    [busy, wait] = useState(false);
  const [invitation, setInvitation] = useState(() => joining ? new URLSearchParams(location.hash.slice(1)).get("invite") || "" : "");
  const [institution, setInstitution] = useState<{ organization: string; role: string } | null>(null);
  useEffect(() => {
    if (joining && location.hash.startsWith("#invite=")) history.replaceState(null, "", location.pathname);
  }, [joining]);
  async function submit(e) {
    e.preventDefault();
    const body = fields(e.currentTarget);
    wait(true);
    setError("");
    try {
      if (joining && !institution) {
        setInstitution(await api("auth/invitation", { token: invitation.trim() }));
        return;
      }
      if (mode === "token") {
        sessionStorage.setItem("token", String(body.token).trim());
        await api("settings");
      } else {
        sessionStorage.removeItem("token");
        await api("auth/" + mode, body);
        sessionChanged();
      }
      if (joining) location.replace("/");
      else if(location.pathname==="/" && !location.hash){
        const account=await api("settings");
        sessionStorage.removeItem("review-space");
        if(account.role==="admin")location.replace("/admin");
        else {history.replaceState(null,"","/#list");location.reload()}
      }else location.reload();
    } catch (err: any) {
      sessionStorage.removeItem("token");
      setError(
        err.message === "需要登录"
          ? "登录失败，请检查账号、密码或令牌"
          : err.message,
      );
    } finally {
      wait(false);
    }
  }
  return (
    <div className="ac-login">
      <div className="ac-card">
        <div className="ac-brand">
          <Brand/>
        </div>
        <h1>{joining ? "加入机构" : mode === "login" ? "登录工作台" : labels[mode]}</h1>
        {isAdminRegistration() && mode === "login" && (
          <p>请先使用平台管理员账号登录，登录后即可创建管理员。</p>
        )}
        <form key={mode} onSubmit={submit}>
          {mode === "reset" && (
            <p>
              尚未配置邮件服务。请联系管理员领取一次性重置码，15 分钟内有效。
            </p>
          )}
          {joining && <p>请填写机构管理员发放的邀请码。系统会显示你将加入的机构和角色。</p>}
          {joining && institution && <p role="status"><strong>{institution.organization}</strong> · {institution.role}</p>}
          {(mode === "login" || (joining && institution)) && <Username />}
          {joining ? (
            <label>
              机构邀请码
              <input type="password" name="token" required maxLength={128} autoComplete="off"
                value={invitation} onChange={(e) => { setInvitation(e.target.value); setInstitution(null); setError(""); }} />
            </label>
          ) : mode !== "login" && (
            <label>
              {mode === "token" ? "访问令牌" : "一次性重置码"}
              <input
                type="password"
                name="token"
                autoComplete="off"
                required
              />
            </label>
          )}
          {mode !== "token" && (!joining || institution) && (
            <Password
              current={mode === "login"}
              label={mode === "reset" ? "新密码" : "密码"}
            />
          )}
          {error && (
            <p className="ac-error" role="alert">
              {error}
            </p>
          )}
          <button className="ac-primary" disabled={busy}>
            {busy
              ? "正在提交…"
              : joining ? institution ? "注册并加入机构" : "核对机构"
              : mode === "token"
                ? "使用令牌登录"
                : labels[mode]}
          </button>
        </form>
        <div className="ac-row">
          {joining ? <a href="/">返回登录</a> : !isAdminRegistration() && <a href="/join">使用邀请码加入机构</a>}
          {!joining && ["login", "reset", ...(info?.external ? ["token"] : [])]
            .filter((k) => k !== mode)
            .map((k) => (
              <button
                key={k}
                className="ac-link"
                onClick={() => {
                  change(k);
                  setError("");
                }}
              >
                {k === "reset" ? "忘记密码" : labels[k]}
              </button>
            ))}
        </div>
        {info && !info.initialized && !info.external && (
          <p>
            尚未初始化平台管理员。请部署人员在应用目录执行{" "}
            <code>python -m backend.accounts bootstrap 用户名</code>。
          </p>
        )}
      </div>
    </div>
  );
}

function Popup({ title, children, close }) {
  return (
    <Dialog.Root open onOpenChange={(v) => !v && close()}>
      <Dialog.Portal>
        <Dialog.Overlay className="ac-overlay" />
        <Dialog.Content className="ac-popup" aria-describedby={undefined}>
          <div className="row">
            <Dialog.Title>{title}</Dialog.Title>
            <Dialog.Close aria-label="关闭">
              <X />
            </Dialog.Close>
          </div>
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

import {Brand,Center} from "./Center";
export function Account({ prefs }) {
  const [show, open] = useState(false),
    [error, setError] = useState("");
  useEffect(() => {
    const bus = new BroadcastChannel("metra-session");
    bus.onmessage = () => location.reload();
    const unsubscribe = cache.getQueryCache().subscribe((event) => {
      if (
        event.type === "updated" &&
        event.action.type === "error" &&
        event.query.state.error?.message === "需要登录"
      )
        location.reload();
    });
    const onRestore = (event: PageTransitionEvent) => {
      if (event.persisted) location.reload();
    };
    window.addEventListener("pageshow", onRestore);
    return () => {
      bus.close();
      unsubscribe();
      window.removeEventListener("pageshow", onRestore);
    };
  }, []);
  async function auth(action, data = {}) {
    try {
      await api("auth/" + action, data);
      sessionChanged();
      if (action === "logout") {
        sessionStorage.removeItem("token");
        history.replaceState(null, "", "/");
        location.reload();
        return;
      }
      open(false);
      useApp.getState().notify("密码已更新，其他会话已退出");
    } catch (err: any) {
      setError(err.message);
    }
  }
  return (
    <>
      <button
        className="ac-user"
        onClick={() => {
          open(true);
          setError("");
        }}
        title="个人中心"
      >
        <CircleUserRound />
        {prefs.user}
        <ChevronDown />
      </button>
      {show && (
        <Popup title="个人中心" close={() => open(false)}>
          <h3>{prefs.user}</h3>
          <p>
            {prefs.label} · {prefs.organization || prefs.tenant}
          </p>
          {prefs.role === "admin" && <a href={prefs.platform ? "/platform/accounts" : "/admin"}>进入管理后台 →</a>}
          {prefs.dev ? (
            <p>仅限本机的开发会话。初始化平台管理员后，此入口自动关闭。</p>
          ) : (
            <>
              {!prefs.external && (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    auth("password", fields(e.currentTarget));
                  }}
                >
                  <Password label="原密码" name="old" current />
                  <Password label="新密码" />
                  <button className="ac-primary">修改密码并退出其他会话</button>
                </form>
              )}
              <button className="ac-signout" onClick={() => auth("logout")}>
                退出登录
              </button>
            </>
          )}
          {error && (
            <p role="alert" className="ac-error">
              {error}
            </p>
          )}
        </Popup>
      )}
    </>
  );
}

export function Admin({ prefs, jobs }) {
  const data = useQuery({
    queryKey: ["admin"],
    queryFn: () => api("admin"),
    enabled: prefs.role === "admin",
  });
  const [page, tab] = useState(()=>location.hash.slice(1)||(prefs.platform&&!isAdminRegistration()?"platform":"users")),
    [tenant, select] = useState(()=>prefs.platform&&sessionStorage.getItem("admin-org:"+prefs.id)||prefs.tenant),
    [busy, wait] = useState(false),
    [dialog, edit] = useState<any>(() =>
      prefs.platform && isAdminRegistration()
        ? { action: "create", administrator: true }
        : null,
    ),
    [message, notify] = useState(""),
    [search, find] = useState("");
  useEffect(()=>{
    const sync=()=>tab(location.hash.slice(1)||(prefs.platform?"platform":"users"));
    window.addEventListener("hashchange",sync);return ()=>window.removeEventListener("hashchange",sync);
  },[prefs.platform]);
  useEffect(()=>{if(prefs.platform)sessionStorage.setItem("admin-org:"+prefs.id,tenant)},[tenant]);
  if (prefs.role !== "admin")
    return (
      <div className="ac-login">
        <div className="ac-card">
          仅管理员可访问管理后台。<a href="/">返回工作台</a>
        </div>
      </div>
    );
  const d = data.data;
  if (!d)
    return (
      <div className="ac-login">
        {data.error?.message || "正在加载管理后台…"}
      </div>
    );
  const org = d.orgs.find((o) => o.id === tenant),
    users = d.users.filter((u) => u.tenant === tenant),
    usage = d.usage.find((u) => u.tenant === tenant);
  const pages = {
    ...(prefs.platform?{platform:"机构与账号"}:{}),
    users: "用户与权限",
    org: "注册策略",
    ...(prefs.platform ? { integration: "公司集成" } : {}),
    knowledge: "规范资料",
    jobs: "任务管理",
    plans: "方案授权",

    usage: "用量与费用",
    services: "模型与服务",
    audit: "操作审计",
  };
  async function run(action, values = {}) {
    wait(true);
    notify("");
    try {
      const result = await api("admin/" + action, { tenant, ...values });
      await data.refetch();
      if (action === "org") select(result.tenant);
      edit(result.token ? { token: result.token, action } : null);
      notify(
        result.granted !== undefined
          ? result.granted
            ? "已授予报告访问权"
            : "已撤销报告访问权"
          : "操作已保存",
      );
      await refresh();
    } catch (err: any) {
      if (dialog) edit({ ...dialog, error: err.message });
      else notify(err.message);
    } finally {
      wait(false);
    }
  }
  const draw = (action, user?: any) => edit({ action, user });
  const action = dialog?.action,
    user = dialog?.user;
  const local = tenant === prefs.tenant;
  const specific = ["org", "usage", "users", "audit"].includes(page);
  return (
    <div className="ac-admin">
      <div className="ac-bar">
        <div className="ac-brand">
          <Brand/> {prefs.platform?"平台管理":"机构管理"}
        </div>
        <div className="ac-row">

          <a href="/">
            <ArrowLeft size={15} />
            返回工作台
          </a>
          <Account prefs={prefs} />
        </div>
      </div>
      <div className="ac-shell management-shell">
        <nav aria-label="管理功能">
          {Object.entries(pages).map(([k, v]) => (
            <button
              key={k}
              aria-current={k===page?"page":undefined} className={k === page ? "ac-picked" : ""}
              onClick={() => {
                notify("");
                location.hash=k;tab(k);find("");
              }}
            >
              {v}
            </button>
          ))}
        </nav>
        <main className="ac-body">
          {page!=="platform"&&<div className="ac-context">
            <Building2 size={18} />
            {specific && prefs.platform ? (
              <select
                aria-label="管理机构"
                value={tenant}
                onChange={(e) => {
                  select(e.target.value);find("");
                  notify("");
                }}
              >
                {!org&&<option value={tenant}>请选择机构</option>}
                {d.orgs.map((o) => (
                  <option value={o.id} key={o.id}>
                    {o.name}
                    {!o.enabled ? " · 已停用" : ""}
                  </option>
                ))}
              </select>
            ) : (
              <b>{prefs.organization || prefs.tenant}</b>
            )}
            <small>
              {specific ? "当前管理机构" : page==="integration"?"平台范围": "仅当前登录机构"}　/　{prefs.label}
            </small>
          </div>}
          {message && (
            <p className="ac-notice" role="status">
              {message}
            </p>
          )}
          {page === "platform" && prefs.platform ? (
            <PlatformAccounts selected={tenant} select={select}/>
          ) : page==="jobs" ? (
            <Center prefs={prefs} page="list" start={()=>{}} management/>
          ) : specific&&!org ? (
            <p>请选择可管理的机构。</p>
          ) : page === "integration" && prefs.platform ? (
            <IntegrationAdmin orgs={d.orgs} />
          ) : page === "plans" ? (
            <SharedPlans />
          ) : page === "knowledge" ? (
            <Knowledge prefs={prefs} />
          ) : page === "services" ? (
            <Options page={page} key={page} prefs={prefs} />
          ) : (
            <>
              <div className="row title">
                <h1>{pages[page]}</h1>
                <div className="ac-row">
                  {page === "users" && (
                    <>
                      <button
                        disabled={org.policy === "管理员创建" || !org.enabled}
                        onClick={() => draw("invite")}
                      >
                        生成邀请码
                      </button>
                      <button
                        className="ac-primary"
                        disabled={!org.enabled}
                        onClick={() => draw("create")}
                      >
                        创建账号
                      </button>
                    </>
                  )}
                  {page === "org" && prefs.platform && (
                    <button className="ac-primary" onClick={() => draw("org")}>
                      新建机构
                    </button>
                  )}
                </div>
              </div>
              {page === "users" && (
                <>
                  <section className="panel padded">
                    <div className="row">
                      <h3>本机构工作台账号 · {users.length}</h3>
                      <div>
                        <input
                          value={search}
                          onChange={(e) => find(e.target.value)}
                          placeholder="查找用户名"
                        />
                      </div>
                    </div>
                    <p>
                      审核员查看本人提交的报告。普通成员可查看本人或经授权的报告。机构管理员可查看本机构全部报告，并管理机构账号和模型。
                    </p>
                    {users
                      .filter((u) => u.name.includes(search.trim()))
                      .map((u) => (
                        <div className="ac-person" key={u.id}>
                          <div>
                            <b>{u.name}</b>
                            <p>
                              {d.roles[u.role]} ·{" "}
                              {u.enabled ? "使用中" : "已禁用"}
                            </p>
                          </div>
                          {u.id === prefs.id ? (
                            <small>我的账号</small>
                          ) : !prefs.platform && u.role === "admin" ? (
                            <small>受保护账号</small>
                          ) : (
                            <div className="ac-row">
                              {u.role === "member" && local && (
                                <button onClick={() => draw("grant", u)}>
                                  报告授权
                                </button>
                              )}
                              <button onClick={() => draw("role", u)}>
                                角色
                              </button>
                              <button onClick={() => draw("revoke", u)}>
                                撤销会话
                              </button>
                              <button
                                disabled={!u.enabled}
                                onClick={() => draw("reset", u)}
                              >
                                重置密码
                              </button>
                              <button onClick={() => draw("toggle", u)}>
                                {u.enabled ? "禁用" : "解禁"}
                              </button>
                            </div>
                          )}
                        </div>
                      ))}
                    {!users.length && <p>尚无账号。请为机构创建首个管理员。</p>}
                  </section>
                </>
              )}
              {page === "org" && (
                <section className="panel padded">
                  <div className="row">
                    <h3>
                      {org.name} · {org.enabled ? "正常" : "停用"}
                    </h3>
                    {prefs.platform && !local && (
                      <button onClick={() => draw("toggle-org")}>
                        {org.enabled ? "停用机构" : "恢复机构"}
                      </button>
                    )}
                  </div>
                  <p>
                    邀请注册由管理员发码，个人自行设置用户名和密码。选择「管理员创建」后，由管理员直接开户，尚未使用的邀请码将失效。
                  </p>
                  <div className="ac-row">
                    {["邀请", "管理员创建"].map((p) => (
                      <button
                        key={p}
                        disabled={busy}
                        className={org.policy === p ? "ac-primary" : ""}
                        onClick={() => {
                          if (org.policy !== p)
                            edit({ action: "policy", policy: p });
                        }}
                      >
                        {p}
                      </button>
                    ))}
                  </div>
                  <p>邮件服务未配置。密码找回采用管理员发放的一次性重置码。</p>
                </section>
              )}
              {page === "usage" && (
                <section className="panel padded">
                  <h3>{org.name} · 审查任务累计</h3>
                  <div className="ac-person">
                    <strong>{usage?.n || 0} 份任务</strong>
                    <strong>
                      {(usage?.tokens || 0).toLocaleString()} Token
                    </strong>
                    <strong>{money(usage?.cost)}</strong>
                  </div>
                  {local && <a href="/#cost">查看任务用量明细 →</a>}
                </section>
              )}
              {page === "audit" && (
                <section className="panel padded">
                  <h3>最近操作</h3>
                  {d.audit
                    .filter((a) => a.tenant === tenant)
                    .map((a, i) => (
                      <div className="ac-person" key={i}>
                        <div>
                          <b>{a.user}</b>　{labels[a.action] || a.action}
                          <p>
                            {users.find((u) => u.id === a.target)?.name ||
                              a.target}
                          </p>
                        </div>
                        <small>{date(a.stamp)}</small>
                      </div>
                    ))}
                </section>
              )}
            </>
          )}
        </main>
      </div>
      {dialog && (
        <Popup title={dialog.administrator ? "创建管理员" : labels[action]} close={() => edit(null)}>
          {dialog.token ? (
            <>
              <p>
                请将凭据安全交给本人。关闭后无法再次查看。有效期为
                {action === "invite" ? " 24 小时" : " 15 分钟"}，只能使用一次。
              </p>
              <input
                readOnly
                aria-label="一次性凭据"
                value={dialog.token}
                onFocus={(e) => e.target.select()}
              />
              {action === "invite" && (
                <label>
                  加入机构链接
                  <input readOnly value={new URL(`/join#invite=${encodeURIComponent(dialog.token)}`, location.origin).href} onFocus={(e) => e.target.select()} />
                </label>
              )}
              <button className="ac-signout" onClick={() => edit(null)}>
                已保存，关闭
              </button>
            </>
          ) : (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                run(action, {
                  ...fields(e.currentTarget),
                  id: user?.id,
                  policy: dialog.policy,
                });
              }}
            >
              <p>
                {org.name} {user ? " / " + user.name : ""}
              </p>
              {action === "org" && (
                <label>
                  新机构名称
                  <input required name="name" />
                </label>
              )}
              {action === "create" && (
                <>
                  <Username />
                  <Password />
                </>
              )}
              {dialog.administrator && <input type="hidden" name="role" value="admin" />}
              {!dialog.administrator && ["create", "invite", "role"].includes(action) && (
                <label>
                  角色
                  <select name="role" defaultValue={user?.role || "reviewer"}>
                    {[
                      "member",
                      "reviewer",
                      ...(prefs.platform && action !== "invite"
                        ? ["admin"]
                        : []),
                    ].map((k) => (
                      <option key={k} value={k}>
                        {d.roles[k]}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {action === "grant" && (
                <label>
                  选择报告以切换授权
                  <select required name="job" defaultValue="">
                    <option value="" disabled>
                      选择报告
                    </option>
                    {jobs
                      .filter((j) => j.plan?.owner !== user.id)
                      .map((j) => (
                        <option key={j.id} value={j.id}>
                          {d.grants.some(
                            (g) => g.job === j.id && g.id === user.id,
                          )
                            ? "撤销"
                            : "授权"}{" "}
                          · {j.name} · {date(j.created)}
                        </option>
                      ))}
                  </select>
                </label>
              )}
              {action === "policy" && (
                <p>
                  将注册方式改为「{dialog.policy}」？
                  {dialog.policy === "管理员创建"
                    ? "未使用的邀请码将立即失效。"
                    : ""}
                </p>
              )}
              {["toggle", "reset", "revoke", "role", "toggle-org"].includes(
                action,
              ) && (
                <p>
                  {action === "toggle"
                    ? (user.enabled ? "禁用" : "解禁") + "此账号。"
                    : action === "toggle-org"
                      ? (org.enabled ? "停用" : "启用") + "此机构。"
                      : action === "reset"
                        ? "生成一次性重置码。"
                        : ""}
                  此操作会注销相关会话并撤销旧的重置码。
                </p>
              )}
              {dialog.error && (
                <p className="ac-error" role="alert">
                  {dialog.error}
                </p>
              )}
              <button className="ac-primary" disabled={busy}>
                {busy ? "正在保存…" : "确认"}
              </button>
            </form>
          )}
        </Popup>
      )}
    </div>
  );
}

function SharedPlans() {
  const query = useQuery({
    queryKey: ["shared-plans"],
    queryFn: () => api("review/versions"),
  });
  const items = query.data?.filter(
    (v) => v.audience === "全机构" || v.audience === "机构审核员",
  );
  return (
    <div className="stack">
      <h1>方案授权</h1>
      <section className="panel padded stack">
        <p>
          管理当前登录机构可选的审查方案。撤回后，其他用户无法再从机构列表启用该版本，已复制的个人方案与已授权任务保持原配置。
        </p>
        <a href="/#studio/versions">前往 AI 工作室发布机构方案</a>
        {items?.map((v) => (
          <div key={v.id} className="ac-person">
            <div>
              <b>
                {v.plan.profileName} · {v.audience}
              </b>
              <p>
                {date(v.created)} · {v.plan.model}
              </p>
            </div>
            <button
              disabled={v.legacy}
              onClick={async () => {
                if (confirm("撤回该机构版本？")) {
                  await api("review/versions/" + v.id + "/revoke", {});
                  await query.refetch();
                  await cache.invalidateQueries({ queryKey: ["versions"] });
                }
              }}
            >
              {v.legacy ? "历史方案 · 只读" : "撤回授权"}
            </button>
          </div>
        ))}
        {items && !items.length && <p>暂无发布的机构方案</p>}
      </section>
    </div>
  );
}
