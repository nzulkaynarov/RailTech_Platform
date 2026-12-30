import { HttpResponse, http } from "msw";

import type {
  SignatureChoiceIn,
  SignatureOption,
  SignaturePreview,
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
  },
  {
    signature_set: "direct",
    name: "Тимур Исмаилов",
    lines: ["Менеджер · RailTech", "+998 90 000-00-00 · timur@railtech.example"],
  },
];

function chosen(): Record<string, SignatureSet> {
  try {
    return JSON.parse(window.localStorage.getItem(KEY) ?? "{}") as Record<string, SignatureSet>;
  } catch {
    return {};
  }
}

function preview(to: readonly string[], byRule: SignatureSet): HttpResponse<SignaturePreview> {
  const saved = chosen();
  const remembered = to.map((address) => saved[address.toLowerCase()]).find(Boolean);
  return HttpResponse.json({
    selected: remembered ?? byRule,
    by_rule: byRule,
    options: OPTIONS,
  });
}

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
  http.get("*/api/v1/mail-signature", ({ request }) =>
    preview(new URL(request.url).searchParams.getAll("to"), "direct"),
  ),
  http.put("*/api/v1/mail-signature", async ({ request }) => {
    const body = (await request.json()) as SignatureChoiceIn;
    const saved = chosen();
    for (const address of body.to) saved[address.toLowerCase()] = body.signature_set;
    window.localStorage.setItem(KEY, JSON.stringify(saved));
    return new HttpResponse(null, { status: 204 });
  }),
];
