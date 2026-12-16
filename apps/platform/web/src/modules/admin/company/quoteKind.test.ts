import { describe, expect, it } from "vitest";

import { htmlToLines, linesToHtml, quoteParams } from "./quoteKind";

describe("текст вида «КП»", () => {
  it("абзацы HTML становятся строками и обратно", () => {
    const html = "<p>Первый</p><p>Второй &amp; третий</p>";
    expect(htmlToLines(html)).toBe("Первый\nВторой & третий");
    expect(linesToHtml("Первый\nВторой & третий")).toBe("<p>Первый</p><p>Второй &amp; третий</p>");
  });

  it("из HTML шаблона в поле попадает только текст, без разметки", () => {
    expect(htmlToLines("<p>a<<script>alert(1)</script>b</p><p>c<br>d&nbsp;e</p>")).toBe(
      "a<alert(1)b\nc\nd e",
    );
    expect(htmlToLines("<p><img src=x onerror=alert(1)>Текст</p>")).toBe("Текст");
  });

  it("разметка из текста экранируется и не попадает в шаблон", () => {
    expect(linesToHtml("<script>alert(1)</script>")).toBe(
      "<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>",
    );
  });

  it("пустые строки пропускаются, подстановки сохраняются как есть", () => {
    expect(linesToHtml("\n  {{seller}} благодарит Вас  \n\n")).toBe(
      "<p>{{seller}} благодарит Вас</p>",
    );
  });

  it("параметры: нет значения — по умолчанию вида", () => {
    expect(quoteParams(undefined)).toEqual({
      show_cover: true,
      print_own_article: false,
      sign_place: false,
    });
    expect(quoteParams({ sign_place: true }).sign_place).toBe(true);
  });
});
