import { act, fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { readLetters, writeLetters } from "../../../mocks/fixtures/letters";
import type { LetterInstruction } from "../../../shared/api/generated/model";
import { renderAt, setupLetterTests, signIn } from "../../../test/lettersKit";

setupLetterTests();

const executor = { id: "u-demo-universal", name: "Демо Широков", initials: "ДШ" };

/** Две карточки с поручением одному исполнителю: ВХ-108/26 и её копия под другим номером. */
function twoTasks(): void {
  const source = readLetters().find((letter) => letter.number === "ВХ-108/26");
  if (!source) throw new Error("fixture");
  const instruction: LetterInstruction = {
    id: "i-1",
    kind: "execute",
    role: "responsible",
    person: executor,
    due: "2030-01-10",
    text: "Подготовить пояснения по НДС",
    status: "in_work",
    overdue: false,
    report: null,
    files: [],
    outgoing: null,
    handed_to: null,
    executed_at: null,
    extensions: [],
  };
  const task = { ...source, status: "in_execution" as const, instructions: [instruction] };
  writeLetters([
    ...readLetters().filter((letter) => letter.number !== "ВХ-108/26"),
    task,
    { ...task, id: "900900", number: "ВХ-900/26" },
  ]);
}

describe("Поручение: набранное остаётся у своего письма", () => {
  it("отчёт и причина переноса не переходят в соседнее поручение", async () => {
    twoTasks();
    signIn("universal@demo.example");
    const path = (number: string) => `/eds/tasks/${encodeURIComponent(number)}`;
    const { router } = renderAt(path("ВХ-900/26"));
    const open = async (number: string) => {
      await act(() => router.navigate(path(number)));
      await screen.findByRole("heading", { level: 1, name: `Поручение по письму ${number}` });
      const done = await screen.findByRole("form", { name: "Отметить исполнение" });
      const extend = await screen.findByRole("form", {
        name: "Не успеваете? Запросите перенос",
      });
      return {
        report: within(done).getByLabelText("Отчёт"),
        reason: within(extend).getByLabelText("Причина"),
      };
    };
    await open("ВХ-900/26");
    const first = await open("ВХ-108/26");
    fireEvent.change(first.report, { target: { value: "Пояснения направлены в инспекцию." } });
    fireEvent.change(first.reason, { target: { value: "Ждём выписку банка" } });
    const second = await open("ВХ-900/26");
    expect(second.report).toHaveValue("");
    expect(second.reason).toHaveValue("");
  });
});
