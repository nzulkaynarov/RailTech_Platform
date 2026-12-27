import { useEffect, useRef } from "react";
import { useSearchParams } from "react-router";

/** «Открыть» из уведомления «ссылка отозвана» (`?focus=client-link&doc=вид:номер`): виден блок именно этого документа. */
export const CLIENT_LINK_FOCUS = "client-link";

/** Сколько держать блок на месте, пока грузится то, что выше него */
const SETTLE_MS = 2000;

/** The ancestor that scrolls the content; the shell around it must stay where it is, so no `scrollIntoView`. */
function scroller(node: HTMLElement): HTMLElement | null {
  for (let parent = node.parentElement; parent; parent = parent.parentElement) {
    const { overflowY } = getComputedStyle(parent);
    if (
      (overflowY === "auto" || overflowY === "scroll") &&
      parent.scrollHeight > parent.clientHeight
    )
      return parent;
  }
  return null;
}

function centre(node: HTMLElement) {
  const box = node.getBoundingClientRect();
  const holder = scroller(node);
  if (holder) {
    const frame = holder.getBoundingClientRect();
    holder.scrollTop += box.top + box.height / 2 - (frame.top + frame.height / 2);
  } else if (box.height > 0) {
    window.scrollTo({ top: window.scrollY + box.top + box.height / 2 - window.innerHeight / 2 });
  }
}

export function useLinkFocus(kind: string, number: string | undefined) {
  const [params] = useSearchParams();
  const doc = params.get("doc");
  const focused =
    params.get("focus") === CLIENT_LINK_FOCUS &&
    (doc === null || doc === `${kind}:${number ?? ""}`);
  const block = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const node = block.current;
    if (!focused || !node) return undefined;
    centre(node);
    if (typeof ResizeObserver !== "function") return undefined;
    const observer = new ResizeObserver(() => {
      centre(node);
    });
    observer.observe(document.body);
    for (let parent = node.parentElement; parent; parent = parent.parentElement)
      observer.observe(parent);
    // the person's own scrolling ends it at once
    const stop = () => {
      observer.disconnect();
    };
    const events = ["wheel", "touchstart", "pointerdown", "keydown"] as const;
    for (const name of events) window.addEventListener(name, stop, { once: true, passive: true });
    const timer = window.setTimeout(stop, SETTLE_MS);
    return () => {
      stop();
      window.clearTimeout(timer);
      for (const name of events) window.removeEventListener(name, stop);
    };
  }, [focused]);
  return block;
}
