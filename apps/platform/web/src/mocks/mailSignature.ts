import { HttpResponse, http } from "msw";

import type {
  SignatureChoiceIn,
  SignatureOption,
  SignaturePreview,
  SignatureRevealIn,
  SignatureSet,
} from "../shared/api/generated/model";
import { readMessages } from "./fixtures/messages";

/**
 * Моки строки «Подпись» (SIG-3): какой набор получит письмо и строки обоих наборов. Настоящие правило и сборка подписи —
 * в CRM; здесь только два образца и то, что выбор запоминается за адресом (в `localStorage`, переживает перезагрузку).
 */
const KEY = "rt-pf-mock-mail-signature";

const OPTIONS: SignatureOption[] = [
  {
    signature_set: "company",
    name: "Тимур Исмаилов",
    lines: ["Менеджер · RailTech", "+998 71 200-00-00 · sales@railtech.example"],
    hidden: false,
  },
  {
    signature_set: "direct",
    name: "Тимур Исмаилов",
    lines: ["Менеджер · RailTech", "+998 90 000-00-00 · timur@railtech.example"],
    hidden: false,
  },
];

function chosen(): Record<string, SignatureSet> {
  try {
    return JSON.parse(window.localStorage.getItem(KEY) ?? "{}") as Record<string, SignatureSet>;
  } catch {
    return {};
  }
}

function preview(
  to: readonly string[],
  byRule: SignatureSet,
  options: SignatureOption[] = OPTIONS,
): HttpResponse<SignaturePreview> {
  const saved = chosen();
  const byAddress = to.map((address) => ({
    address: address.toLowerCase(),
    selected: saved[address.toLowerCase()] ?? byRule,
  }));
  const sets = new Set(byAddress.map((recipient) => recipient.selected));
  return HttpResponse.json({
    selected: sets.size > 1 ? null : ([...sets][0] ?? byRule),
    by_rule: byRule,
    by_address: byAddress,
    options,
  });
}

/** Окно «Отправка»: прямой контакт исполнителя — чужой, его строки открывает только выбор. */
const CLOSED: SignatureOption[] = OPTIONS.map((option) =>
  option.signature_set === "direct" ? { ...option, lines: [], hidden: true } : option,
);

export const mailSignatureHandlers = [
  // Ответ лиду: выбор ищется по почте лида, как в CRM
  http.get("*/api/v1/crm/messages/:lead/signature", ({ params }) => {
    const row = readMessages().leads.find((r) => r.item.lead === String(params["lead"]));
    const email = row?.card.contacts.email;
    return preview(email ? [email] : [], "company");
  }),
  http.get("*/api/v1/inbound-mail/:id/signature", ({ request }) => {
    const to = new URL(request.url).searchParams.get("to");
    return preview(to ? [to] : [], "direct");
  }),
  http.get("*/api/v1/mail-signature", ({ request }) => {
    const asked = new URL(request.url).searchParams;
    return preview(asked.getAll("to"), "direct", asked.has("executor_id") ? CLOSED : OPTIONS);
  }),
  http.post("*/api/v1/mail-signature/reveal", async ({ request }) => {
    const body = (await request.json()) as SignatureRevealIn;
    return preview(body.to, "direct");
  }),
  http.put("*/api/v1/mail-signature", async ({ request }) => {
    const body = (await request.json()) as SignatureChoiceIn;
    // как сервер: без ссылки, о чём письмо, или с адресом в ней переключение не принимается
    const about = body.about?.id ?? "";
    if (!about || about.length > 64 || about.includes("@")) {
      return HttpResponse.json(
        { code: "VALIDATION_ERROR", message: "Проверьте поля запроса.", source: "crm" },
        { status: 422 },
      );
    }
    const saved = chosen();
    for (const address of body.to) saved[address.toLowerCase()] = body.signature_set;
    window.localStorage.setItem(KEY, JSON.stringify(saved));
    return new HttpResponse(null, { status: 204 });
  }),
];
