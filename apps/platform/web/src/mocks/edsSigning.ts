import { HttpResponse, http } from "msw";

import type { QueueItem, SigningApprovalRow, SigningDocument } from "../shared/api/generated/model";
import { QUEUE, allows } from "../app/rbac.generated";
import type { MockRole } from "./fixtures/roles";
import { closeMockNotifications } from "./bellClosed";
import { readSession } from "./mockSession";

/**
 * Подпись договора, счёта и акта (SIGN-4; BFF `GET /eds/signing-approvals`, СЦ-9: те же шаги — строки «Моих задач»
 * `sign_document`): демо-подписанту — директору — ждут договор и счёт. Подписал или отказал — шаг ушёл из списка и из
 * очереди. Состояние живёт в памяти страницы, как у соседних моков.
 */
const SIGNER = "u-demo-director";

interface Step extends SigningApprovalRow {
  signer: string;
  /** Project number and the text of the demo PDF; the seed steps share the defaults */
  deal_number?: string;
  lines?: string[];
}

const SEED: Step[] = [
  {
    id: "d1a00000-0000-4000-8000-000000000001",
    signer: SIGNER,
    kind: "contract",
    action: "sign",
    step: "Подписать",
    number: "CT-2026-014",
    title: "Договор поставки · ООО «Демо-Трейд»",
    amount: "125000000.00",
    currency: "UZS",
    created_at: "2026-11-20T09:30:00Z",
  },
  {
    id: "d1a00000-0000-4000-8000-000000000002",
    signer: SIGNER,
    kind: "invoice",
    action: "sign",
    step: "Подписать",
    number: "INV-2026-031",
    title: "Счёт на предоплату · ООО «Демо-Трейд»",
    amount: "37500000.00",
    currency: "UZS",
    created_at: "2026-11-20T11:10:00Z",
  },
  {
    // Виза: строки очереди для неё нет (`signingQueueItems` берёт только подпись), окно открывается по адресу
    id: "d1a00000-0000-4000-8000-000000000003",
    signer: "u-demo-accountant",
    kind: "contract",
    action: "visa",
    step: "Виза: финансы",
    number: "CT-2026-015",
    title: "Договор поставки · ООО «Демо-Трейд»",
    amount: "84000000.00",
    currency: "UZS",
    created_at: "2026-11-20T12:00:00Z",
  },
];

/**
 * A stalled or barred signature outlives a reload: «Задачи» are read by a fresh page (SIGN-DEPUTY-2, -3). Only the fact
 * is stored, the step itself is this fixed demo one — no person's data goes to the browser storage.
 */
const STALLED_KEY = "rt-pf-mock-stalled-signing";

/** The mock session's ids are strings, the contract's are numbers (`String(id)` is compared). */
const mockId = (id: string) => id as unknown as number;

const STALLED: Step = {
  id: "d2a00000-0000-4000-8000-000000000001",
  signer: SIGNER,
  kind: "contract",
  action: "sign",
  step: "Подписать",
  number: "CT-2026-111",
  title: "Договор поставки · ООО «Демо-Трейд»",
  amount: "38000000.00",
  currency: "UZS",
  created_at: "2026-11-20T12:00:00Z",
  block: {
    signer: { id: mockId(SIGNER), name: "Демо Директоров" },
    deputy: { id: mockId("u-demo-supply"), name: "Демо Снабженцев" },
    until: "2026-12-31",
    cause: "no_authority",
    grant_by: [{ id: 9, name: "Демо Хранителев" }],
  },
};

/** SIGN-DEPUTY-3: the signer put the visa of the replaced accountant and may only refuse. */
const BARRED: Step = {
  ...STALLED,
  block: null,
  signature_bar: {
    signer: { id: mockId(SIGNER), name: "Демо Директоров" },
    visas_for: [{ id: mockId("u-demo-accountant"), name: "Демо Бухгалтеров" }],
    own_visa_by: [{ id: mockId("u-demo-accountant"), name: "Демо Бухгалтеров" }],
    other_signers: [],
    end_replacement_by: [],
    grant_by: [{ id: 9, name: "Демо Хранителев" }],
  },
};

function seed(): Step[] {
  const kept = window.localStorage.getItem(STALLED_KEY);
  const extra = kept === null ? [] : [kept === "bar" ? BARRED : STALLED];
  return [...SEED, ...extra].map((s) => ({ ...s }));
}

let steps: Step[] = seed();

export function resetEdsSigningMock(): void {
  window.localStorage.removeItem(STALLED_KEY);
  steps = seed();
}

/** A step of one project's contract for the signed-in employee (the card scenarios of SIGN-NEXT-1). */
export function addMockSigningStep(step: Omit<Step, "signer">): void {
  const signer = readSession()?.userId ?? SIGNER;
  steps = [...steps.filter((s) => s.id !== step.id), { ...step, signer }];
  if (step.block) window.localStorage.setItem(STALLED_KEY, "1");
  if (step.signature_bar) window.localStorage.setItem(STALLED_KEY, "bar");
}

/** SIGN-DEPUTY-3: to the replaced signer himself there is nothing to say, he signs as usual (as EDS does). */
function blockFor(step: Step): Step["block"] {
  const block = step.block ?? null;
  return block && String(block.signer.id) === readSession()?.userId ? null : block;
}

const NOUN = { quote: "КП", contract: "договор", invoice: "счёт", act: "акт" } as const;
const NBSP = " ";

function mine(): Step[] {
  const userId = readSession()?.userId;
  return steps.filter(
    // SIGN-DEPUTY-2: a stalled signature is seen by the deputy too, though he cannot sign it
    (s) => s.signer === userId || String(s.block?.deputy.id) === userId,
  );
}

