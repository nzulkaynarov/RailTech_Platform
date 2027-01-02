/// <reference lib="dom" />
/// <reference lib="dom.iterable" />
// Browser side of the geometry check (ui-standard.md §4, §5, §11). `collectGeometry` is serialized into the page by
// `page.evaluate`, so it must stay self-contained: no imports, no references to anything outside its own body.

export type GeometryRule =
  | "buttons-stuck"
  | "row-height"
  | "button-widths"
  | "cut-text"
  | "overlap"
  | "page-overflow"
  | "left-edge"
  | "note-gap"
  | "card-edge"
  | "touch-height"
  | "field-center"
  | "pop-over-field"
  | "stretched-control"
  | "detached-field"
  | "cut-control"
  | "chip-ellipsis"
  | "glued-text"
  | "tall-cell"
  | "hidden-columns"
  | "word-break"
  | "chip-at-edge"
  | "control-on-table";

export interface Violation {
  rule: GeometryRule;
  /** short element description: no pixel values, digits and month names replaced by `#` */
  element: string;
  /** measured values, for the failure message only (not part of the key) */
  detail: string;
}

export interface Geometry {
  /** normalized route, plus the heading of the open drawer or dialog, plus the viewport width */
  screen: string;
  violations: Violation[];
  /** how many elements are on the screen: a screen still being drawn is not settled yet */
  size: number;
}

export interface Exclusion {
  selector: string;
  reason: string;
}

/** A framed field and what stands inside it or drops from it, for `field-center` and `pop-over-field`. */
export interface InField {
  /** the common wrapper of the field and its marks or list */
  box: string;
  /** the field inside the box; the box itself when not named */
  field?: string;
  /** icons, key hints and the value: centred on the field vertically */
  marks?: string;
  /** the dropped list: does not lie on the field */
  pop?: string;
}

/** What another frontend adds to the selectors below; the rules themselves are the same for all. */
export interface Kit {
  groups: readonly Exclusion[];
  /** the open window or side sheet */
  overlays: string;
  /** a card and its head, for `card-edge` */
  card?: string;
  cardHead?: string;
  /** the touch norm in px, the token `density.touchTargetMin` */
  touchTarget: number;
  inField?: readonly InField[];
  /** widest allowed controls by the kind of content, for `stretched-control`; the rule is off without them */
  stretched?: Stretched;
}

/** Limits in px (the `control` tokens) and the containers where a control rightly fills its place. */
export interface Stretched {
  buttonMax: number;
  short: number;
  medium: number;
  long: number;
  /** the widest gap between a field and its neighbour in a row (`detached-field`) */
  detached: number;
  /** separate blocks and toolbars: a gap across or inside them is not a torn-off field */
  apart: readonly Exclusion[];
  /** from this viewport width on: below it a full-width field and button are right */
  from: number;
  /** a side panel or a dialog up to this width: its controls fill it */
  panel: number;
  /** what counts as a side panel or a dialog */
  panels: string;
  exempt: readonly Exclusion[];
}

