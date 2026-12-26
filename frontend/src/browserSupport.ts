// HTTP LAN origins lack secure-context UUID, clipboard and digest APIs.
export function draftUUID(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID()
  const b = crypto.getRandomValues(new Uint8Array(16))
  b[6] = (b[6] & 15) | 64
  b[8] = (b[8] & 63) | 128
  const hex = Array.from(b, n => n.toString(16).padStart(2, "0")).join("")
  return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join("-")
}

export async function copyText(value: string) {
  if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(value)
  const field = document.createElement("textarea")
  const previous = document.activeElement
  field.value = value
  field.style.cssText = "position:fixed;top:0;left:0;opacity:0"
  ;(previous?.closest('[role="dialog"]') || document.body).append(field)
  try {
    field.select()
    if (!document.execCommand("copy")) throw Error("请手动复制")
  } finally {
    field.remove()
    if (previous instanceof HTMLElement) previous.focus({preventScroll:true})
  }
}
