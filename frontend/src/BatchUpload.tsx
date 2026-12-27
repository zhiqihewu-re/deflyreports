import {draftUUID} from "./browserSupport"
import {
  DRAFT_EVENT,
  listDrafts,
  saveDraft,
  deleteDraft,
  type IntakeDraft,
} from "./IntakeDraft";
import "./intake.css";
import { ownerKey, pendingIntent, setIntent } from "./Delivery";
import { CapacityNotice } from "./Capacity";
import { readable } from "./ReviewData";
import { useState, useRef, useEffect } from "react";
import * as Modal from "@radix-ui/react-dialog";
import { CloudUpload, FolderOpen, X } from "lucide-react";
import { api, useApp, refresh, money } from "./api";
import { useConfig, Fields, temporaryPlan, planStorage } from "./Studio";
import { previewScope } from "./reviewScope";
import { reserveSubmission, submissionGeneration } from "./reviewSubmission";

export function BatchUpload({ files, setFiles, prefs, close, professional }) {
  const { data, error } = useConfig();
  return (
    <Modal.Root
      open
      onOpenChange={(v) => {
        if (!v) close();
      }}
    >
      <Modal.Portal>
        <Modal.Overlay className="overlay df-intake-overlay" />
        <Modal.Content
          className="dialog rv df-intake"
          aria-describedby={undefined}
          onInteractOutside={(e) => e.preventDefault()}
          onEscapeKeyDown={(e) => e.preventDefault()}
        >
          <Modal.Title>新增审查</Modal.Title>
          {data ? (
            <Intake
              key={ownerKey(prefs)}
              professional={professional}
              prefs={prefs}
              files={files}
              setFiles={setFiles}
              c={data}
              close={close}
            />
          ) : (
            <>
              <p>{error?.message || "载入个人方案…"}</p>
              <button onClick={close}>关闭</button>
            </>
          )}
        </Modal.Content>
      </Modal.Portal>
    </Modal.Root>
  );
}
function suggest(file: File) {
  const folder = file.webkitRelativePath?.split("/").slice(0, -1).join("/");
  const id = file.name.match(
    /^(?:\d{2}-)?\d{7,}(?=\D|$)|[A-Z]{1,5}\d{4}-[A-Z]{2,8}-\d{3,}/i,
  );
  return folder || id?.[0] || "未分组";
}
function Intake({ files, setFiles, c, close, prefs, professional }) {
  const temporary = temporaryPlan(prefs);
  const [usedTemporary, markUsed] = useState(false);
  const defaults = () => {
    const temp = temporaryPlan(prefs);
    const generalOnly = !!(temp?.generalOnly ?? c.generalOnly);
    return {
      generalOnly,
      autoSize: true,
      preset: generalOnly ? "general" : "standard",
      limits: {
        ...(temp?.limits ?? c.limits),
        cost: temp?.limits?.cost ?? c.limits?.cost ?? 1,
      },
    };
  };
  const [detected, recognize] = useState(new Map<File, any>()),
    [reading, read] = useState(false);
  useEffect(() => {
    if (!files.length || files.every((f) => detected.has(f))) {
      read(false);
      return;
    }
    let alive = true;
    const f = new FormData();
    files.forEach((file) => f.append("files", file));
    f.set(
      "folders",
      JSON.stringify(
        files.map(
          (file) =>
            file.webkitRelativePath?.split("/").slice(0, -1).join("/") || "",
        ),
      ),
    );
    read(true);
    groupError(false);
    api("grouping", f)
      .then((rows) => {
        if (!alive) return;
        const result = new Map<File, any>();
        const heads = rows.filter((r) => r.role === "报告");
        for (const x of rows) {
          const head = rows.find(
            (y) => y.index === x.group && y.role === "报告",
          );
          const id = head
            ? "报告 " + (head.index + 1) + " · " + head.suggested
            : heads.length === 1 &&
                suggest(files[x.index]) === suggest(files[heads[0].index])
              ? "报告 " + (heads[0].index + 1) + " · " + heads[0].suggested
              : suggest(files[x.index]);
          result.set(files[x.index], { ...x, id });
        }
        if (
          result.size !== files.length ||
          files.some(
            (file, i) =>
              !result.has(file) ||
              rows.find((x) => x.index === i)?.file !== file.name,
          )
        )
          throw Error("文件识别不完整");
        revision.current++;
        clearEstimate();
        set((o) => ({ ...o, scope: undefined }));
        recognize(result);
      })
      .catch(() => {
        if (alive) {
          groupError(true);
          fail("自动识别失败，请核对材料用途。");
        }
      })
      .finally(() => {
        if (alive) read(false);
      });
    return () => {
      alive = false;
    };
  }, [files]);

  const [manual, assign] = useState(new Map<File, string>()),
    [chosen, choose] = useState(""),
    [submitted, record] = useState<string[]>([]);
  const [split, setSplit] = useState(false);
  const key = (f: File) => !split ? "本卷" : manual.get(f) || detected.get(f)?.id || suggest(f);
  const dossiers = [...new Set<string>(files.map(key))];
  const current = dossiers.includes(chosen) ? chosen : dossiers[0];
  function select(id, patch = {}) {
    choose(id);
    remember([]);
    change({
      scope: undefined,
      ...defaults(),
      ...patch,
    });
  }

  const [options, set] = useState<any>({
    ...defaults(),
    documentRoles: files.map(() => ""),
  });
  const currentFiles = files.flatMap((file, i) =>
    key(file) === current
      ? [
          {
            declared: options.documentRoles[i],
            spans: detected.get(file)?.pageRoleSpans,
          },
        ]
      : [],
  );
  const [plan, show] = useState<any>(),
    [groups, remember] = useState<string[]>([]),
    [busy, wait] = useState(false),
    [error, fail] = useState("");
  const nonce = useRef(""),
    locked = useRef(false);
  const { go } = useApp();
  const snapshot = useRef<{
    all: File[];
    ids: string[];
    volume: string;
    selected: File[];
    options: string;
    estimateId: string;
    version: number;
    generation: string | undefined;
  } | null>(null);
  const excluded = files.filter((file) => key(file) !== current);
  const singleFile = plan?.submissionFiles?.length === 1;
  const [groupFailed, groupError] = useState(false);
  function clearEstimate() {
    window.clearTimeout(previewTimer.current);
    snapshot.current = null;
    show(null);
  }
  function change(patch) {
    revision.current++;
    clearEstimate();
    set({ ...options, ...patch });
    fail("");
  }
  function update(list, roles, nextVolume = false) {
    setFiles(list);
    remember([]);
    select(current, {
      ...(!nextVolume
        ? {
            generalOnly: options.generalOnly,
            autoSize: options.autoSize,
            preset: options.preset,
            limits: options.limits,
          }
        : {}),
      documentRoles: roles,
    });
  }
  function add(list) {
    if (!list?.length) return;
    const items = Array.from(list as FileList).filter(
      (f) =>
        !f.name.startsWith("~$") &&
        /\.(pdf|xlsx|docx|png|jpg|jpeg)$/i.test(f.name),
    );
    update(
      [...files, ...items],
      [...options.documentRoles, ...items.map(() => "")],
    );
    if (items.length < list.length)
      fail(
        "已忽略 " + (list.length - items.length) + " 个临时文件或不支持的格式",
      );
  }

  const [draftId, newDraft] = useState<string>(() => draftUUID());

  const [drafts, displayDrafts] = useState(() => listDrafts(prefs));
  const [saved, saveStatus] = useState(true);
  const [sending, sendStatus] = useState(false);
  const owner = ownerKey(prefs);
  const revision = useRef(0);
  const previewTimer = useRef<number | undefined>(undefined);
  function restored(d: IntakeDraft) {
    return {
      generalOnly: d.generalOnly,
      autoSize: d.autoSize,
      preset: d.generalOnly ? "general" : "standard",
      limits: { ...defaults().limits, cost: d.cost },
    };
  }
  const cost = options.limits.cost;
  const invalidCost = !Number.isFinite(cost) || cost < 0;
  useEffect(() => {
    function reload() {
      displayDrafts(listDrafts(prefs));
    }
    function sync(e: StorageEvent) {
      if (!e.key?.startsWith(owner + ":")) return;
      if (e.key.startsWith(owner + ":drafts:v2:")) {
        reload();
        if (e.key !== owner + ":drafts:v2:" + draftId) return;
        newDraft(draftUUID());
      } else if (e.key !== owner + ":intent") return;
      if (locked.current && sending) return;
      revision.current++;
      clearEstimate();
      fail("其他窗口已更改草稿或提交任务。请先核对任务列表，再重新预估。");
    }
    window.addEventListener(DRAFT_EVENT, reload);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(DRAFT_EVENT, reload);
      window.removeEventListener("storage", sync);
    };
  }, [draftId, owner, sending]);
  useEffect(() => {
    if (!files.length || invalidCost) return;
    saveStatus(
      saveDraft(prefs, {
        id: draftId,
        savedAt: Date.now(),
        fileCount: files.length,
        generalOnly: options.generalOnly,
        autoSize: options.autoSize,
        cost,
      }),
    );
  }, [
    files.length,
    draftId,
    owner,
    cost,
    options.generalOnly,
    options.autoSize,
  ]);
  const lastConfig = useRef(c);
  useEffect(() => {
    if (lastConfig.current === c) return;
    lastConfig.current = c;
    if (sending) return;
    revision.current++;
    change({});
    fail("个人方案已更新。请重新审查范围。");
  }, [c]);
  const canEstimate =
    !!files.length &&
    !reading &&
    (groupFailed || files.every((f) => detected.has(f))) &&
    options.scope?.length !== 0 &&
    !invalidCost;
  useEffect(() => {
    if (!canEstimate) return;
    previewTimer.current = window.setTimeout(() => run(false), 400);
    return () => window.clearTimeout(previewTimer.current);
  }, [current, files, reading, detected, options, c, canEstimate]);
  const blocked =
    !plan?.url ||
    !plan.estimateId ||
    !!plan.exceeds.length;
  async function run(send) {
    if (locked.current || !canEstimate || (send && blocked)) return;
    window.clearTimeout(previewTimer.current);
    locked.current = true;
    wait(true);
    sendStatus(send);
    fail("");
    const version = revision.current;
    try {
      await submit(send, version);
    } catch (e: any) {
      if (send) {
        show(null);
        if (
          [400, 401, 403, 409, 422].includes(e.status) &&
          pendingIntent(prefs)?.nonce === nonce.current
        )
          setIntent(prefs, null);
      }
      fail(e.message + (send ? " 请先核对任务列表，避免重复提交。" : ""));
    } finally {
      wait(false);
      sendStatus(false);
      locked.current = false;
    }
  }
  async function submit(send: boolean, version: number) {
    const ids = files.map(key);
    const encoded = JSON.stringify({
      ...options,
      temporary,
      documentRoles: options.documentRoles.filter((_, i) => ids[i] === current),
    });
    const bundle = send
      ? snapshot.current
      : {
          all: [...files],
          ids,
          volume: current,
          selected: files.filter((_, i) => ids[i] === current),
          options: encoded,
          estimateId: "",
          version,
          generation: await submissionGeneration(owner),
        };
    if (
      !bundle ||
      !bundle.selected.length ||
      bundle.version !== revision.current ||
      bundle.volume !== current ||
      bundle.all.length !== files.length ||
      files.some(
        (file, i) => bundle.all[i] !== file || bundle.ids[i] !== ids[i],
      ) ||
      bundle.options !== encoded ||
      (send && bundle.estimateId !== plan.estimateId)
    ) {
      clearEstimate();
      throw Error("材料或审查范围已变化，请重新预估。");
    }
    const f = new FormData();
    bundle.selected.forEach((file) => f.append("files", file));
    f.set("options", bundle.options);
    if (send) {
      f.set("nonce", nonce.current);
      f.set("budgetPolicy", plan.budgetPolicy);
      f.set("estimateId", bundle.estimateId);
      let intentSaved = false;
      try {
        await reserveSubmission(owner, bundle.generation, nonce.current, () => {
          if (pendingIntent(prefs) || version !== revision.current) {
            throw new Error("已有提交待确认或材料已变化，请查询原任务或重新预估。");
          }
          setIntent(prefs, { nonce: nonce.current, estimateId: bundle.estimateId });
          intentSaved = true;
        });
      } catch (error) {
        if (intentSaved && pendingIntent(prefs)?.nonce === nonce.current) setIntent(prefs, null);
        throw error;
      }
      const j = await api("jobs", f);
      if (pendingIntent(prefs)?.nonce === nonce.current) setIntent(prefs, null);
      deleteDraft(prefs, draftId);
      newDraft(draftUUID());

      if (temporary) markUsed(true);
      sessionStorage.removeItem(planStorage(prefs));
      refresh();
      if (dossiers.length > 1) {
        record([...submitted, j.id]);
        update(
          bundle.all.filter((_, i) => bundle.ids[i] !== bundle.volume),
          options.documentRoles.filter(
            (_, i) => bundle.ids[i] !== bundle.volume,
          ),
          true,
        );
      } else {
        close();
        go(submitted.length ? "list" : "task/" + j.id);
      }
    } else {
      clearEstimate();
      const p = await api("review/estimate?fileList=true", f);
      if (revision.current !== version) return;
      if (
        !p.estimateId ||
        p.submissionFiles?.length !== bundle.selected.length ||
        p.submissionFiles.some(
          (row, i) =>
            row.name !== bundle.selected[i].name ||
            row.selected !==
              p.pages.filter((k) => k.startsWith(i + 1 + ".")).length,
        ) ||
        p.submissionFiles.reduce((n, row) => n + row.selected, 0) !==
          p.pages.length
      )
        throw Error(
          "预估回执与本卷文件不一致，已停止提交。请核对文件后重新预估。",
        );
      snapshot.current = { ...bundle, estimateId: p.estimateId };
      nonce.current = draftUUID().replaceAll("-", "");
      show(p);
      if (!options.scope) remember(p.groups ?? []);
    }
  }
  const priced =
    plan?.costRange?.length === 2 &&
    plan.costRange.every((x) => Number.isFinite(x) && x >= 0) &&
    plan.costRange[1] > 0;
  // The server alone decides which settled reviews are comparable. Never
  // derive a spending recommendation from timing history or apply it to limits.
  const prior = plan?.budgetSuggestion;
  const showPrior =
    !plan?.measurementOnly &&
    Number.isSafeInteger(prior?.samples) && prior.samples > 0 &&
    Number.isSafeInteger(prior.pages) && prior.pages > 0 &&
    Number.isFinite(prior.amount) && prior.amount > 0;
  const empty = !professional && files.length === 0;
  const viewport = useRef<HTMLDivElement>(null);
  const submitButton = useRef<HTMLButtonElement>(null);
  function jump() {
    const target = submitButton.current;
    if (!target || !viewport.current) return;
    const region = viewport.current;
    region.scrollTop +=
      target.getBoundingClientRect().top -
      region.getBoundingClientRect().top -
      12;
    if (target.disabled) region.focus({ preventScroll: true });
    else target.focus({ preventScroll: true });
  }
  const displayCost = (v) =>
    priced && Number.isFinite(v) ? money(v) : "价格待确认";
  return (
    <>
      <button
        className="icon rv-close"
        aria-label="关闭"
        disabled={busy}
        onClick={close}
      >
        <X />
      </button>
      {plan && (
        <button
          className="df-jump"
          type="button"
          disabled={busy || reading}
          onClick={jump}
        >
          前往提交
        </button>
      )}
      <div
        className="df-intake-scroll"
        ref={viewport}
        tabIndex={0}
        role="region"
        aria-label="材料、预估与提交"
      >
        <fieldset disabled={busy || reading} className="df-intake-grid"
          data-mode={professional ? "professional" : "ordinary"}
          data-empty={empty}>
          <div className="df-prep">
            <h3>
              <span>1</span> {professional ? "材料与分卷" : "上传材料"}
            </h3>
            {!files.length && drafts.length > 0 && (
              <details open={professional || undefined} className="df-drafts">
                <summary>恢复草稿 · {drafts.length} 份，需重选文件</summary>
                <p>
                  刷新后请重新选择文件。仅保留审查模式和提醒设置，分卷、选页与授权需重新核对。
                </p>
                {drafts.map((d) => (
                  <div className="df-draft-row" key={d.id}>
                    <span>
                      {new Date(d.savedAt).toLocaleString()} · {d.fileCount} 份
                      <small>
                        {d.generalOnly ? "仅通用" : "五板块"} · 提醒{" "}
                        {money(d.cost)}
                      </small>
                    </span>
                    <button
                      aria-pressed={draftId === d.id}
                      onClick={() => {
                        newDraft(d.id);

                        change(restored(d));
                      }}
                    >
                      {draftId === d.id ? "已恢复" : "恢复"}
                    </button>
                    <button
                      onClick={() => {
                        if (deleteDraft(prefs, d.id)) {
                          if (draftId === d.id) {
                            newDraft(draftUUID());

                            change(defaults());
                          }
                        } else fail("草稿删除失败，请检查浏览器存储。");
                      }}
                    >
                      删除
                    </button>
                  </div>
                ))}
              </details>
            )}
            {files.length > 0 && (
              <small role="status">
                {saved && !invalidCost
                  ? "设置已保存，关闭后需重选文件。"
                  : "设置未保存，请检查费用提醒值或本机存储。"}
              </small>
            )}
            <div
              className="drop"
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                if (!busy && !reading) add(e.dataTransfer.files);
              }}
            >
              <div className="wrap">
                {[false, true].map((folder) => (
                  <label key={String(folder)}>
                    {folder ? <FolderOpen /> : <CloudUpload />}
                    {folder ? "选择文件夹" : "添加文件"}
                    <input
                      type="file"
                      className="df-picker"
                      multiple
                      {...(folder ? { webkitdirectory: "" } : {})}
                      onChange={(e) => {
                        add(e.target.files);
                        e.target.value = "";
                      }}
                    />
                  </label>
                ))}
              </div>
              <small>
                拖入 PDF、PNG 或 JPG。Word 和 Excel 仅供本地识别，审查前请转成
                PDF。
              </small>
            </div>
            {usedTemporary && !temporary && (
              <blockquote>
                一次性方案已用于上一卷。下一卷使用个人配置。
              </blockquote>
            )}
            {temporary && (
              <blockquote>
                已启用 一次性审查方案，仅用于下一次成功提交。
              </blockquote>
            )}
            {reading && <p role="status">正在本机识别文书与编号…</p>}
            {files.length > 0 && !reading && (
              <div role="status" className="df-selection">
                已选 {files.length} 份 · 共 {dossiers.length} 卷 · 本次提交{" "}
                {currentFiles.length} 份
                {excluded.length > 0 && (
                  <blockquote>
                    将分次提交。若材料属于同一卷，请将各文件的所属卷调为相同。
                  </blockquote>
                )}
              </div>
            )}
            {empty && (
              <p className="df-empty-info">上传后自动预检。</p>
            )}
            {files.length > 1 && (
              <label>
                <input type="checkbox" checked={split} onChange={e => {
                  setSplit(e.target.checked);
                  remember([]);
                  choose("");
                  change({ scope: undefined });
                }} /> 批量分卷（每卷分别确认）
                {!split && <small>　全部 {files.length} 份材料将作为一卷提交。归属提示仅供核对。</small>}
              </label>
            )}
            {files.map((file, i) => (
              <div className={split ? "rv-file" : "rv-file df-single-volume"} key={i}>
                <span>
                  {file.webkitRelativePath || file.name}
                  {excluded.length > 0 && (
                    <strong>
                      {key(file) === current ? " · 本次提交" : " · 本次不提交"}
                    </strong>
                  )}
                  <small style={{ display: "block" }}>
                    {detected.get(file)?.roles?.join("、")}　
                    {detected.get(file)?.reason}
                  </small>
                </span>
                {split && <select
                  aria-label={file.name + " 所属卷"}
                  value={key(file)}
                  onChange={(e) => {
                    const to =
                      e.target.value ||
                      "手动分卷 " + draftUUID().slice(0, 6);
                    assign(new Map(manual).set(file, to));
                    select(current);
                  }}
                >
                  {dossiers.map((id, n) => (
                    <option key={id} value={id}>
                      第 {n + 1} 卷
                    </option>
                  ))}
                  <option value="">新建一卷</option>
                </select>}
                <select
                  aria-label={file.name + " 文书类型"}
                  value={options.documentRoles[i]}
                  onChange={(e) => {
                    remember([]);
                    change({
                      scope: undefined,
                      documentRoles: options.documentRoles.map((v, j) =>
                        i === j ? e.target.value : v,
                      ),
                    });
                  }}
                >
                  {["", "报告", "记录", "委托", "任务", "附件", "规范"].map(
                    (x) => (
                      <option key={x} value={x}>
                        {x || "自动识别"}
                      </option>
                    ),
                  )}
                </select>
                <button
                  aria-label={"移除" + file.name}
                  onClick={() =>
                    update(
                      files.filter((_, j) => i !== j),
                      options.documentRoles.filter((_, j) => i !== j),
                    )
                  }
                >
                  <X size={14} />
                </button>
              </div>
            ))}
            {submitted.length > 0 && (
              <p role="status">
                已提交 {submitted.length}{" "}
                卷，请继续处理下一卷，或关闭后查看任务列表。
              </p>
            )}
            {(split && dossiers.length > 0) && (
              <label>
                当前处理卷（共 {dossiers.length} 卷）
                <select
                  value={current}
                  onChange={(e) => select(e.target.value)}
                >
                  {dossiers.map((id, n) => (
                    <option key={id} value={id}>
                      第 {n + 1} 卷 · {id} ·{" "}
                      {files.filter((x) => key(x) === id).length} 份文件
                    </option>
                  ))}
                </select>
              </label>
            )}
            {empty && error && <blockquote role="alert">{error}</blockquote>}
            <div className="df-check-options" hidden={empty}>
              <h3>
                <span>2</span> {professional ? "范围与预算" : "审查范围"}
              </h3>
              <div className="seg">
                {Object.entries({
                  standard: "五板块审查",
                  general: "仅通用审查",
                }).map(([k, v]) => (
                  <button
                    key={k}
                    aria-pressed={options.preset === k}
                    className={options.preset === k ? "active" : ""}
                    onClick={() => {
                      remember([]);
                      change({
                        generalOnly: k === "general",
                        preset: k,
                        scope: undefined,
                      });
                    }}
                  >
                    {v}
                  </button>
                ))}
              </div>
              {(professional || options.generalOnly) && <small>
                {options.generalOnly
                  ? "核对卷内文书、时间、空栏、标准引用、温湿度、显见错误及表列限值与结论矛盾等。仅执行①，不含专业复算，不能视作整卷审查。"
                  : "核对卷内文书、规范版本、试验条件与方法，由模型核算记录数据并审查报告结论。"}
              </small>}
              {professional ? (
                <details>
                  <summary>
                    本卷预算参考值 · {options.limits.requests} 次 ·{" "}
                    {options.limits.tokens} Token · {options.limits.seconds} 秒 ·{" "}
                    {money(options.limits.cost)}
                  </summary>
                  <label>
                    <input
                      type="checkbox"
                      checked={options.autoSize}
                      onChange={(e) => change({ autoSize: e.target.checked })}
                    />
                    显示机构容量建议，仅作提醒
                  </label>
                  <Fields
                    value={options.limits}
                    change={(limits) => change({ limits })}
                  />
                </details>
              ) : (
                <details open={invalidCost || undefined}>
                  <summary>高级设置 · 费用提醒 {invalidCost ? "请修正" : money(options.limits.cost)}</summary>
                <label className="df-fee-alert">
                  本卷费用提醒值（元，不封顶）
                  <input
                    type="number"
                    step="any"
                    min={0}
                    value={options.limits.cost}
                    onChange={(e) =>
                      change({
                        limits: {
                          ...options.limits,
                          cost:
                            e.target.value === "" ? "" : Number(e.target.value),
                        },
                      })
                    }
                  />
                </label>
                </details>
              )}
              {invalidCost && (
                <blockquote role="alert">
                  请填写不小于 0 元的费用提醒值。
                </blockquote>
              )}
              {groups.length > 0 && (
                <details>
                  <summary>
                    选择记录页（文件.页） · 已选{" "}
                    {options.scope?.length ?? groups.length} / {groups.length}
                  </summary>
                  <p>
                    选择范围适用于已声明为记录的文件。其他文件（包括用途待确认的文件）按整件发送。
                  </p>
                  <div className="df-page-choices">
                    <button onClick={() => change({ scope: undefined })}>
                      恢复整卷范围
                    </button>
                    <button onClick={() => change({ scope: [] })}>
                      清空选页
                    </button>
                  </div>
                  <div className="df-pages">
                    {" "}
                    {groups.map((g) => (
                      <label key={g}>
                        <input
                          type="checkbox"
                          checked={(options.scope ?? groups).includes(g)}
                          onChange={(e) =>
                            change({
                              scope: e.target.checked
                                ? [...(options.scope ?? groups), g]
                                : (options.scope ?? groups).filter(
                                    (x) => x !== g,
                                  ),
                            })
                          }
                        />{" "}
                        {g}
                      </label>
                    ))}
                  </div>
                </details>
              )}
            </div>
          </div>
          <div className="df-confirm" hidden={empty}>
            <h3>
              <span>3</span> {professional ? "预检与确认" : "开始审查"}
            </h3>{" "}
            {!files.length && <p>添加文件后显示本卷范围、预计费用和耗时。</p>}
            {options.scope?.length === 0 && (
              <blockquote role="alert">
                请至少选择一页记录，或恢复整卷范围。
              </blockquote>
            )}
            {busy && (
              <p role="status">
                {sending ? "提交中，请勿关闭窗口…" : "正在本机预检…"}
              </p>
            )}
            {(professional || error) && <button
              disabled={!canEstimate}
              className="soft df-reestimate"
              onClick={() => run(false)}
            >
              {busy ? "处理中…" : plan ? "重新预估" : "本机预估"}
            </button>}
            {plan && (
              <>
                <div className="stack rv-estimate">
                  {showPrior && (
                    <p className="df-budget-history">
                      本卷 {prior.pages} 页。同规模、同方案已结算 {prior.samples} 卷，
                      按历史用量估算约需 {money(prior.amount)}。
                      费用不封顶，以服务商账单为准。提醒值保持不变。
                    </p>
                  )}
                  {priced && plan.costRange?.[1] > options.limits.cost && (
                    <blockquote>
                      预计最高费用超过 {money(options.limits.cost)}{" "}
                      的提醒值。提醒不会限制实际费用。
                    </blockquote>
                  )}
                  {professional && <h3>
                    本次审查 · {plan.submissionFiles.length} 份文件 ·{" "}
                    {plan.pages.length} 页
                  </h3>}
                  {professional && <small>
                    {plan.profileName || "个人方案"} ·{" "}
                    {options.preset === "general" ? "仅通用" : "五板块审查"}
                  </small>}
                  {professional && <p role="status">
                    {options.scope?.length ? "所选范围内，" : ""}
                    {previewScope(plan, currentFiles, options.generalOnly)}
                  </p>}
                  {!professional && priced && (
                    <p>预计费用 <strong>{plan.costRange.map(money).join(" – ")}</strong> · 提醒值 {money(options.limits.cost)}</p>
                  )}
                  {!priced && (
                    <blockquote>
                      请向服务商核实单价。费用待确认不代表免费。
                    </blockquote>
                  )}
                  {professional && <div className="df-figures">
                    <div className="judgment">
                      <small>预计费用</small>
                      <h2>
                        {priced
                          ? plan.costRange.map(money).join(" – ")
                          : "价格待确认"}
                      </h2>
                    </div>
                    <div className="judgment">
                      <small>预计时间</small>
                      <h2>{plan.timeRange.join(" – ")} 秒</h2>
                    </div>
                    <div className="judgment">
                      <small>已选记录页</small>
                      <h2>
                        {plan.groups.length
                          ? plan.groups.length + " 页"
                          : currentFiles.some((file) => !file.declared)
                            ? "开审后识别"
                            : "未声明记录文件"}
                      </h2>
                    </div>
                  </div>}

                  {professional && <CapacityNotice plan={plan} />}
                  {options.scope?.length > 0 && (
                    <blockquote>
                      已限定记录页范围，仅对所选范围出具意见。
                    </blockquote>
                  )}
                  {plan.warnings?.map((w, i) => (
                    <p key={i}>{w}</p>
                  ))}
                  <details className="df-estimate-details">
                    <summary>{professional ? "预估依据与技术详情" : "高级详情"}</summary>
                    {!professional && (
                      <>
                        <p>{previewScope(plan, currentFiles, options.generalOnly)}</p>
                        <p>预计耗时 {plan.timeRange.join(" – ")} 秒</p>
                        <p>预计用量 {plan.tokens} Token</p>
                        <CapacityNotice plan={plan} />
                      </>
                    )}
                    <p>
                      并发上限 {plan.concurrency} · 累计模型耗时{" "}
                      {plan.cumulativeSeconds} 秒 ·{" "}
                      {Object.keys(plan.durations || {}).length
                        ? "采用同模型历史阶段耗时，不足部分按容量估计"
                        : "暂无同模型历史，按容量估计"}
                    </p>
                    <p>
                      {plan.measurementOnly
                        ? "隔离模拟参考值"
                        : "整卷参考值（仅提醒）"}
                      　{options.limits.requests} 次 · {options.limits.tokens}{" "}
                      Token · {options.limits.seconds} 秒 ·{" "}
                      {money(options.limits.cost)}
                    </p>
                    {plan.stages?.some(
                      (s) => s.parameters || s.capabilitySource,
                    ) && (
                      <details>
                        <summary>生效参数与能力来源（未经在线验证）</summary>
                        {plan.stages.map((s, i) => (
                          <p key={i}>
                            <b>
                              {s.role} · {s.model}
                            </b>
                            　{s.capabilitySource}　{readable(s.parameters)}
                          </p>
                        ))}
                      </details>
                    )}

                    <p>
                      预计
                      {!options.generalOnly &&
                        plan.groupRange &&
                        "技术组 " +
                          plan.groupRange.join("–") +
                          " 组 · 报告 " +
                          plan.reportRange.join("–") +
                          " 份 · "}
                      请求 {plan.requestRange?.join("–") ?? plan.requests} 次
                    </p>
                    <small>
                      {options.generalOnly
                        ? "仅通用审查。"
                        : "同一试验的多份记录可合并审查，参考资料可供多组使用。"}
                      {plan.assumptions ||
                        "有正式问题时另行分级一次，已计入预估。预算仅作提醒。"}
                    </small>
                    {professional && (
                      <>
                        <b>
                          {plan.requests} 次请求　{plan.tokens} Token　
                          {plan.seconds} 秒　
                          {displayCost(plan.cost)}
                        </b>
                        <div className="rv-scroll">
                          <table>
                            <thead>
                              <tr>
                                {[
                                  "阶段",
                                  "模型",
                                  "本地上下文上限",
                                  "本地输出上限",
                                  "API max_tokens",
                                  "思考额度",
                                  "单次输出预留（含思考）",
                                  "次数",
                                  "Token",
                                  "秒",
                                  "费用",
                                ].map((t) => (
                                  <th key={t}>{t}</th>
                                ))}
                              </tr>
                            </thead>
                            <tbody>
                              {plan.stages.map((s, i) => (
                                <tr key={i}>
                                  <td>{s.role}</td>
                                  <td>{s.model}</td>
                                  <td>{s.capacityAdvisory?.includes("contextWindow") ? "百炼校验" : s.contextWindow ?? "—"}</td>
                                  <td>{s.capacityAdvisory?.includes("maxCompletion") ? "百炼校验" : s.maxCompletion ?? "—"}</td>
                                  <td>{s.parameters?.max_tokens ?? "未发送"}</td>
                                  <td>
                                    {s.reasoning ||
                                      s.parameters?.thinking_budget ||
                                      "关闭"}
                                  </td>
                                  <td>{s.output ?? "—"}</td>
                                  <td>{s.requests}</td>
                                  <td>{s.tokens}</td>
                                  <td>{s.seconds}</td>
                                  <td>{displayCost(s.cost)}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                        {plan.stages.map(
                          (t) =>
                            t.batches?.length > 0 && (
                              <details key={t.role}>
                                <summary>{t.role} · 批次明细</summary>
                                {t.batches.map((x, i) => (
                                  <p key={i}>
                                    第 {x.batch} 批 ·{" "}
                                    {(x.pages || []).join("、")} · 输入{" "}
                                    {x.input} · 输出预留 {x.output} · {x.seconds} 秒
                                    · {displayCost(x.cost)}
                                  </p>
                                ))}
                              </details>
                            ),
                        )}
                      </>
                    )}
                    <details>
                      <summary>可提供的原图 · {plan.pages.length} 页</summary>
                      <p>以下为授权上限。技术和核心按框架实际分组取页，声明用途不限制分组。</p>
                      {plan.imageScopes &&
                        Object.entries(plan.imageScopes).map(([k, v]: any) => (
                          <p key={k}>
                            {k}最多可读取　{v.join("、") || "无"}
                          </p>
                        ))}
                      {plan.pages.map((x, i) => (
                        <p key={i}>{x}</p>
                      ))}
                    </details>
                  </details>
                  {plan.unreadable?.length > 0 && (
                    <blockquote>
                      缺少可用原图的页面　{plan.unreadable.join("、")}
                      。其余可用原图仍可审查。
                    </blockquote>
                  )}
                  {!plan.url && (
                    <blockquote>请先在个人设置填写模型服务地址。</blockquote>
                  )}
                  {plan.exceeds.length > 0 && (
                    <>
                      {" "}
                      <blockquote role="alert">
                        {plan.exceeds
                          .map((x) =>
                            x
                              .replace(/tokens?/gi, "用量")
                              .replace(/requests/g, "请求次数")
                              .replace(/seconds/g, "时间")
                              .replace(/cost/g, "费用"),
                          )
                          .join("；")}
                        。请核对审查范围及模型能力后重新预估。
                      </blockquote>
                    </>
                  )}
                </div>
                <section className="df-sending-list" aria-label="本次发送清单">
                  <h3>
                    {split ? "本次只提交第 " + (dossiers.indexOf(current) + 1) + " 卷" : "本次提交 1 卷"} ·{" "}
                    {plan.submissionFiles.length} 份文件 · 可用原图{" "}
                    {plan.pages.length} 页
                  </h3>
                  <ol>
                    {plan.submissionFiles.map((row, i) => (
                      <li key={i}>
                        <b>
                          {i + 1}. {row.name}
                        </b>
                        <span>
                          {row.roles.join("、") || "无可用原图"} ·{" "}
                          {row.selected}/{row.pages} 页
                        </span>
                      </li>
                    ))}
                  </ol>
                  {excluded.length > 0 && (
                    <small>另有 {excluded.length} 份材料需分卷提交。</small>
                  )}
                  {singleFile && (
                    <small>本次提交一份文件。若还有同卷材料，请先添加。</small>
                  )}
                </section>
                <small>
                  {plan.measurementOnly
                    ? "模拟预估，仅供隔离验证。"
                    : "提交后向审查模型发送所选原图，按实际用量计费。"}
                </small>
                <button
                  className="primary"
                  ref={submitButton}
                  disabled={blocked}
                  onClick={() => run(true)}
                >
                  {sending ? "提交中…" : professional ? "确认提交" : "开始审查"}
                </button>
              </>
            )}
            {!empty && error && <blockquote role="alert">{error}</blockquote>}
          </div>
        </fieldset>
      </div>
    </>
  );
}

