import type { ReactNode } from "react";

/**
 * Простой markdown статей помощи без `dangerouslySetInnerHTML`: заголовки `##` и `###`, абзацы, списки `-` и `1.`
 * (в том числе вложенные — отступом), **жирный** и `код`. Всё остальное — обычный текст. Заголовки статьи начинаются с `h{level}`: статья внутри страницы
 * под `h1` получает `##` -> `h3` (параметр `headingLevel` задаёт уровень для `##`).
 */
function inline(text: string): ReactNode[] {
  const parts: ReactNode[] = [];
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    const at = match.index;
    if (at > last) parts.push(text.slice(last, at));
    const token = match[0];
    parts.push(
      token.startsWith("**") ? (
        <strong key={at}>{token.slice(2, -2)}</strong>
      ) : (
        <code key={at}>{token.slice(1, -1)}</code>
      ),
    );
    last = at + token.length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

interface ListBlock {
  kind: "ul" | "ol";
  items: ListItem[];
}

interface ListItem {
  text: string;
  children: ListBlock[];
}

type Block =
  | { kind: "h"; level: 2 | 3; text: string }
  | { kind: "p"; text: string }
  | ListBlock;

function blocks(source: string): Block[] {
  const out: Block[] = [];
  let paragraph: string[] = [];
  // Открытые уровни вложенности: отступ маркера и список этого уровня
  let open: { indent: number; list: ListBlock }[] = [];
  const flush = () => {
    if (paragraph.length > 0) out.push({ kind: "p", text: paragraph.join(" ") });
    paragraph = [];
  };
  const addItem = (indent: number, kind: ListBlock["kind"], text: string) => {
    let level = open.at(-1);
    while (level && level.indent > indent) {
      open.pop();
      level = open.at(-1);
    }
    const item: ListItem = { text, children: [] };
    // Тот же уровень, но другой маркер — новый список рядом
    if (level?.indent === indent && level.list.kind !== kind) {
      open.pop();
      level = undefined;
    }
    if (level?.indent === indent) {
      level.list.items.push(item);
      return;
    }
    const list: ListBlock = { kind, items: [item] };
    const parent = open.at(-1)?.list.items.at(-1);
    if (parent) parent.children.push(list);
    else out.push(list);
    open.push({ indent, list });
  };
  for (const raw of source.split("\n")) {
    const line = raw.trimEnd();
    const heading = /^(#{2,3})\s+(.*)$/.exec(line);
    const marker = /^(\s*)(?:([-*])|\d+\.)\s+(.*)$/.exec(line);
    const continued = open.at(-1)?.list.items.at(-1);
    if (line.trim() === "") {
      flush();
    } else if (heading) {
      flush();
      open = [];
      out.push({ kind: "h", level: heading[1] === "##" ? 2 : 3, text: heading[2] ?? "" });
    } else if (marker) {
      flush();
      addItem((marker[1] ?? "").length, marker[2] ? "ul" : "ol", marker[3] ?? "");
    } else if (continued && /^\s/.test(line)) {
      // Строка с отступом под пунктом — продолжение пункта
      continued.text += ` ${line.trim()}`;
    } else {
      open = [];
      paragraph.push(line.trim());
    }
  }
  flush();
  return out;
}

function list(block: ListBlock, key: number): ReactNode {
  const List = block.kind;
  return (
    <List key={key}>
      {block.items.map((item, i) => (
        <li key={i}>
          {inline(item.text)}
          {item.children.map(list)}
        </li>
      ))}
    </List>
  );
}

export function Markdown({
  source,
  headingLevel = 3,
}: {
  source: string;
  headingLevel?: 2 | 3 | 4;
}) {
  return (
    <div className="pf-md">
      {blocks(source).map((block, index) => {
        if (block.kind === "h") {
          const Tag = `h${String(block.level === 2 ? headingLevel : headingLevel + 1)}` as
            "h3" | "h4" | "h5";
          return <Tag key={index}>{inline(block.text)}</Tag>;
        }
        if (block.kind === "p") return <p key={index}>{inline(block.text)}</p>;
        return list(block, index);
      })}
    </div>
  );
}

/** Одна строка без блоков: **жирный** и `код` (пункт «Что нового», W-REL). */
export function InlineMarkdown({ text }: { text: string }) {
  return <>{inline(text)}</>;
}
