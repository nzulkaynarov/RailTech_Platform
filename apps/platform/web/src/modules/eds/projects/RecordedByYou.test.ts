import { describe, expect, it } from "vitest";

import { actionReason } from "../../../shared/api/actionError";
import { ApiError } from "../../../shared/api/errors";
import i18n from "../../../shared/i18n";

describe("поставка за клиента: уже записано самим сотрудником", () => {
  it("отказ говорит «вы уже записали», а не называет его по имени", () => {
    const details = { reason: "delivery_line_already_accepted", by: "Вера Расчётова", side: "you" };
    const error = new ApiError(409, "CONFLICT", "x", "erp", details);
    const text = actionReason(i18n.getFixedT("ru", "projects"), error, "projects");
    expect(text).toContain("вы уже записали");
    expect(text).not.toContain("Вера");
  });
});
