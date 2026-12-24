import { fireEvent } from "@testing-library/react";

/**
 * jsdom never fires `transitionend`, so an antd leave animation never finishes there. For the spinner of a button that
 * is a trap: the icon stays in the button for good and its accessible name stays "loading…Save", so a test that looks
 * for the button by its name after a request fails — but only when the request was slow enough for the spinner to show,
 * that is, on a loaded machine. Here the event a browser would fire is fired for that one icon; other animations are
 * left alone (tests of dialogs and menus count the closed ones that stay in the tree).
 */
const LEAVING = "ant-btn-loading-icon-motion-leave-active";

export function finishSpinnerLeaves(root: Node): MutationObserver {
  const observer = new MutationObserver((records) => {
    for (const { target } of records) {
      if (target instanceof Element && target.classList.contains(LEAVING)) {
        // antd listens for the prefixed or the plain name, depending on what the DOM claims to support
        fireEvent.transitionEnd(target);
        target.dispatchEvent(new Event("webkitTransitionEnd"));
      }
    }
  });
  observer.observe(root, { subtree: true, attributes: true, attributeFilter: ["class"] });
  return observer;
}
