/**
 * Toasts on a phone (UI-SMALLS-2). One safe place at the bottom above the module bar (styles/toast.css); they never resize
 * the working area, and they never lie on an open window or drawer: while one is open the stack is held back (hidden, its
 * timers stopped) and comes back when the window closes.
 */
export const HELD_ATTRIBUTE = "data-pf-toast-held";

export const isPhone = (): boolean =>
  typeof window.matchMedia === "function" && window.matchMedia("(max-width: 767px)").matches;

/** A window or drawer is on screen; a closed one stays in the DOM without a box. */
export const windowOpen = (): boolean =>
  [...document.querySelectorAll('[role="dialog"]')].some((el) => el.getClientRects().length > 0);

/** Keeps the attribute on `<html>` true to the screen and reports each change. Returns the cleanup. */
export function watchPhoneWindows(onChange: (held: boolean) => void): () => void {
  const root = document.documentElement;
  let held = false;
  let frame = 0;
  const check = () => {
    frame = 0;
    const next = isPhone() && windowOpen();
    if (next === held) return;
    held = next;
    root.toggleAttribute(HELD_ATTRIBUTE, held);
    onChange(held);
  };
  const schedule = () => {
    if (frame === 0) frame = window.requestAnimationFrame(check);
  };
  const observer = new MutationObserver(schedule);
  observer.observe(document.body, {
    childList: true,
    subtree: true,
    attributes: true,
    attributeFilter: ["class", "style"],
  });
  window.addEventListener("resize", schedule);
  check();
  return () => {
    observer.disconnect();
    window.removeEventListener("resize", schedule);
    if (frame !== 0) window.cancelAnimationFrame(frame);
    root.removeAttribute(HELD_ATTRIBUTE);
  };
}
