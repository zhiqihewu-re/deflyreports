import { create } from "zustand";
import { QueryClient } from "@tanstack/react-query";
export const cache = new QueryClient({
  defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
});
export const useApp = create<{
  toast: string;
  go: (x: string) => void;
  notify: (x: string) => void;
}>((set) => ({
  toast: "",
  go: (x) => {
    location.hash = x;
  },
  notify: (x) => {
    set({ toast: x });
    setTimeout(() => set({ toast: "" }), 4000);
  },
}));
export const headers = () => ({
  "X-Metra": "1",
  Authorization: "Bearer " + (sessionStorage.getItem("token") || ""),
});
export async function api(
  path: string,
  data?: any,
  method = "POST",
  binary = false,
) {
  const isForm = data instanceof FormData;
  const res = await fetch("/api/" + path, {
    method: data === undefined ? "GET" : method,
    headers: {
      ...headers(),
      ...(!isForm && data !== undefined
        ? { "Content-Type": "application/json" }
        : {}),
    },
    body: isForm ? data : JSON.stringify(data),
  });
  if (!res.ok) {
    const d = await res.json().catch(() => ({}));
    const error =
      res.status === 401
        ? "需要登录"
        : typeof d.detail === "string"
          ? d.detail
          : d.detail?.[0]?.msg || "请求失败 " + res.status;
    useApp.getState().notify(error);
    throw Object.assign(Error(error), { status: res.status });
  }
  return binary ? res.blob() : res.json();
}
export async function download(path: string, name: string) {
  const url = URL.createObjectURL(await api(path, undefined, "GET", true));
  const a = document.createElement("a");
  a.download = name;
  a.href = url;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 3000);
}
export const refresh = () => cache.invalidateQueries();
export const money = (n: number | null | undefined) =>
  n === null ? "待账单确认" :
  "¥" + Number(n || 0).toFixed(n !== undefined && n > 0 && n < 1 ? 4 : 2);
export const elapsed = (j: any) =>
  j.started
    ? Math.max(0, Math.round((j.ended || Date.now() / 1000) - j.started)) +
      " 秒"
    : "排队中";
export const date = (t: number) =>
  new Date(t * 1000).toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
export const active = (j: any) => ["审查中", "排队中"].includes(j?.state);
