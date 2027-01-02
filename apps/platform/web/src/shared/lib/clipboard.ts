/** Where the text being copied is on screen: a field (anything with `select()`) or an element holding it. */
export type CopySource = Node | { select: () => void } | null | undefined;

/** Selects the text so the person can copy it by hand; `false` — there is nothing on screen to select. */
function selectSource(source: CopySource): boolean {
  if (!source) return false;
  if ("select" in source) {
    source.select();
    return true;
  }
  const selection = window.getSelection();
  if (!selection || !source.isConnected) return false;
  const range = document.createRange();
  range.selectNodeContents(source);
  selection.removeAllRanges();
  selection.addRange(range);
  return true;
}

/**
 * The only place that writes to the clipboard. Resolves `true` when the text is there. A refusal (http, browser
 * permission, no user gesture left after a request) resolves `false` with `source` selected: the caller says so.
 * A caller without its own refusal line uses `useCopyText`.
 */
export async function copyText(text: string, source?: CopySource): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    selectSource(source);
    return false;
  }
}
