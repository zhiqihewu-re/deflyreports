import "./intake.css";
import { useState, useRef, useEffect } from "react";
import * as Modal from "@radix-ui/react-dialog";
import { CloudUpload, FolderOpen, X } from "lucide-react";
import { draftUUID } from "./browserSupport";
import { listDrafts, saveDraft, deleteDraft } from "./IntakeDraft";
import { ownerKey, pendingIntent, setIntent } from "./Delivery";
import { api, useApp, refresh } from "./api";
import { useConfig, temporaryPlan, planStorage } from "./Studio";
import { reserveSubmission, submissionGeneration } from "./reviewSubmission";

export function BatchUpload({ files, setFiles, prefs, close }) {
  const { data, error } = useConfig();
  const { go, notify } = useApp();
  const owner = ownerKey(prefs);
  const [general, choose] = useState<boolean>();
  const temporary = temporaryPlan(prefs);
  const only = general ?? !!(temporary?.generalOnly ?? data?.generalOnly);
  const [busy, wait] = useState(false),
    [message, fail] = useState("");
  const [draft, select] = useState(draftUUID);
  const [saved, list] = useState(() => listDrafts(prefs));
  const locked = useRef(false);
  const generation = useRef<Promise<{
    value: string | undefined;
  } | null> | null>(null);
  if (!generation.current)
    generation.current = submissionGeneration(owner).then(
      (value) => ({ value }),
      () => null,
    );
  useEffect(() => {
    if (files.length && !busy && data)
      saveDraft(prefs, {
        id: draft,
        savedAt: Date.now(),
        fileCount: files.length,
        generalOnly: only,
        autoSize: false,
        cost: 0,
      });
  }, [draft, files, only, data, busy]);
  const add = (incoming: FileList | null) => {
    if (!incoming || locked.current) return;
    fail("");
    const added = Array.from(incoming);
    if (added.some((f) => !/[.](pdf|png|jpe?g)$/i.test(f.name)))
      return fail("请选择 PDF、PNG 或 JPG。其他格式请先转为 PDF。");
    setFiles([...files, ...added]);
  };
  async function submit() {
    if (locked.current || !files.length || !data) return;
    locked.current = true;
    wait(true);
    fail("");
    const nonce = draftUUID();
    try {
      const version = await generation.current;
      if (!version) throw Error("无法读取提交记录，请检查浏览器存储设置");
      const body = new FormData();
      files.forEach((f) => body.append("files", f));
      body.set(
        "folders",
        JSON.stringify(
          files.map(
            (f) =>
              f.webkitRelativePath?.split("/").slice(0, -1).join("/") || "",
          ),
        ),
      );
      body.set(
        "options",
        JSON.stringify({
          generalOnly: only,
          preset: only ? "general" : "standard",
          temporary,
          limits: { ...(temporary?.limits ?? data.limits), cost: 1 },
        }),
      );
      body.set("protocol", "direct-v1");
      body.set("nonce", nonce);
      await reserveSubmission(owner, version.value, nonce, () => {
        if (pendingIntent(prefs))
          throw Error("有一笔提交待确认，请先查询原任务。");
        setIntent(prefs, { nonce });
      });
      generation.current = Promise.resolve({ value: nonce });
      const result = await api("jobs", body);
      if (pendingIntent(prefs)?.nonce === nonce) setIntent(prefs, null);
      deleteDraft(prefs, draft);
      if (temporary) sessionStorage.removeItem(planStorage(prefs));
      sessionStorage.setItem(owner + ":return", "list");
      sessionStorage.removeItem(owner + ":center");
      close();
      if (result.ids?.length > 1) {
        notify("已创建 " + result.ids.length + " 个审查任务");
        go("list");
      } else go("task/" + result.id);
      refresh();
    } catch (e: any) {
      if (
        [400, 401, 403, 409, 413, 415, 422].includes(e.status) &&
        pendingIntent(prefs)?.nonce === nonce
      )
        setIntent(prefs, null);
      fail(
        pendingIntent(prefs)
          ? "提交结果待确认，请关闭窗口并查询原任务。"
          : e.message,
      );
    } finally {
      locked.current = false;
      wait(false);
    }
  }
  return (
    <Modal.Root
      open
      onOpenChange={(open) => {
        if (!open && !locked.current) close();
      }}
    >
      <Modal.Portal>
        <Modal.Overlay className="overlay df-intake-overlay" />
        <Modal.Content
          className="dialog rv df-intake direct-upload"
          aria-describedby={undefined}
          onInteractOutside={(e) => e.preventDefault()}
        >
          <Modal.Title>新建审查</Modal.Title>
          <button
            aria-label="关闭"
            className="icon rv-close"
            disabled={busy}
            onClick={close}
          >
            <X />
          </button>
          <fieldset disabled={busy} className="direct-body">
            <div className="direct-files">
              {!files.length && !!saved.length && (
                <details>
                  <summary>已保存的审查设置 · 需重选文件</summary>
                  {saved.map((d) => (
                    <div key={d.id} className="row">
                      <span>
                        {d.generalOnly ? "仅通用审查" : "完整审查"} ·{" "}
                        {d.fileCount} 份材料
                      </span>
                      <button
                        onClick={() => {
                          select(d.id);
                          choose(d.generalOnly);
                        }}
                      >
                        {draft === d.id ? "已恢复" : "恢复"}
                      </button>
                      <button
                        onClick={() => {
                          deleteDraft(prefs, d.id);
                          list(listDrafts(prefs));
                          if (draft === d.id) select(draftUUID());
                        }}
                      >
                        删除
                      </button>
                    </div>
                  ))}
                </details>
              )}
              <div
                className="direct-drop"
                onDragOver={(e) => e.preventDefault()}
                onDrop={(e) => {
                  e.preventDefault();
                  add(e.dataTransfer.files);
                }}
              >
                <div className="wrap">
                  {[false, true].map((folder) => (
                    <label key={String(folder)}>
                      {folder ? (
                        <FolderOpen size={18} />
                      ) : (
                        <CloudUpload size={18} />
                      )}
                      {folder ? "选择文件夹" : "添加文件"}
                      <input
                        type="file"
                        multiple
                        accept=".pdf,.jpg,.jpeg,.png"
                        {...(folder ? { webkitdirectory: "" } : {})}
                        onChange={(e) => {
                          add(e.target.files);
                          e.target.value = "";
                        }}
                      />
                    </label>
                  ))}
                </div>
                <p>
                  可拖入 PDF、PNG、JPG，单卷不超过 250 MB。多份报告请将各自的附件放入对应文件夹。
                </p>
              </div>
              {files.map((f, i) => (
                <div className="direct-file" key={i}>
                  <span>{f.webkitRelativePath || f.name}</span>
                  <small>{Math.ceil(f.size / 1024)} KB</small>
                  <button
                    aria-label={"移除 " + f.name}
                    onClick={() => {
                      setFiles(files.filter((_, n) => n !== i));
                      if (files.length === 1) deleteDraft(prefs, draft);
                    }}
                  >
                    <X />
                  </button>
                </div>
              ))}
            </div>
            <footer>
              <div className="wrap">
                <strong>审查范围</strong>
                {[false, true].map((g) => (
                  <label key={String(g)}>
                    <input
                      type="radio"
                      name="scope"
                      checked={only === g}
                      onChange={() => choose(g)}
                    />{" "}
                    {g ? "仅通用审查" : "完整审查"}
                  </label>
                ))}
              </div>
              {temporary && <p>本次使用临时方案。</p>}
              {(message || error) && (
                <p role="alert">{message || error?.message}</p>
              )}
              <div className="row wrap">
                <small>{files.length} 份材料 · 开始后按实际用量计费</small>
                <button
                  className="primary"
                  disabled={!files.length || !data || busy}
                  onClick={submit}
                >
                  {busy ? "正在提交…" : "开始审查"}
                </button>
              </div>
            </footer>
          </fieldset>
        </Modal.Content>
      </Modal.Portal>
    </Modal.Root>
  );
}
