import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Account } from "./Account";
import { api, cache, date } from "./api";

const path = "platform/accounts";
const roles = { admin: "机构管理员", reviewer: "审核员", member: "成员", platform: "平台管理员" };

export function PlatformAccounts({ prefs }) {
  const [selected, select] = useState("");
  const [query, search] = useState("");
  const [offset, paginate] = useState(0);
  const [busy, setBusy] = useState(false);
  const [resetCode, setResetCode] = useState("");
  const overview = useQuery({ queryKey: [path], queryFn: () => api(path) });
  const orgs = overview.data?.organizations ?? [];
  const org = orgs.find((row) => row.id === selected) ?? orgs[0];
  const resource = org ? `${path}/organizations/${encodeURIComponent(org.id)}` : "";
  const users = useQuery({
    queryKey: [path, org?.id, query, offset],
    queryFn: () => api(`${resource}/users?${new URLSearchParams({ offset: String(offset), q: query })}`),
    enabled: Boolean(org),
  });

  async function update(endpoint, data, method = "POST") {
    setBusy(true);
    setResetCode("");
    try {
      const result = await api(endpoint, data, method);
      if (result.token) setResetCode(result.token);
      if (result.tenant) {
        select(result.tenant);
        search("");
        paginate(0);
      }
      await cache.invalidateQueries({ queryKey: [path] });
      return true;
    } catch {
      return false;
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="ac-admin">
      <header className="ac-bar">
        <b>Defly · 平台账户管理</b>
        <div className="ac-row"><a href="/admin">管理工作台</a><a href="/">返回工作台</a><Account prefs={prefs} /></div>
      </header>
      <main className="ac-body stack">
        <h1>全平台机构与用户</h1>
        <p>先建机构，再为需要登录工作台的机构创建首位机构管理员。机构管理员可在自己的管理工作台邀请或创建审核员。</p>
        {overview.isPending && <p>正在读取平台账户…</p>}
        {overview.error && <p role="alert">{overview.error.message}</p>}
        {overview.data && (
          <section className="panel padded stack">
            <div className="ac-row">
              <strong>{overview.data.organizationCount} 家机构</strong>
              <strong>{overview.data.userCount} 名机构用户</strong>
              <span>{overview.data.enabledUserCount} 名可登录机构用户</span>
            </div>
            <div>平台管理员：{overview.data.platformAccounts?.map((account) =>
              account.name + (account.enabled ? "" : "（已停用）"),
            ).join("、") || "暂无"}</div>
            <form className="ac-row" onSubmit={async (event) => {
              event.preventDefault();
              const form = event.currentTarget;
              if (await update(`${path}/organizations`, { name: new FormData(form).get("name") })) form.reset();
            }}>
              <label>新机构名称 <input name="name" required maxLength={100} /></label>
              <button disabled={busy}>创建机构</button>
            </form>
          </section>
        )}
        {org && (
          <>
            <section className="panel padded stack">
              <label>当前机构 <select value={org.id} onChange={(event) => {
                select(event.target.value); search(""); paginate(0); setResetCode("");
              }}>
                {orgs.map((row) => <option key={row.id} value={row.id}>{row.name} · {row.users} 人{row.enabled ? "" : " · 已停用"}</option>)}
              </select></label>
              <div className="ac-row"><strong>{org.enabled ? "机构已启用" : "机构已停用"}</strong><span>注册策略 {org.policy}</span></div>
              <form key={`${org.id}:${org.name}`} className="ac-row" onSubmit={(event) => {
                event.preventDefault();
                void update(`${resource}/name`, { name: new FormData(event.currentTarget).get("name") }, "PUT");
              }}>
                <label>机构名称 <input name="name" defaultValue={org.name} required maxLength={100} /></label>
                <button disabled={busy}>保存名称</button>
              </form>
              {org.canDisable && <button disabled={busy} onClick={() => {
                if (!org.enabled || confirm(`停用 ${org.name} 后，该机构的用户将退出登录。`)) {
                  void update(`${resource}/state`, { enabled: !org.enabled }, "PUT");
                }
              }}>{org.enabled ? "停用机构" : "启用机构"}</button>}
            </section>
            <section className="panel padded stack">
              <h2>机构账号</h2>
              <form key={org.id} className="ac-row" onSubmit={async (event) => {
                event.preventDefault();
                const form = event.currentTarget;
                if (await update(`${resource}/users`, Object.fromEntries(new FormData(form)))) form.reset();
              }}>
                <label>用户名 <input name="name" required minLength={3} maxLength={80} /></label>
                <label>初始密码 <input name="password" required type="password" minLength={8} maxLength={512} autoComplete="new-password" /></label>
                <label>角色 <select name="role" defaultValue="admin"><option value="admin">机构管理员</option><option value="reviewer">审核员</option><option value="member">成员</option></select></label>
                <button disabled={busy || !org.enabled}>创建账号</button>
              </form>
              <label>搜索用户名 <input value={query} onChange={(event) => { search(event.target.value); paginate(0); }} maxLength={80} /></label>
              {resetCode && <div className="ac-row"><label>一次性重置码 <input readOnly value={resetCode} onFocus={(event) => event.target.select()} /></label><button onClick={() => setResetCode("")}>关闭</button></div>}
              {users.isPending && <p>正在加载用户…</p>}
              {users.error && <p role="alert">{users.error.message}</p>}
              {users.data?.items.map((user) => {
                const endpoint = `${resource}/users/${encodeURIComponent(user.id)}`;
                return (
                  <div className="ac-person" key={user.id}>
                    <div><b>{user.name}</b> · {roles[user.role]}<small>创建于 {date(user.created)}</small></div>
                    <span>{!user.enabled ? "账号已停用" : user.effectiveEnabled ? "账号已启用" : "机构停用，无法登录"}</span>
                    {user.role !== "platform" && <div className="ac-row">
                      <select aria-label={`变更 ${user.name} 的角色`} value={user.role} disabled={busy} onChange={(event) => void update(`${endpoint}/role`, { role: event.target.value }, "PUT")}>
                        <option value="admin">机构管理员</option><option value="reviewer">审核员</option><option value="member">成员</option>
                      </select>
                      <button disabled={busy} onClick={() => {
                        if (!user.enabled || confirm(`停用账号 ${user.name} 并撤销会话？`)) {
                          void update(`${endpoint}/state`, { enabled: !user.enabled }, "PUT");
                        }
                      }}>{user.enabled ? "停用" : "启用"}</button>
                      <button disabled={busy || !user.effectiveEnabled} onClick={() => {
                        if (confirm(`为 ${user.name} 生成重置码，并撤销现有会话？`)) void update(`${endpoint}/reset`, {});
                      }}>重置密码</button>
                    </div>}
                  </div>
                );
              })}
              {users.data?.total === 0 && <p>没有匹配的用户。</p>}
              {users.data?.total > 0 && <div className="ac-row">
                <span>共 {users.data.total} 人</span>
                <button disabled={offset === 0} onClick={() => paginate(Math.max(0, offset - users.data.pageSize))}>上一页</button>
                <button disabled={offset + users.data.pageSize >= users.data.total} onClick={() => paginate(offset + users.data.pageSize)}>下一页</button>
              </div>}
            </section>
          </>
        )}
      </main>
    </div>
  );
}
