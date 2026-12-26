import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";

const resource = "admin/integration/clients";

export function IntegrationAdmin({ orgs }) {
  const clients = useQuery({ queryKey: [resource], queryFn: () => api(resource) });
  const [issued, setIssued] = useState("");
  const [busy, setBusy] = useState(false);

  async function update(path, data, method = "POST") {
    setBusy(true);
    setIssued("");
    try {
      const result = await api(path, data, method);
      if (result.api_key) setIssued(result.api_key);
      await clients.refetch();
    } catch {
      // api displays the server error.
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="stack">
      <h1>公司集成</h1>
      <form className="panel padded stack" onSubmit={(event) => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        void update(resource, { name: String(form.get("name")).trim() });
      }}>
        <label>应用名称 <input name="name" required maxLength={100} pattern="[A-Za-z0-9_.\-]+" /></label>
        <button disabled={busy}>建立应用并签发 API Key</button>
      </form>
      {issued && (
        <section className="panel padded stack">
          <label>本次签发的 API Key <input readOnly value={issued} onFocus={(event) => event.target.select()} /></label>
          <button onClick={() => setIssued("")}>已保存，关闭</button>
        </section>
      )}
      {clients.error && <p role="alert">{clients.error.message}</p>}
      {clients.data?.map((client) => {
        const path = `${resource}/${client.id}`;
        return (
          <section key={client.id} className="panel padded stack">
            <h2>{client.name} · {client.enabled ? "启用" : "停用"}</h2>
            <div className="row">
              <button disabled={busy} onClick={() => update(path, { enabled: !client.enabled }, "PUT")}>
                {client.enabled ? "停用" : "启用"}
              </button>
              <button disabled={busy} onClick={() => {
                if (confirm("轮换后，旧 API Key 立即失效。继续吗？")) void update(`${path}/rotate`, {});
              }}>轮换 Key</button>
            </div>
            {client.tenants.map((entry) => (
              <div key={entry.external_id} className="row">
                <span>{entry.external_id} → {orgs.find((org) => org.id === entry.organization)?.name ?? entry.organization}</span>
                <span>{entry.enabled ? entry.review ? "允许派发" : "仅入库" : "已停用"}</span>
                <button disabled={busy} onClick={() => update(`${path}/tenants`, { ...entry, enabled: !entry.enabled }, "PUT")}>
                  {entry.enabled ? "停用租户" : "启用租户"}
                </button>
                <button disabled={busy || !entry.enabled} onClick={() => {
                  if (entry.review || confirm("开启后使用本机构模型和单卷限额派发审查。继续吗？")) {
                    void update(`${path}/tenants`, { ...entry, review: !entry.review }, "PUT");
                  }
                }}>{entry.review ? "改为仅入库" : "允许派发"}</button>
              </div>
            ))}
            <form className="row" onSubmit={(event) => {
              event.preventDefault();
              const form = new FormData(event.currentTarget);
              void update(`${path}/tenants`, {
                external_id: String(form.get("tenant")).trim(), organization: form.get("org"),
              }, "PUT");
            }}>
              <label>外部租户 ID <input name="tenant" required maxLength={128} /></label>
              <label>Defly 机构 <select required name="org" defaultValue="">
                <option value="" disabled>请选择机构</option>
                {orgs.filter((org) => org.enabled).map((org) => <option key={org.id} value={org.id}>{org.name}</option>)}
              </select></label>
              <button disabled={busy}>登记租户</button>
            </form>
          </section>
        );
      })}
    </section>
  );
}
