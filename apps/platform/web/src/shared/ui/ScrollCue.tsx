import { type ReactNode, useLayoutEffect, useRef } from "react";

import "./scroll-cue.css";

/**
 * A shadow at the edge of a scroller that hides something beyond it: a wide table says that it goes on (ui-standard.md
 * §7). The scroller is the only child.
 */
export function ScrollCue({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const cue = ref.current;
    const scroller = cue?.firstElementChild;
    if (!cue || !scroller) return;
    const update = () => {
      const rest = scroller.scrollWidth - scroller.clientWidth - scroller.scrollLeft;
      cue.toggleAttribute("data-left", scroller.scrollLeft > 1);
      cue.toggleAttribute("data-right", rest > 1);
    };
    update();
    scroller.addEventListener("scroll", update, { passive: true });
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(update);
    observer?.observe(scroller);
    for (const child of scroller.children) observer?.observe(child);
    return () => {
      scroller.removeEventListener("scroll", update);
      observer?.disconnect();
    };
  });
  return (
    <div className="pf-scroll-cue" ref={ref}>
      {children}
    </div>
  );
}
