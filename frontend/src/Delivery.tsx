import {useEffect,useRef,useState} from "react"
import {api,headers,useApp} from "./api"

export const ownerKey=p=>"defly:"+JSON.stringify([p.tenant,p.id])
export function pendingIntent(p){
  const s=localStorage.getItem(ownerKey(p)+":intent")
  return s?JSON.parse(s):null
}
export function setIntent(p,value){
  const key=ownerKey(p)+":intent"
  if(value)localStorage.setItem(key,JSON.stringify(value))
  else localStorage.removeItem(key)
  window.dispatchEvent(new Event("defly-intent"))
}

export function Recovery({prefs}){
 const {go}=useApp()
 const [item,set]=useState(()=>pendingIntent(prefs))
 const [busy,wait]=useState(false),[note,tell]=useState("")
 useEffect(()=>{
  function read(){set(pendingIntent(prefs));tell("")}
  window.addEventListener("storage",read);window.addEventListener("defly-intent",read)
  return ()=>{window.removeEventListener("storage",read);window.removeEventListener("defly-intent",read)}
 },[prefs.id,prefs.tenant])
 useEffect(()=>{
   if(!item || busy || note)return
   const timer=window.setTimeout(()=>{if(pendingIntent(prefs)?.nonce===item.nonce)void check()},5000)
   return ()=>window.clearTimeout(timer)
 },[item,busy,note,prefs.id,prefs.tenant])
 if(!item)return null
 async function check(){
   wait(true)
   try{
     const r=await api("review/recover",item)
     if(pendingIntent(prefs)?.nonce!==item.nonce)return
     if(r.found){setIntent(prefs,null);go(r.ids?.length>1?"list":"task/"+r.id)}
     else tell("尚未查到受理记录。请稍后再查，不会自动重发。")
   }catch{tell("暂时无法查询，请保留待确认记录。")}finally{wait(false)}
 }
 return <section className="df-bar" role="status">
   <b>提交结果待确认</b><button disabled={busy} onClick={check}>查询原任务</button>{note}
   {note.startsWith("尚未")&&<button onClick={()=>{
     if(confirm("清除记录后将无法按本次提交找回。请确认已核实未受理，以免重复计费。")&&pendingIntent(prefs)?.nonce===item.nonce)setIntent(prefs,null)
   }}>已核实未受理，清除记录</button>}
 </section>
}



async function versioned(path,version,rebuild=false,signal?:AbortSignal) {
  const r=await fetch("/api/"+path,{method:rebuild?"POST":"GET",headers:headers(),cache:"no-store",signal})
  if(!r.ok){
    const error=await r.json().catch(()=>null)
    throw Error(typeof error?.detail==="string" ? error.detail : "请求失败，请检查权限后重试。")
  }
  if(r.headers.get("X-Result-Version")!==version)throw Error("文件版本已变化，请重新核对。")
  return r
}

export async function checkedFile(path,version,rebuild,signal) {
  const r=await versioned(path,version,rebuild,signal)
  const expected=r.headers.get("X-Artifact-SHA256")
  if(!expected || !/^[a-f0-9]{64}$/.test(expected)) throw Error("缺少文件校验信息。")
  const blob=await r.blob()
  if(!blob.size)throw Error("未收到完整文件，请重试。")
  {
    const data=await blob.arrayBuffer()
    const bytes=window.crypto?.subtle ? await crypto.subtle.digest("SHA-256",data)
      : (await import("@noble/hashes/sha256")).sha256(new Uint8Array(data))
    const hash=Array.from(new Uint8Array(bytes),n=>n.toString(16).padStart(2,"0")).join("")
    if(hash!==expected) throw Error("文件校验失败，请重新下载。")
  }
  return blob
}

export function Publication({ job, prefs }) {
  return <Downloads key={JSON.stringify([ownerKey(prefs), job.id, job.publicationVersion])} job={job} />;
}

function Downloads({ job }) {
  const [busy, wait] = useState(false);
  const [message, tell] = useState("");
  const [error, fail] = useState("");
  const [repair, offerRepair] = useState(false);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  async function obtain(kind: "pdf" | "xlsx", rebuild = false) {
    if (controller.current || !job.publicationVersion) return;
    const abort = new AbortController();
    controller.current = abort;
    wait(true);
    fail("");
    offerRepair(false);
    tell("正在核验文件版本…");
    try {
      const path = "jobs/" + encodeURIComponent(job.id) + "/publication/" + job.publicationVersion + "/";
      const blob = await checkedFile(path + (rebuild ? "rebuild" : kind), job.publicationVersion, rebuild, abort.signal);
      if (abort.signal.aborted) return;
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.download = job.name + " 审查意见." + kind;
      a.href = url;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 60_000);
      tell("文件已通过校验。");
    } catch (e: any) {
      if (!abort.signal.aborted) {
        fail(e.message);
        offerRepair(kind === "pdf" && /校验失败|单独重建/.test(e.message));
        tell("");
      }
    } finally {
      controller.current = null;
      if (!abort.signal.aborted) wait(false);
    }
  }
  return <section className="df-delivery">
    <div className="df-bar">
      <button disabled={busy} onClick={() => void obtain("pdf")}>下载 PDF</button>
      <button disabled={busy} onClick={() => void obtain("xlsx")}>下载 Excel</button>
      {repair && <button disabled={busy} onClick={() => void obtain("pdf", true)}>重建 PDF</button>}
      <span role="status">{message}</span>
    </div>
    {error && <p role="alert">{error}</p>}
  </section>;
}