function money(amount: string, currency: string | null): string {
  const value = Number(amount);
  const shown = (Number.isInteger(value) ? String(value) : value.toFixed(2))
    .replace(".", ",")
    .replace(/\B(?=(\d{3})+(?!\d))/g, NBSP);
  return `${shown}${NBSP}${!currency || currency === "UZS" ? "сум" : currency}`;
}

/** Строки «Моих задач» `sign_document` по шагам подписи текущего сотрудника (виза — не подпись). */
export function signingQueueItems(view: readonly MockRole[]): QueueItem[] {
  const need = QUEUE["sign_document"];
  const role = view.find((r) => allows(r.access, need.resource, need.level));
  // SIGN-DEPUTY-2: the deputy sees a stalled signature whatever signing rights he has
  if (!role && !mine().some((s) => s.block)) return [];
  const roleId = (role ?? view[0])?.id ?? "";
  return mine()
    .filter((s) => s.action === "sign")
    .map((s) => {
      const noun = NOUN[s.kind].replace(/^./, (c) => c.toUpperCase());
      const block = blockFor(s);
      // SIGN-DEPUTY-3: a signer who endorsed it for another may only refuse
      const bar = s.signature_bar ?? null;
      const stalled = bar
        ? {
            title: `${noun} ${s.number}: вам подписать нельзя`,
            reason: `вы поставили визу за ${bar.visas_for.map((p) => p.name).join(", ")}: подписать не можете`,
          }
        : block
          ? {
              title: `${noun} ${s.number}: подписывает только ${block.signer.name}`,
              reason: `${block.signer.name} отсутствует`,
            }
          : null;
      return {
        id: `sign_document:${s.id}`,
        role_id: roleId,
        kind: "sign_document" as const,
        title: stalled?.title ?? `Подписать ${NOUN[s.kind]} ${s.number}`,
        ...(stalled ? { action_label: "Открыть", blocked: true, reason: stalled.reason } : {}),
        subtitle: [s.title, s.amount ? money(s.amount, s.currency) : null]
          .filter(Boolean)
          .join(" · "),
        due_label: "later" as const,
        object: {
          kind: s.kind,
          number: s.number,
          title: s.title,
          path: `/dashboard/queue?signing=${s.id}`,
        },
      };
    });
}

/** Demo PDF of the document itself: one page with real text, so the viewer has something to draw. */
function demoPdf(lines: readonly string[]): ArrayBuffer {
  const text = lines.map((line, i) => `BT /F1 14 Tf 60 ${String(760 - i * 28)} Td (${line}) Tj ET`);
  const stream = text.join("\n");
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
    `<< /Length ${String(stream.length)} >>\nstream\n${stream}\nendstream`,
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
  ];
  let body = "%PDF-1.4\n";
  const offsets = objects.map((object, i) => {
    const at = body.length;
    body += `${String(i + 1)} 0 obj\n${object}\nendobj\n`;
    return at;
  });
  const xref = body.length;
  body += `xref\n0 ${String(objects.length + 1)}\n0000000000 65535 f \n`;
  body += offsets.map((at) => `${String(at).padStart(10, "0")} 00000 n \n`).join("");
  body += `trailer\n<< /Size ${String(objects.length + 1)} /Root 1 0 R >>\nstartxref\n${String(xref)}\n%%EOF\n`;
  return new TextEncoder().encode(body).buffer;
}

export const edsSigningHandlers = [
  http.get("*/eds/signing-approvals/:id/document", ({ params }) => {
    const step = mine().find((s) => s.id === params["id"]);
    if (!step) return HttpResponse.json({ code: "NOT_FOUND" }, { status: 404 });
    const card: SigningDocument = {
      kind: step.kind,
      number: step.number,
      client_name: "ООО «Демо-Трейд»",
      deal_number: step.deal_number ?? "ПР-2026/014",
      // OUT-A2: у договора, согласованного клиентом, наша подпись ставит отметку в Кабинете
      client_receives:
        step.kind === "contract"
          ? {
              code: "contract_your_signature",
              title: `Договор ${step.number} ждёт вашей подписи`,
              attachment_pdf: false,
              recipients: [
                { name: "Азамат Тестов", address: "azamat@client.example", channels: ["cabinet"] },
              ],
              reaches_nobody: false,
            }
          : null,
    };
    return HttpResponse.json(card);
  }),
  http.get("*/eds/signing-approvals/:id/file", ({ params }) => {
    const step = mine().find((s) => s.id === params["id"]);
    if (!step) return HttpResponse.json({ code: "NOT_FOUND" }, { status: 404 });
    const lines = step.lines ?? [`Demo document ${step.number}`, "Demo Trade LLC"];
    return new HttpResponse(demoPdf(lines), {
      headers: { "content-type": "application/pdf" },
    });
  }),
  http.get("*/eds/signing-approvals", () => {
    if (!readSession()) {
      return HttpResponse.json(
        { code: "SESSION_EXPIRED", message: "Сессия истекла", source: "bff" },
        { status: 401 },
      );
    }
    return HttpResponse.json({
      items: mine().map((step) => {
        const row: SigningApprovalRow = {
          id: step.id,
          kind: step.kind,
          action: step.action,
          step: step.step,
          number: step.number,
          title: step.title,
          amount: step.amount,
          currency: step.currency,
          created_at: step.created_at,
          block: blockFor(step),
          signature_bar: step.signature_bar ?? null,
          held_by: step.held_by ?? null,
          visa_bars_signature: step.visa_bars_signature ?? false,
        };
        return row;
      }),
    });
  }),
  http.post("*/eds/signing-approvals/:id/decision", ({ params }) => {
    for (const s of steps) if (s.id === params["id"]) closeMockNotifications(s.number);
    steps = steps.filter((s) => s.id !== params["id"]);
    return new HttpResponse(null, { status: 204 });
  }),
];