export function collectGeometry(kit: Kit): Geometry {
  const { groups } = kit;
  const TRANSIENT =
    ".ant-message, .ant-notification, .ant-tooltip, .ant-popover, .ant-dropdown, .ant-select-dropdown, " +
    ".ant-picker-dropdown, .ant-table-measure-row, [aria-hidden='true'], svg, canvas, .textLayer";
  const GROUPS = groups.map((group) => group.selector).join(", ");
  const FIELDS =
    ".ant-select-selector, .ant-input-affix-wrapper, input.ant-input, .ant-picker, .ant-input-number, " +
    ".ant-input-number-affix-wrapper, .ant-segmented, [data-slot='input'], [data-slot='select-trigger']";
  const vw = document.documentElement.clientWidth;
  const found = new Map<string, Violation>();

  const visible = (el: Element): boolean => {
    const r = el.getBoundingClientRect();
    if (r.width <= 1 || r.height <= 1) return false;
    // parked above or left of the document: a skip link waiting for focus, screen-reader text
    if (r.bottom + window.scrollY <= 0 || r.right + window.scrollX <= 0) return false;
    return el.checkVisibility({
      opacityProperty: true,
      visibilityProperty: true,
    });
  };

  // The open drawer or dialog is the screen: what lies under its mask cannot be used and is checked elsewhere.
  const overlays = Array.from(
    document.querySelectorAll(
      [
        ".ant-drawer-open .ant-drawer-content, .ant-modal-wrap .ant-modal-content, [role='dialog'][aria-modal='true']",
        kit.overlays,
      ]
        .filter(Boolean)
        .join(", "),
    ),
  ).filter(visible);
  const overlay = overlays.at(-1) ?? null;
  const root: Element = overlay ?? document.body;

  const transient = (el: Element): boolean => {
    const hit = el.closest(TRANSIENT);
    return hit !== null && root.contains(hit) && hit !== root;
  };

  const clean = (text: string): string =>
    text
      .replace(/\s+/g, " ")
      .trim()
      // a month name after a number is a date: it changes with the calendar
      .replace(
        /(?<=\d\s?)(янв|февр?|мар|апр|ма[йя]|июн|июл|авг|сент?|окт|нояб?|дек)[а-яё]*\.?(?![а-яё])/gi,
        "#",
      )
      .replace(/\d+([\s.,:]\d+)*/g, "#")
      .slice(0, 28)
      .trim();

  const textOf = (node: Element | null | undefined): string =>
    clean((node as Partial<HTMLElement> | null | undefined)?.innerText ?? "");

  /** What a person would call the element itself: its text, `aria-label`, placeholder or `<label>`. */
  const ownName = (el: Element): string => {
    const input = el.matches("input, textarea")
      ? (el as HTMLInputElement)
      : el.querySelector("input, textarea");
    const text =
      el.getAttribute("aria-label") ||
      (el as Partial<HTMLElement>).innerText?.split("\n").find((line) => line.trim() !== "") ||
      el.getAttribute("placeholder") ||
      input?.getAttribute("aria-label") ||
      input?.getAttribute("placeholder") ||
      (input as HTMLInputElement | null)?.labels?.[0]?.innerText ||
      "";
    return clean(text);
  };

  const labelledBy = (node: Element): string =>
    (node.getAttribute("aria-labelledby") ?? "")
      .split(" ")
      .map((id) => textOf(id ? document.getElementById(id) : null))
      .join(" ")
      .trim();

  /**
   * Where an element without a name of its own stands. A class name changes with any refactoring, so it is the last
   * resort: first the column header or the nearest labelled ancestor, then the nearest role.
   */
  const place = (el: Element): string => {
    let role = "";
    for (let node = el.parentElement; node && node !== document.body; node = node.parentElement) {
      if (node.matches("td")) {
        const at = (node as HTMLTableCellElement).cellIndex;
        const table = node.closest(".ant-table") ?? node.closest("table");
        const header = textOf(table?.querySelector("thead tr")?.children[at]);
        if (header) return `column «${header}»`;
      }
      const label =
        clean(node.getAttribute("aria-label") ?? "") ||
        labelledBy(node) ||
        (node.matches("fieldset") ? textOf(node.querySelector(":scope > legend")) : "") ||
        (node.matches(".ant-form-item") ? textOf(node.querySelector("label")) : "");
      if (label) return `«${label}»`;
      role ||= node.getAttribute("role") ?? "";
    }
    if (role) return `role ${role}`;
    let parent = el.parentElement;
    while (parent && !Array.from(parent.classList).some((c) => c.startsWith("pf-"))) {
      parent = parent.parentElement;
    }
    return Array.from(parent?.classList ?? []).find((c) => c.startsWith("pf-")) ?? "page";
  };

  const kind = (el: Element): string => {
    if (el.matches("button, .ant-btn, [data-slot='button']")) return "button";
    if (el.matches(".ant-select-selector, [data-slot='select-trigger']")) return "select";
    if (el.matches("input, textarea") || el.querySelector("input, textarea")) return "field";
    return el.tagName.toLowerCase();
  };

  const describe = (el: Element): string => {
    const label = ownName(el);
    if (!label) return `${kind(el)} in ${place(el)}`;
    const classes = Array.from(el.classList);
    const own =
      classes.find((c) => c.startsWith("pf-")) ?? classes.find((c) => c.startsWith("ant-"));
    const tag = kind(el) === "button" ? "button" : (own ?? el.tagName.toLowerCase());
    return `${tag} «${label}»`;
  };

  const report = (rule: GeometryRule, element: string, detail: string): void => {
    const key = `${rule}|${element}`;
    if (!found.has(key)) found.set(key, { rule, element, detail });
  };

  const all = Array.from(root.querySelectorAll<HTMLElement>("*")).filter((el) => !transient(el));
  const shown = all.filter(visible);

  const framed = (el: Element): boolean => {
    const cs = getComputedStyle(el);
    const solid = (color: string): boolean => color !== "transparent" && !/,\s*0\)$/.test(color);
    const border =
      parseFloat(cs.borderTopWidth) > 0 &&
      parseFloat(cs.borderLeftWidth) > 0 &&
      cs.borderTopStyle !== "none" &&
      solid(cs.borderTopColor);
    return border || solid(cs.backgroundColor);
  };
  const buttons = shown.filter((el) => {
    if (!el.matches("button, a.ant-btn, [data-slot='button']")) return false;
    if (el.matches("[role='switch'], [role='checkbox'], [role='tab']")) return false;
    const r = el.getBoundingClientRect();
    // up to three lines of a wrapped label; anything taller is a tile or a card that happens to be a button
    return r.height >= 16 && r.height <= 80 && framed(el);
  });
  const grouped = (el: Element): boolean =>
    el.closest(GROUPS) !== null ||
    // icon actions of a table row stand tight on purpose
    (el.closest("td") !== null && (el as HTMLElement).innerText.trim() === "");
  const loose = buttons.filter((el) => !grouped(el));

  const commonAncestor = (a: Element, b: Element, depth: number): Element | null => {
    let node: Element | null = a.parentElement;
    for (let up = 0; node && up < depth; up += 1, node = node.parentElement) {
      if (node.contains(b)) {
        let other = b.parentElement;
        for (let step = 0; other && step < depth; step += 1, other = other.parentElement) {
          if (other === node) return node;
        }
        return null;
      }
    }
    return null;
  };

  const pair = (a: Element, b: Element): string => [describe(a), describe(b)].sort().join(" + ");

  const alone = (el: Element): boolean => {
    const r = el.getBoundingClientRect();
    return loose.every((other) => {
      if (other === el) return true;
      const o = other.getBoundingClientRect();
      const sameLine = Math.min(r.bottom, o.bottom) - Math.max(r.top, o.top) > 2;
      return !sameLine || !commonAncestor(el, other, 3);
    });
  };

  const visibleLine = (el: Element): boolean =>
    el.checkVisibility({ opacityProperty: true, visibilityProperty: true });

  // A line drawn between two buttons (a border, `hr`, a divider) puts them in different blocks.
  const ruled = (box: Element, a: DOMRect, b: DOMRect): boolean => {
    const [upper, lower] = a.top <= b.top ? [a, b] : [b, a];
    const solid = (width: string, style: string, color: string): boolean =>
      parseFloat(width) > 0 &&
      style !== "none" &&
      color !== "transparent" &&
      !/,\s*0\)$/.test(color);
    return [box, ...box.querySelectorAll("*")].some((el) => {
      if (el.closest("button, a.ant-btn, [data-slot='button']") || !visibleLine(el)) return false;
      const r = el.getBoundingClientRect();
      if (Math.min(r.right, upper.right) <= Math.max(r.left, upper.left)) return false;
      const cs = getComputedStyle(el);
      const between = (y: number): boolean => y >= upper.bottom - 0.5 && y <= lower.top + 0.5;
      return (
        (solid(cs.borderTopWidth, cs.borderTopStyle, cs.borderTopColor) && between(r.top)) ||
        (solid(cs.borderBottomWidth, cs.borderBottomStyle, cs.borderBottomColor) &&
          between(r.bottom))
      );
    });
  };

  // 1. buttons-stuck, 3. button-widths
  for (let i = 0; i < loose.length; i += 1) {
    for (let j = i + 1; j < loose.length; j += 1) {
      const a = loose[i];
      const b = loose[j];
      if (a.contains(b) || b.contains(a)) continue;
      const box = commonAncestor(a, b, 3);
      if (!box) continue;
      const ra = a.getBoundingClientRect();
      const rb = b.getBoundingClientRect();
      const high = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
      const wide = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left);
      const gapX = Math.max(ra.left, rb.left) - Math.min(ra.right, rb.right);
      const gapY = Math.max(ra.top, rb.top) - Math.min(ra.bottom, rb.bottom);
      // a few pixels of one over the other is the same defect; a deeper overlap is rule `overlap`
      if (high > Math.min(ra.height, rb.height) / 2 && gapX >= -3 && gapX < 7.5) {
        report("buttons-stuck", pair(a, b), `gap ${gapX.toFixed(0)}`);
      }
      if (wide > 2 && gapY >= -4 && gapY < 7.5) {
        report("buttons-stuck", pair(a, b), `gap ${gapY.toFixed(0)}`);
      }
      const style = getComputedStyle(box);
      const column =
        box.matches(".ant-space-vertical") ||
        (style.display.includes("flex") && style.flexDirection === "column");
      // a one-character mark («×») beside a button is not a second button of a stack
      const texts = a.innerText.trim().length > 1 && b.innerText.trim().length > 1;
      // a button that shares its line with another one is a wrapped toolbar or a grid, not a stack;
      // 24 px is the space between blocks (ui-standard §4), so is a drawn line
      if (column && texts && wide > 2 && gapY >= -1 && gapY < 23.5 && alone(a) && alone(b)) {
        if (Math.abs(ra.width - rb.width) > 2 && !ruled(box, ra, rb)) {
          report("button-widths", pair(a, b), `${ra.width.toFixed(0)} vs ${rb.width.toFixed(0)}`);
        }
      }
    }
  }
  /** Width the button would take by itself: its contents, paddings and border. */
  const natural = (el: Element): number => {
    const range = document.createRange();
    range.selectNodeContents(el);
    const cs = getComputedStyle(el);
    return [cs.paddingLeft, cs.paddingRight, cs.borderLeftWidth, cs.borderRightWidth].reduce(
      (sum, side) => sum + parseFloat(side),
      range.getBoundingClientRect().width,
    );
  };
  // Accepted look of `ActionRow`: buttons that do not fit one line stand in a column of one width, the width of the
  // longest of them. A column stretched beyond that, and a button on its own, are not covered.
  const columnOfLongest = (el: Element): boolean => {
    const r = el.getBoundingClientRect();
    const others = loose.filter((other) => {
      if (other === el) return false;
      const o = other.getBoundingClientRect();
      return (
        Math.abs(o.left - r.left) <= 1 &&
        Math.abs(o.width - r.width) <= 1 &&
        commonAncestor(el, other, 3) !== null &&
        alone(other)
      );
    });
    const longest = Math.max(...[el, ...others].map(natural));
    return others.length > 0 && Math.abs(r.width - longest) <= 2;
  };
  if (vw >= 1280) {
    for (const el of loose) {
      const r = el.getBoundingClientRect();
      const parent = el.parentElement;
      if (!parent || r.width <= 320 || el.innerText.trim() === "") continue;
      const cs = getComputedStyle(parent);
      const inner = parent.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
      // Accepted exception: the single action of a narrow centred form (sign-in, password reset, first start) is meant
      // to span it — there is nothing beside it to line up with.
      const form = el.closest("form");
      if (form && loose.filter((other) => form.contains(other)).length === 1) {
        const f = form.getBoundingClientRect();
        if (f.width <= 420 && Math.abs(f.left - (vw - f.right)) <= 8) continue;
      }
      if (columnOfLongest(el)) continue;
      if (el.matches(".ant-btn-block") || (el.matches(".ant-btn") && r.width >= inner - 2)) {
        report("button-widths", `full width ${describe(el)}`, r.width.toFixed(0));
      }
    }
  }

  // 12. stretched-control: on a wide screen a control is as wide as its content needs, not as its block
  const limits = kit.stretched;
  if (limits && vw >= limits.from) {
    const WRAPPERS =
      ".ant-select, .ant-picker, .ant-input-number-group-wrapper, .ant-input-number-affix-wrapper, " +
      ".ant-input-number, .ant-input-group-wrapper, .ant-input-affix-wrapper";
    const exempt = limits.exempt.map((item) => item.selector).join(", ");
    const panel = (el: Element): boolean => {
      const box = el.closest(limits.panels);
      return box !== null && box.getBoundingClientRect().width <= limits.panel + 1;
    };
    const isField = (el: Element): boolean =>
      (el.matches(WRAPPERS) ||
        el.matches(
          "input:not([type='checkbox']):not([type='radio']):not([type='file']):not([type='range']), textarea",
        )) &&
      // the outermost wrapper is the control
      el.parentElement?.closest(WRAPPERS) === null;
    /** The label of the field, not the value in it: the key must not change with the data. */
    const caption = (el: Element): string => {
      const input = el.matches("input, textarea")
        ? (el as HTMLInputElement)
        : el.querySelector<HTMLInputElement>("input:not([type='hidden'])");
      const labelled =
        textOf(input?.labels?.[0]) ||
        textOf(el.closest(".ant-form-item")?.querySelector("label")) ||
        clean(input?.getAttribute("aria-label") ?? "") ||
        (input ? labelledBy(input) : "") ||
        clean(input?.getAttribute("placeholder") ?? "") ||
        textOf(el.querySelector(".ant-select-selection-placeholder"));
      return labelled ? `field «${labelled}»` : `field in ${place(el)}`;
    };
    const limitOf = (el: Element): number => {
      if (el.closest(".pf-w-long")) return limits.long;
      if (el.closest(".pf-w-short")) return limits.short;
      if (el.matches(".ant-picker-range")) return limits.medium;
      const short =
        el.matches(
          ".ant-picker, .ant-input-number, .ant-input-number-affix-wrapper, .ant-input-number-group-wrapper",
        ) ||
        el.querySelector(
          "input[type='tel'], input[inputmode='numeric'], input[inputmode='decimal']",
        ) !== null;
      return short ||
        el.matches("input[type='tel'], input[inputmode='numeric'], input[inputmode='decimal']")
        ? limits.short
        : limits.medium;
    };
    /** The width the button's own words and icon need, with its paddings and borders. */
    const natural = (el: Element): number => {
      const range = document.createRange();
      range.selectNodeContents(el);
      const style = getComputedStyle(el);
      return (
        range.getBoundingClientRect().width +
        parseFloat(style.paddingLeft) +
        parseFloat(style.paddingRight) +
        parseFloat(style.borderLeftWidth) +
        parseFloat(style.borderRightWidth)
      );
    };
    const asWords = (el: Element): boolean => el.getBoundingClientRect().width <= natural(el) + 8;
    /** A column of equal buttons is as wide as the longest of them. */
    const alignedWithWords = (el: Element): boolean => {
      const own = el.getBoundingClientRect();
      return buttons.some((other) => {
        const box = other.getBoundingClientRect();
        return (
          other !== el &&
          Math.abs(box.left - own.left) <= 1 &&
          Math.abs(box.width - own.width) <= 1 &&
          asWords(other)
        );
      });
    };
    /** The only action of a narrow form (sign-in) spans it on purpose. */
    const onlyActionOfNarrowForm = (el: Element): boolean => {
      const form = el.closest("form");
      return (
        form !== null &&
        form.getBoundingClientRect().width <= 420 &&
        buttons.filter((other) => form.contains(other) && !other.matches(".ant-btn-link"))
          .length === 1
      );
    };
    for (const el of shown) {
      const button = el.matches(".ant-btn") && buttons.includes(el);
      // a text, link or icon button has no frame: what stretches is the invisible area that takes the click
      const bare = !button && el.matches("button.ant-btn, a.ant-btn");
      const field = !button && !bare && !el.matches("textarea") && isField(el);
      if (!button && !bare && !field) continue;
      if ((exempt && el.closest(exempt)) || panel(el)) continue;
      const { width } = el.getBoundingClientRect();
      if (bare) {
        const spare = width - natural(el);
        if (spare > limits.detached && !onlyActionOfNarrowForm(el)) {
          report(
            "stretched-control",
            describe(el),
            `click area ${width.toFixed(0)} wide, content ${natural(el).toFixed(0)}`,
          );
        }
        continue;
      }
      const limit = button ? limits.buttonMax : limitOf(el);
      if (width <= limit + 1) continue;
      if (button && (asWords(el) || alignedWithWords(el) || onlyActionOfNarrowForm(el))) continue;
      report(
        "stretched-control",
        button ? describe(el) : caption(el),
        `${width.toFixed(0)} wide, limit ${String(limit)}`,
      );
    }

    // 13. detached-field: a field in a row stays next to what it belongs to
    /** Right edge of what is really drawn inside: words, controls and pictures, not the empty box. */
    const inkRight = (el: Element): number => {
      const MARKS = `${WRAPPERS}, input, textarea, .ant-btn, img, svg, .ant-checkbox, .ant-radio, .ant-switch, .ant-tag`;
      let right = el.matches(MARKS) ? el.getBoundingClientRect().right : -Infinity;
      for (const mark of el.querySelectorAll(MARKS)) {
        if (!visible(mark)) continue;
        right = Math.max(right, mark.getBoundingClientRect().right);
      }
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        const holder = node.parentElement;
        if (!holder || !node.textContent?.trim() || !visible(holder)) continue;
        const range = document.createRange();
        range.selectNodeContents(node);
        const lines = [...range.getClientRects()].filter((rect) => rect.width > 1);
        for (const rect of lines) right = Math.max(right, rect.right);
        // wrapped words fill their box: the ragged end of a line is not a gap
        if (new Set(lines.map((rect) => Math.round(rect.top))).size > 1) {
          right = Math.max(right, holder.getBoundingClientRect().right);
        }
      }
      return right;
    };
    const FILLED = `${WRAPPERS}, input:not([type='checkbox']):not([type='radio']), textarea`;
    const HEADING = "h1, h2, h3, h4, h5, h6, [role='heading']";
    const APART = limits.apart.map((item) => item.selector).join(", ");
    /** The narrowest gap of one column of fields in one list: the widest row decides. */
    const columns = new Map<string, { field: Element; gap: number }>();
    const lists = new Map<Element, number>();
    for (const field of shown) {
      if (!isField(field) || (exempt && field.closest("td, th"))) continue;
      const own = field.getBoundingClientRect();
      const chain: Element[] = [];
      for (let up: Element | null = field; up; up = up.parentElement) chain.push(up);
      for (const node of chain) {
        const parent = node.parentElement;
        if (!parent) break;
        if (parent === document.body || node.matches("main") || (APART && node.matches(APART)))
          break;
        const box = node.getBoundingClientRect();
        let left: { right: number; width: number; field: boolean } | null = null;
        for (let sibling = node.previousElementSibling; sibling;) {
          const other = sibling.getBoundingClientRect();
          if (
            visible(sibling) &&
            other.top < own.bottom - 1 &&
            other.bottom > own.top + 1 &&
            other.right <= own.left + 1
          ) {
            // a title on the left and its actions on the right is a header; a name in a list row is not
            const titled = sibling.matches(HEADING) && !parent.closest("li");
            const right = titled ? own.left : inkRight(sibling);
            if (right > -Infinity && (!left || right > left.right)) {
              left = {
                right: APART && sibling.matches(APART) ? own.left : right,
                width: other.width,
                field: sibling.matches(FILLED) || sibling.querySelector(FILLED) !== null,
              };
            }
          }
          sibling = sibling.previousElementSibling;
        }
        if (!left) continue;
        // columns of one width: a short value in a column is not torn off
        const tracks = getComputedStyle(parent).gridTemplateColumns.split(" ").map(parseFloat);
        // equal columns excuse a gap between two fields, not between a label and its field
        const equal =
          left.field &&
          (Math.abs(left.width - box.width) <= 4 ||
            (getComputedStyle(parent).display === "grid" &&
              tracks.length > 1 &&
              Math.max(...tracks) - Math.min(...tracks) <= 4));
        if (!equal && !(APART && parent.matches(APART))) {
          const list = parent.parentElement ?? parent;
          if (!lists.has(list)) lists.set(list, lists.size);
          const key = `${String(lists.get(list))}:${String(Math.round(own.left / 4))}`;
          const gap = own.left - left.right;
          const known = columns.get(key);
          if (!known || gap < known.gap) columns.set(key, { field, gap });
        }
        break;
      }
    }
    for (const { field, gap } of columns.values()) {
      if (gap <= limits.detached) continue;
      report(
        "detached-field",
        caption(field),
        `${gap.toFixed(0)} from its neighbour, limit ${String(limits.detached)}`,
      );
    }
  }

  // 2. row-height
  const fields = shown.filter((el) => {
    if (!el.matches(FIELDS)) return false;
    if (el.closest(".ant-select-multiple, textarea, .ant-input-textarea-affix-wrapper"))
      return false;
    // the framed wrapper is the control, what it contains is not
    return (
      el.parentElement?.closest(
        ".ant-input-affix-wrapper, .ant-input-number-affix-wrapper, .ant-input-number, .ant-picker",
      ) === null
    );
  });
  const controls = [
    ...fields,
    ...buttons.filter(
      (el) => !el.closest(FIELDS) && !el.closest(".ant-input-number, .ant-picker, .ant-table"),
    ),
  ].filter((el) => !el.closest(".ant-pagination, .ant-tabs-nav, .fc-button-group"));
  for (let i = 0; i < controls.length; i += 1) {
    for (let j = i + 1; j < controls.length; j += 1) {
      const a = controls[i];
      const b = controls[j];
      if (a.contains(b) || b.contains(a)) continue;
      const ra = a.getBoundingClientRect();
      const rb = b.getBoundingClientRect();
      const gapX = Math.max(ra.left, rb.left) - Math.min(ra.right, rb.right);
      const high = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
      if (gapX < -1 || gapX > 24 || high <= Math.min(ra.height, rb.height) / 2) continue;
      if (Math.abs(ra.height - rb.height) <= 1.5 || !commonAncestor(a, b, 6)) continue;
      report("row-height", pair(a, b), `${ra.height.toFixed(0)} vs ${rb.height.toFixed(0)}`);
    }
  }

  // 10. touch-height: under a finger no control is lower than the touch norm
  if (window.matchMedia("(pointer: coarse)").matches) {
    // What is measured: `controls` of row-height and the multiple selector (its frame grows with tags, the norm is its
    // lower bound). Left out, each with its reason (the same list is in ui-standard.md, «Как стандарт проверяется»):
    const TOUCH_EXEMPT = [
      // a mark beside its label: the finger hits the label; switches, ticks and tabs are not in `buttons` at all
      "[role='radio']",
      // known gaps, the norm is not applied to them yet: page strip, tab bar extras, calendar view switch
      ".ant-pagination, .ant-tabs-nav, .fc-button-group",
    ].join(", ");
    // Not in `controls` either: buttons inside a table row (row density, a known gap on the tablet) and textarea
    // (two lines and more are above the norm by themselves).
    const multiple = shown.filter((el) =>
      el.matches(".ant-select-multiple > .ant-select-selector"),
    );
    for (const control of [...controls, ...multiple]) {
      if (control.matches(TOUCH_EXEMPT)) continue;
      const { height } = control.getBoundingClientRect();
      if (height < kit.touchTarget - 0.5)
        report("touch-height", describe(control), height.toFixed(0));
    }
  }

  // 11. field-center, pop-over-field: what stands inside a field is centred on it, what drops from it lies beside it
  for (const spec of kit.inField ?? []) {
    for (const box of Array.from(root.querySelectorAll<HTMLElement>(spec.box))) {
      const field = spec.field ? box.querySelector<HTMLElement>(spec.field) : box;
      if (!field || transient(box) || !visible(field)) continue;
      const frame = field.getBoundingClientRect();
      for (const mark of spec.marks
        ? Array.from(box.querySelectorAll<HTMLElement>(spec.marks))
        : []) {
        if (!visible(mark)) continue;
        const r = mark.getBoundingClientRect();
        const off = (r.top + r.bottom) / 2 - (frame.top + frame.bottom) / 2;
        if (Math.abs(off) > 1) {
          const name = mark.matches("input") ? "value" : clean(mark.innerText) || "icon";
          report("field-center", `${name} in ${describe(field)}`, `${off.toFixed(1)} off centre`);
        }
      }
      for (const pop of spec.pop ? Array.from(box.querySelectorAll<HTMLElement>(spec.pop)) : []) {
        if (!visible(pop)) continue;
        const r = pop.getBoundingClientRect();
        const over = Math.min(r.bottom, frame.bottom) - Math.max(r.top, frame.top);
        if (over > 1)
          report("pop-over-field", describe(field), `${over.toFixed(0)} over the field`);
      }
    }
  }

  // Text of the screen, with the part of it that is actually painted
  interface Box {
    left: number;
    right: number;
    top: number;
    bottom: number;
  }
  const painted = (el: Element, rect: Box): Box | null => {
    const out = {
      left: rect.left,
      right: rect.right,
      top: rect.top,
      bottom: rect.bottom,
    };
    for (
      let node: Element | null = el;
      node && node !== document.documentElement;
      node = node.parentElement
    ) {
      const cs = getComputedStyle(node);
      if (cs.overflowX === "visible" && cs.overflowY === "visible") continue;
      const r = node.getBoundingClientRect();
      if (cs.overflowX !== "visible") {
        out.left = Math.max(out.left, r.left);
        out.right = Math.min(out.right, r.right);
      }
      if (cs.overflowY !== "visible") {
        out.top = Math.max(out.top, r.top);
        out.bottom = Math.min(out.bottom, r.bottom);
      }
    }
    return out.right - out.left > 1 && out.bottom - out.top > 1 ? out : null;
  };
  const texts: { el: HTMLElement; rect: Box }[] = [];
  for (const el of shown) {
    // the body of a folded `details` is not painted
    if (el.closest("details:not([open])") && !el.closest("summary")) continue;
    for (const node of el.childNodes) {
      if (node.nodeType !== Node.TEXT_NODE || (node.textContent ?? "").trim() === "") continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      for (const rect of range.getClientRects()) {
        if (rect.width > 1 && rect.height > 1) texts.push({ el, rect });
      }
    }
  }

  // 4. cut-text
  const hinted = (el: Element): boolean => el.closest("[title]:not([title=''])") !== null;
  const ellipsis = (cs: CSSStyleDeclaration): boolean =>
    cs.textOverflow === "ellipsis" ||
    !["", "none"].includes(cs.getPropertyValue("-webkit-line-clamp"));
  const CUT_SKIP =
    ".ant-tabs-nav, .ant-select, .ant-picker, .ant-input-number, .fc, .ant-table-sticky-holder, .ant-carousel";
  const inspectCut = (el: HTMLElement, rect: Box): void => {
    if (el.closest(CUT_SKIP) || hinted(el)) return;
    for (
      let node: HTMLElement | null = el;
      node && node !== document.documentElement;
      node = node.parentElement
    ) {
      const cs = getComputedStyle(node);
      if (ellipsis(cs)) return;
      const r = node.getBoundingClientRect();
      // a box collapsed to nothing hides its content on purpose (closed panel, screen-reader text)
      if (r.width <= 4 || r.height <= 4) return;
      const overX = rect.right - r.right > 2 || r.left - rect.left > 2;
      if (overX) {
        if (cs.overflowX === "auto" || cs.overflowX === "scroll") return;
        if (cs.overflowX === "hidden" || cs.overflowX === "clip") {
          report("cut-text", describe(el), `cut at the side by ${describe(node)}`);
          return;
        }
      }
      const overY = rect.bottom - r.bottom > 4 || r.top - rect.top > 4;
      if (overY) {
        if (cs.overflowY === "auto" || cs.overflowY === "scroll") return;
        if (cs.overflowY === "hidden" || cs.overflowY === "clip") {
          report("cut-text", describe(el), `cut at the bottom by ${describe(node)}`);
          return;
        }
      }
    }
  };
  for (const { el, rect } of texts) inspectCut(el, rect);
  for (const el of loose) inspectCut(el, el.getBoundingClientRect());

  // 5. overlap
  const CONTROL =
    "button, a.ant-btn, .ant-select, .ant-input-affix-wrapper, .ant-input-number, .ant-picker, input";
  const layer = (el: Element): Element | null => {
    for (let node: Element | null = el; node; node = node.parentElement) {
      const cs = getComputedStyle(node);
      if (cs.position === "fixed" || cs.position === "sticky") return node;
      // a drop-down of its own (search results, hints) lies over the page on purpose
      if (cs.position === "absolute" && cs.zIndex !== "auto" && Number(cs.zIndex) > 0) return node;
    }
    return null;
  };
  const items: {
    el: Element;
    owner: Element;
    rect: Box;
    layer: Element | null;
  }[] = [];
  const push = (el: Element, rect: Box): void => {
    if (el.closest(".ant-badge, .ant-float-btn, .ant-ribbon, .fc-event, .ant-avatar-group")) return;
    const part = painted(el, rect);
    if (part)
      items.push({
        el,
        owner: el.closest(CONTROL) ?? el,
        rect: part,
        layer: layer(el),
      });
  };
  for (const { el, rect } of texts) push(el, rect);
  for (const el of [...buttons, ...fields]) push(el, el.getBoundingClientRect());
  for (let i = 0; i < items.length; i += 1) {
    for (let j = i + 1; j < items.length; j += 1) {
      const a = items[i];
      const b = items[j];
      const wide = Math.min(a.rect.right, b.rect.right) - Math.max(a.rect.left, b.rect.left);
      const high = Math.min(a.rect.bottom, b.rect.bottom) - Math.max(a.rect.top, b.rect.top);
      if (wide <= 3 || high <= 4 || a.layer !== b.layer) continue;
      if (a.owner === b.owner || a.owner.contains(b.owner) || b.owner.contains(a.owner)) continue;
      report("overlap", pair(a.owner, b.owner), `${wide.toFixed(0)} x ${high.toFixed(0)}`);
    }
  }

  // 6. page-overflow: the document, and what scrolls in its place — the shell keeps the document still and scrolls
  // `main`, a drawer or a dialog scrolls its body. A table inside its own scroll container widens none of them.
  const sideways = (el: Element, name: string): void => {
    const over = el.scrollWidth - el.clientWidth;
    if (over > 1) report("page-overflow", name, `+${String(over)}`);
  };
  sideways(document.documentElement, "page");
  const scrollers = overlay
    ? ".ant-drawer-body, .ant-modal-body, [data-slot='dialog-body'], [data-slot='sheet-body']"
    : "main";
  for (const el of [root, ...root.querySelectorAll(scrollers)]) {
    if (el !== document.body && el.matches(scrollers) && visible(el)) {
      sideways(el, overlay ? "window body" : "main");
    }
  }

  // 7. left-edge
  const columns = [root, ...shown].filter((el) => {
    if (
      el.matches(
        "form, .ant-form, main, .ant-drawer-body, .ant-modal-body, .ant-card-body, .ant-space-vertical",
      )
    ) {
      return true;
    }
    const cs = getComputedStyle(el);
    return cs.display === "flex" && cs.flexDirection === "column";
  });
  for (const column of columns) {
    const cs = getComputedStyle(column);
    // centred and right-hand columns (own messages in a chat) have no common left edge by design
    if (/center|end/.test(cs.alignItems) || cs.textAlign === "center") continue;
    if (
      column.closest(
        ".ant-menu, .ant-picker, .fc, .ant-table, .ant-select, .ant-tree, .ant-timeline, .ant-steps",
      )
    ) {
      continue;
    }
    const blocks = Array.from(column.children)
      .filter((child) => visible(child) && !transient(child))
      .filter((child) => {
        const own = getComputedStyle(child);
        return ["static", "relative"].includes(own.position) && !/center|end/.test(own.alignSelf);
      })
      .map((child) => ({ child, r: child.getBoundingClientRect() }))
      .filter(({ r }) => r.width > 40)
      .sort((a, b) => a.r.top - b.r.top);
    for (let i = 1; i < blocks.length; i += 1) {
      const upper = blocks[i - 1];
      const lower = blocks[i];
      if (lower.r.top < upper.r.bottom - 1) continue;
      const drift = Math.abs(lower.r.left - upper.r.left);
      // blocks held by their right edge (own messages in a chat, a right column) are not a drift
      const start = column.getBoundingClientRect().left + parseFloat(cs.paddingLeft) + 8;
      const heldRight = Math.abs(lower.r.right - upper.r.right) < 1.5;
      if (heldRight && lower.r.left > start && upper.r.left > start) continue;
      if (drift >= 1.5 && drift <= 7.5) {
        report("left-edge", pair(upper.child, lower.child), `drift ${drift.toFixed(0)}`);
      }
    }
  }

  // 8. note-gap: a label or a hint pressed against a field or a button
  const NOTES = "label, .pf-hint, .pf-fp-label, .ant-form-item-extra";
  const notes = shown.filter(
    (el) =>
      el.matches(NOTES) &&
      el.innerText.trim() !== "" &&
      // a label that wraps its own control (checkbox, radio) is the control
      el.querySelector("input, textarea, select, button, [role='switch']") === null &&
      el.closest("button, a.ant-btn, [data-slot='button']") === null &&
      el.closest(GROUPS) === null,
  );
  const touched = [...fields, ...shown.filter((el) => el.matches("textarea")), ...buttons];
  for (const note of notes) {
    const box = painted(note, note.getBoundingClientRect());
    if (!box) continue;
    // as tall as its box, as wide as its words: a hint block spans the column however short its text is
    const words = texts.filter(({ el }) => note.contains(el)).map(({ rect }) => rect);
    if (words.length === 0) continue;
    const own = {
      ...box,
      left: Math.max(box.left, Math.min(...words.map((r) => r.left))),
      right: Math.min(box.right, Math.max(...words.map((r) => r.right))),
    };
    for (const control of touched) {
      if (note.contains(control) || control.contains(note)) continue;
      if (layer(note) !== layer(control) || !commonAncestor(note, control, 4)) continue;
      const other = painted(control, control.getBoundingClientRect());
      if (!other) continue;
      const wide = Math.min(own.right, other.right) - Math.max(own.left, other.left);
      const high = Math.min(own.bottom, other.bottom) - Math.max(own.top, other.top);
      const gapX = Math.max(own.left, other.left) - Math.min(own.right, other.right);
      const gapY = Math.max(own.top, other.top) - Math.min(own.bottom, other.bottom);
      const shorter = Math.min(own.bottom - own.top, other.bottom - other.top);
      const above = wide > 2 && gapY >= -3 && gapY < 3.5;
      const beside = high > shorter / 2 && gapX >= -3 && gapX < 3.5;
      if (above || beside) {
        report("note-gap", pair(note, control), `gap ${(above ? gapY : gapX).toFixed(0)}`);
      }
    }
  }

  // 9. card-edge: the title of a card and what stands under it start on one line
  const CARDS = [".pf-card, .ant-card", kit.card].filter(Boolean).join(", ");
  const CARD_HEADS = [
    ":scope > .pf-card-head, :scope > .ant-card-head",
    kit.cardHead && `:scope > ${kit.cardHead}`,
  ]
    .filter(Boolean)
    .join(", ");
  for (const card of shown.filter((el) => el.matches(CARDS))) {
    const head = card.querySelector(CARD_HEADS);
    const title = head ? Array.from(head.children).find(visible) : undefined;
    if (!head || !title) continue;
    const edge = card.getBoundingClientRect().left;
    const under = (el: Element): boolean => card.contains(el) && el !== card && !head.contains(el);
    const lefts = [
      ...texts
        // a centred line (an empty state) has no left edge of its own
        .filter(({ el }) => under(el) && getComputedStyle(el).textAlign !== "center")
        .map(({ el, rect }) => ({ el, left: painted(el, rect)?.left })),
      // a box that reaches the frame of the card is a band across it, not the edge of the content
      ...shown
        .filter((el) => under(el) && framed(el))
        .map((el) => ({ el, left: painted(el, el.getBoundingClientRect())?.left }))
        .filter(({ left }) => left !== undefined && left - edge > 2.5),
    ].filter((item): item is { el: HTMLElement; left: number } => item.left !== undefined);
    const first = lefts.sort((a, b) => a.left - b.left).at(0);
    if (!first) continue;
    const body = first.left;
    const start = title.getBoundingClientRect().left;
    // content centred in the card (an empty state) has no left edge of its own
    if (body - edge > 48 || Math.abs(body - start) <= 1.5) continue;
    report(
      "card-edge",
      `card «${textOf(title)}»`,
      // the element that stands there, to find it on the screen
      `title ${(start - edge).toFixed(0)}, body ${(body - edge).toFixed(0)} at ${describe(first.el)}`,
    );
  }

  // 14. cut-control: nothing a person presses stands behind the edge of its box or of the screen. A box that scrolls
  // sideways hides it too: nobody looks for the last segment of a filter there. Where sideways movement is the design
  // itself (a table, the tab bar with its «more» button, a calendar, a carousel) the control is left to that component.
  const PRESSED =
    "button, a[href], input, select, textarea, [role='button'], [role='tab'], [role='checkbox'], [role='radio'], " +
    "[role='switch'], .ant-segmented-item, .ant-select";
  const SIDEWAYS =
    "table, .ant-table, [role='table'], [role='grid'], .ant-tabs-nav, .fc, .ant-carousel";
  for (const el of shown) {
    if (!el.matches(PRESSED) || el.parentElement?.closest(PRESSED) || el.closest(SIDEWAYS))
      continue;
    const r = el.getBoundingClientRect();
    let by: string | null = null;
    for (
      let node = el.parentElement;
      node && node !== document.body && node !== document.documentElement;
      node = node.parentElement
    ) {
      if (getComputedStyle(node).overflowX === "visible") continue;
      const box = node.getBoundingClientRect();
      // a box collapsed to nothing hides its content on purpose (closed panel)
      if (box.width <= 4) break;
      if (r.right - box.right > 2 || box.left - r.left > 2) {
        by = describe(node);
        break;
      }
    }
    if (by === null && (r.right - vw > 2 || r.left < -2)) by = "the edge of the screen";
    if (by !== null) report("cut-control", describe(el), `cut at the side by ${by}`);
  }

  // 15. chip-ellipsis: a status tag or a button is never cut, a hint does not excuse it (ui-standard.md §7)
  const CHIPS = ".ant-tag, .ant-btn, [data-slot='badge'], [data-slot='button']";
  for (const chip of shown.filter((el) => el.matches(CHIPS))) {
    const parts = [chip, ...chip.querySelectorAll<HTMLElement>("*")].filter(visible);
    const clipped = parts.some((part) => {
      const cs = getComputedStyle(part);
      return cs.overflowX !== "visible" && part.scrollWidth > part.clientWidth + 1;
    });
    const cell = chip.closest("td");
    // `data-spills-right`: a one-line note that runs on into an empty neighbour by design is not cut
    const spills =
      cell !== null &&
      chip.closest("[data-spills-right]") === null &&
      chip.getBoundingClientRect().right > cell.getBoundingClientRect().right + 2;
    if (clipped || spills) {
      report("chip-ellipsis", describe(chip), clipped ? "text cut" : "wider than its cell");
    }
  }

  // 16. glued-text: two words of two elements stand against each other and read as one
  const MARKUP = "mark, b, strong, em, i, u, s, sub, sup, wbr, svg, input, textarea";
  const edge = (node: Node, last: boolean): { char: string; rect: DOMRect } | null => {
    const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    const found: Text[] = [];
    if (node.nodeType === Node.TEXT_NODE) found.push(node as Text);
    for (let next = walker.nextNode(); next; next = walker.nextNode()) found.push(next as Text);
    const held = found.filter((text) => {
      const holder = text.parentElement;
      return text.data.length > 0 && holder !== null && visible(holder);
    });
    const text = held.at(last ? -1 : 0);
    if (!text) return null;
    const at = last ? text.data.length - 1 : 0;
    const range = document.createRange();
    range.setStart(text, at);
    range.setEnd(text, at + 1);
    const rect = range.getBoundingClientRect();
    return rect.width > 0 ? { char: text.data.charAt(at), rect } : null;
  };
  for (const parent of shown) {
    if (parent.closest(".ant-select, .ant-picker, .fc, .ProseMirror, .textLayer")) continue;
    const nodes = Array.from(parent.childNodes).filter(
      (node) => node.nodeType === Node.ELEMENT_NODE || node.nodeType === Node.TEXT_NODE,
    );
    for (let i = 1; i < nodes.length; i += 1) {
      const [left, right] = [nodes[i - 1] as Node, nodes[i] as Node];
      const elements = [left, right].filter((node): node is Element => node instanceof Element);
      if (elements.length === 0 || elements.some((el) => el.matches(MARKUP))) continue;
      const a = edge(left, true);
      const b = edge(right, false);
      if (!a || !b || !/\p{Ll}/u.test(a.char) || !/\p{L}/u.test(b.char)) continue;
      const sameLine = Math.min(a.rect.bottom, b.rect.bottom) - Math.max(a.rect.top, b.rect.top);
      const gap = b.rect.left - a.rect.right;
      if (sameLine > a.rect.height / 2 && gap > -2 && gap < 1) {
        const words = [left, right].map((node) => clean(node.textContent ?? ""));
        report("glued-text", `«${words.join("» + «")}»`, `gap ${gap.toFixed(1)}`);
      }
    }
  }

  /** Every painted text of the box, with what a screen reader is told to skip: the eye reads it all the same. */
  function drawn(box: Element): { text: Text; holder: Element; rect: DOMRect }[] {
    const out: { text: Text; holder: Element; rect: DOMRect }[] = [];
    const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const holder = node.parentElement;
      if (!holder || (node.textContent ?? "").trim() === "" || !visible(holder)) continue;
      if (holder.closest(".ant-tooltip, .ant-popover, .ant-dropdown, svg, canvas, .textLayer")) {
        continue;
      }
      if (holder.closest("details:not([open])") && !holder.closest("summary")) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      for (const rect of range.getClientRects()) {
        if (rect.width > 1 && rect.height > 1) out.push({ text: node as Text, holder, rect });
      }
    }
    return out;
  }

  // 17. tall-cell: a person or a status does not wrap into a tower
  const STATUS_HEAD = /^(статус|виза|состояние|holat|viza|status|visa)/i;
  for (const cell of shown.filter((el): el is HTMLTableCellElement =>
    el.matches("tbody td, tbody th"),
  )) {
    const table = cell.closest(".ant-table") ?? cell.closest("table");
    const header = table?.querySelector("thead tr")?.children[cell.cellIndex];
    const named = cell.matches(".pf-cell-person") || STATUS_HEAD.test(textOf(header));
    if (!named) continue;
    const lines: number[] = [];
    for (const { holder, rect } of drawn(cell)) {
      // initials of the picture are a picture, not a line of the name
      if (holder.closest(".pf-entity__pic, .ant-avatar, [role='img']")) continue;
      const middle = (rect.top + rect.bottom) / 2;
      if (!lines.some((line) => Math.abs(line - middle) < 10)) lines.push(middle);
    }
    if (lines.length > 3) {
      report("tall-cell", `column «${textOf(header)}»`, `${String(lines.length)} lines`);
    }
  }

  // 18. hidden-columns: a wide table scrolls in its own box, and on a phone its first column stays in view
  for (const table of shown.filter((el) => el.matches("table, [role='table'], [role='grid']"))) {
    let box: Element | null = table.parentElement;
    while (box && getComputedStyle(box).overflowX === "visible") box = box.parentElement;
    if (!box || box === document.documentElement || box === document.body) continue;
    if (table.getBoundingClientRect().width <= box.getBoundingClientRect().width + 2) continue;
    const name = clean(table.querySelector("caption")?.textContent ?? "") || place(table);
    const mode = getComputedStyle(box).overflowX;
    if (mode !== "auto" && mode !== "scroll") {
      report("hidden-columns", `table «${name}»`, `overflow-x ${mode}`);
      continue;
    }
    // a band across the table (a group title) is not the column that names the row
    const first = Array.from(table.querySelectorAll("tbody tr, tbody [role='row']")).find(
      (row) => row.children.length > 1,
    )?.firstElementChild;
    if (vw < 600 && first && getComputedStyle(first).position !== "sticky") {
      report("hidden-columns", `table «${name}»`, "the first column scrolls away");
    }
  }

  // 19. word-break: a word of letters is never broken in the middle — lines break between words and at hyphens
  const seen = new Set<Text>();
  for (const { text, holder } of drawn(root)) {
    if (seen.has(text)) continue;
    seen.add(text);
    for (const match of text.data.matchAll(/[^\s\-‐–—/]+/gu)) {
      const word = match[0].replace(/^[«"'([]+|[»"')\].,:;!?…]+$/gu, "");
      // numbers, codes, addresses and file names break where they must
      if (word.length < 4 || !/^\p{L}+$/u.test(word)) continue;
      const start = match.index + match[0].indexOf(word);
      const range = document.createRange();
      range.setStart(text, start);
      range.setEnd(text, start + word.length);
      const tops = [...range.getClientRects()].filter((r) => r.width > 1).map((r) => r.top);
      if (tops.length > 1 && Math.max(...tops) - Math.min(...tops) > 4) {
        report("word-break", `«${word.slice(0, 28)}»`, `in ${describe(holder)}`);
      }
    }
  }

  // 20. chip-at-edge: on a wide screen no status stands half behind the edge of its scrolling box
  if (vw >= 1280) {
    for (const chip of shown.filter((el) => el.matches(".ant-tag, [data-slot='badge']"))) {
      const rect = chip.getBoundingClientRect();
      const part = painted(chip, rect);
      if (part && part.right - part.left < rect.width - 2) {
        report("chip-at-edge", describe(chip), `${(rect.right - part.right).toFixed(0)} hidden`);
      }
    }
  }

  // 21. control-on-table: a button or a field does not touch the table above or below it
  for (const table of shown.filter((el) => el.matches("table"))) {
    const own = table.closest(".pf-dt, .ant-table-wrapper") ?? table;
    const area = painted(table, table.getBoundingClientRect());
    if (!area) continue;
    for (const control of [...fields, ...buttons]) {
      if (own.contains(control) || control.contains(table) || layer(control) !== layer(table)) {
        continue;
      }
      const r = control.getBoundingClientRect();
      if (Math.min(r.right, area.right) - Math.max(r.left, area.left) <= 2) continue;
      const below = r.top - area.bottom;
      const above = area.top - r.bottom;
      const gap = below > -3 ? below : above;
      if (gap > -3 && gap < 7.5) {
        const name = clean(table.querySelector("caption")?.textContent ?? "") || place(table);
        report(
          "control-on-table",
          `${describe(control)} + table «${name}»`,
          `gap ${gap.toFixed(0)}`,
        );
      }
    }
  }

  let path = window.location.pathname;
  try {
    path = decodeURIComponent(path);
  } catch {
    // a malformed address stays as it is
  }
  path = path
    .split("/")
    .map((part) => (/\d/.test(part) ? ":id" : part))
    .join("/");
  const title = overlay?.querySelector(
    ".ant-drawer-title, .ant-modal-title, .ant-modal-confirm-title, h2, h3",
  );
  const heading = overlay
    ? ` [${clean((title as HTMLElement | null)?.innerText ?? "window")}]`
    : "";
  return {
    screen: `${path}${heading}@${String(vw)}`,
    violations: Array.from(found.values()),
    size: shown.length,
  };
}
