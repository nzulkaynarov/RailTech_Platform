import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

/**
 * rc-picker (antd `DatePicker`, `TimePicker`) на каждый новый объект `value` сбрасывает набранное, но ещё не подтверждённое:
 * объект, собранный прямо в разметке, меняется на каждой отрисовке, и любой пришедший ответ запроса молча теряет ввод.
 * Значение даётся по ссылке, которая меняется вместе с самим значением: `useMemo` или состояние.
 */
const SRC = join(import.meta.dirname, "..");
const INLINE = /value=\{[^}\n]*(dayjs\(|toDay\()/;

const sources = readdirSync(SRC, { recursive: true, encoding: "utf8" }).filter(
  (path) => path.endsWith(".tsx") && !path.endsWith(".test.tsx"),
);

describe("значение полей даты и времени", () => {
  it("не собирается прямо в разметке", () => {
    expect(sources.length).toBeGreaterThan(100);
    const found = sources.filter((path) => INLINE.test(readFileSync(join(SRC, path), "utf8")));
    expect(found).toEqual([]);
  });
});
