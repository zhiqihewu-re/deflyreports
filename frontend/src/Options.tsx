import { Studio } from "./Studio";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Search, Database, ArrowRight, BookOpen } from "lucide-react";
import { api } from "./api";
export function Options({ page, prefs }) {
  const [q, edit] = useState(
      decodeURIComponent(location.hash.split("/").slice(1).join("/")),
    ),
    [query, search] = useState(q),
    [std, open] = useState(""),
    [keyword, kw] = useState(""),
    [term, find] = useState("");
  const health = useQuery({
    queryKey: ["health"],
    queryFn: () => api("health"),
    enabled: page === "services",
    refetchInterval: 30000,
  });
  const list = useQuery({
    queryKey: ["std", query],
    queryFn: () => api("standards?q=" + encodeURIComponent(query)),
    enabled: page === "kb",
  });
  const detail = useQuery({
    queryKey: ["kb", std, term],
    queryFn: () =>
      api(
        "clauses?code=" +
          encodeURIComponent(std) +
          "&q=" +
          encodeURIComponent(term),
      ),
    enabled: !!std,
  });
  if (page === "services")
    return (
      <>
        <div className="row title">
          <h1>系统服务</h1>
          <button onClick={() => health.refetch()}>刷新</button>
        </div>
        <Studio prefs={prefs} settings={true} />
        <div className="grid2">
          <section className="panel padded">
            <h3>本地服务</h3>
            {Object.entries(health.data || {}).map(([k, v]) => (
              <div className="finding" key={k}>
                <Database />
                {k}
                <span className={"tag " + (v ? "green" : "red")}>
                  {v ? "可访问" : "连接失败"}
                </span>
              </div>
            ))}
          </section>
          <section className="panel padded">
            <h3>当前工作空间</h3>
            <p>
              {prefs.user} · {prefs.role}
            </p>
            <p>任务引擎　{prefs.engine}</p>
            <p>标准库账号　std_app_ro · 只读</p>
            <p>业务数据与标准目录独立存放。任务保留模型配置快照和执行日志。</p>
            <button
              disabled={prefs.dev}
              onClick={async () => {
                await api("auth/logout", {});
                sessionStorage.removeItem("token");
                location.reload();
              }}
            >
              清除会话
            </button>
          </section>
        </div>
      </>
    );
  return (
    <>
      <div className="row title">
        <h1>标准知识库</h1>
        <span className="tag green">只读访问</span>
      </div>
      <div className="grid2 reverse">
        <section className="panel padded">
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault();
              search(q);
              open("");
            }}
          >
            <input
              value={q}
              onChange={(e) => edit(e.target.value)}
              placeholder="输入标准号或名称"
            />
            <button className="primary">
              <Search />
              搜索
            </button>
          </form>
          <p>
            {list.isLoading
              ? "查询中…"
              : list.data?.length + " 条结果 · 最多显示 60 条"}
          </p>
          {(list.data || []).map((a) => (
            <button
              className={"cite " + (std === a.std_code ? "sel" : "")}
              key={a.std_code}
              onClick={() => {
                open(a.std_code);
                kw("");
                find("");
              }}
            >
              <b>
                {a.std_code}{" "}
                <small>
                  {a.is_current ? "现行" : "非现行"} · {a.implement_date} 实施
                </small>
              </b>
              {a.std_name}
            </button>
          ))}
        </section>
        <section className="panel padded">
          {std ? (
            <>
              <h3>{std}</h3>
              <form
                className="row my-4"
                onSubmit={(e) => {
                  e.preventDefault();
                  find(keyword);
                }}
              >
                <input
                  placeholder="检索具体参数、设备或条文"
                  value={keyword}
                  onChange={(e) => kw(e.target.value)}
                />
                <button>
                  检索
                  <ArrowRight />
                </button>
              </form>
              {detail.isFetching && <p>正在检索标准表和向量库…</p>}
              <h4>标准片段</h4>
              {detail.data?.error && <p>{detail.data.error}</p>}
              {detail.data?.hits.map((x) => (
                <blockquote key={x.id}>
                  <b>
                    {x.title_path}{" "}
                    {x.page_start > 0 ? "第 " + x.page_start + " 页" : ""}
                  </b>
                  <p>{x.content}</p>
                </blockquote>
              ))}
              <h4>结构化数据</h4>
              {["equipment", "steps", "rows"].map((k, i) => (
                <details key={k}>
                  <summary>
                    {["设备要求", "试验步骤", "指标及方法"][i]} ·{" "}
                    {detail.data?.data[k]?.length || 0}
                  </summary>
                  {detail.data?.data[k]?.map((r, j) => (
                    <blockquote key={j}>
                      {Object.entries(r).map(
                        ([a, b]: any) =>
                          b && (
                            <div key={a}>
                              <small>{a}　</small>
                              {b}
                            </div>
                          ),
                      )}
                    </blockquote>
                  ))}
                </details>
              ))}
            </>
          ) : (
            <div className="empty">
              <BookOpen />
              选择左侧标准，查看技术要求和条文
            </div>
          )}
        </section>
      </div>
    </>
  );
}
