// Sharing: copy a link to the clipboard, and download text (CSV) as a file. Browser only.
import { toast } from "./toast.js";

/** Copy text to the clipboard (Clipboard API, else a hidden textarea). Resolves to true on success. */
export async function copyText(text) {
  try {
    if (navigator.clipboard?.writeText && window.isSecureContext !== false) { await navigator.clipboard.writeText(text); return true; }
  } catch { /* fall through to the textarea */ }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  Object.assign(ta.style, { position: "fixed", left: "-9999px", top: "0" });
  document.body.append(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { ok = false; }
  ta.remove();
  return ok;
}

/** Copy a link and say so; on failure show the link so it can be copied by hand. */
export async function copyLink(url, what = "Link") {
  if (await copyText(url)) toast(`${what} copied`);
  else toast(`Copy this ${what.toLowerCase()}: ${url}`, { kind: "warn", ms: 12000 });
}

/** Download text as a file (default CSV with a BOM so spreadsheet apps read UTF-8 names). */
export function download(filename, text, type = "text/csv;charset=utf-8") {
  const blob = new Blob([type.startsWith("text/csv") ? "\ufeff" : "", text], { type });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  document.body.append(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 0);
}
