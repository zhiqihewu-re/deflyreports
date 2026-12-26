import { ownerKey } from "./Delivery";

export const DRAFT_EVENT = "defly-drafts";
export type IntakeDraft = {
  id: string;
  savedAt: number;
  fileCount: number;
  generalOnly: boolean;
  autoSize: boolean;
  cost: number;
};
const prefix = (prefs) => ownerKey(prefs) + ":drafts:v2:";
const validId = (id: string) => /^[a-f0-9-]{36}$/.test(id);
export function listDrafts(prefs): IntakeDraft[] {
  const rows: IntakeDraft[] = [];
  if (!prefs?.tenant || prefs.id == null) return rows;
  const root = prefix(prefs);
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (!key?.startsWith(root)) continue;
      const id = key.slice(root.length);
      if (!validId(id)) continue;
      try {
        const { savedAt, fileCount, generalOnly, autoSize, cost } = JSON.parse(
          localStorage.getItem(key) || "null",
        );
        if (
          Number.isSafeInteger(savedAt) &&
          savedAt > 0 &&
          Number.isSafeInteger(fileCount) &&
          fileCount > 0 &&
          typeof generalOnly === "boolean" &&
          typeof autoSize === "boolean" &&
          Number.isFinite(cost) &&
          cost >= 0
        )
          rows.push({ id, savedAt, fileCount, generalOnly, autoSize, cost });
      } catch {
        continue;
      }
    }
  } catch {
    return [];
  }
  return rows.sort((a, b) => b.savedAt - a.savedAt);
}

// Explicit allowlist: no file metadata, inferred groups, credentials, or authorizations.
export function saveDraft(
  prefs,
  { id, savedAt, fileCount, generalOnly, autoSize, cost }: IntakeDraft,
) {
  if (!validId(id) || !prefs?.tenant || prefs.id == null) return false;
  try {
    localStorage.setItem(
      prefix(prefs) + id,
      JSON.stringify({ savedAt, fileCount, generalOnly, autoSize, cost }),
    );
    window.dispatchEvent(new Event(DRAFT_EVENT));
    return true;
  } catch {
    return false;
  }
}
export function deleteDraft(prefs, id: string) {
  if (!validId(id)) return false;
  try {
    localStorage.removeItem(prefix(prefs) + id);
    window.dispatchEvent(new Event(DRAFT_EVENT));
    return true;
  } catch {
    return false;
  }
}
