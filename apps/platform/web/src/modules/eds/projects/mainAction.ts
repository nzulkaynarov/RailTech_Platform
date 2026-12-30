import { createContext, useContext } from "react";

import type { ProjectCard } from "../../../shared/api/generated/model";
import { actNotSent } from "./model";

/**
 * WAY-OUT: у карточки проекта одна главная кнопка — та, что у этого сотрудника есть и нажимается сейчас. Выбор весь здесь:
 * блоки только спрашивают, их ли это кнопка. По срочности: своя подпись, открытая претензия клиента, договор, первый не
 * отправленный счёт, акт, поставка; продление договора — когда в поставке отмечать и принимать нечего.
 */
export type ContractButton =
  "remark" | "create" | "status" | "terms" | "decide_deviation" | "sign_ours" | "renew";
export type MainAction =
  "sign" | "claim" | `contract:${ContractButton}` | `invoice:${string}` | "act" | "delivery";

export const MainActionContext = createContext<MainAction | null>(null);

/** Outside a project card (a block on its own) every button keeps its own primary. */
export function useIsMain(): (owner: MainAction) => boolean {
  const main = useContext(MainActionContext);
  return (owner) => main === null || main === owner;
}

export function claimOpen(card: ProjectCard): boolean {
  return (
    card.delivery_closing === "claim" || card.delivery_lines.some((l) => l.status === "disputed")
  );
}

export function mainActionOf(card: ProjectCard, signing: boolean): MainAction {
  if (signing) return "sign";
  if (card.delivery_lines.some((l) => l.actions.includes("settle"))) return "claim";
  const contract = contractButton(card);
  if (contract) return `contract:${contract}`;
  const invoice = card.invoices.find((i) => i.can_send && !i.sent_to_client);
  if (invoice) return `invoice:${String(invoice.id)}`;
  if (actWaits(card)) return "act";
  if (!delivers(card) && card.contract?.term?.actions.includes("renew")) return "contract:renew";
  return "delivery";
}

/** The one contract button of this viewer that moves the deal on. */
function contractButton(card: ProjectCard): ContractButton | null {
  const contract = card.contract;
  if (!contract) return card.can_create_contract ? "create" : null;
  if (contract.remark) return contract.remark.actions.length > 0 ? "remark" : null;
  const may = (action: (typeof contract.actions)[number]) => contract.actions.includes(action);
  if (contract.signing_refusal === "AGREED_EDITION_OUTSIDE" && may("revise")) return "status";
  // the client's accepted change is not in the text yet: writing it comes before sending the draft again
  const asks = [...(contract.extra_terms?.actions ?? []), ...(contract.template?.actions ?? [])];
  if (contract.extra_terms?.needed && contract.extra_terms.allowed) {
    if (asks.includes("request_deviation")) return "terms";
  }
  // a stalled signature of this viewer keeps the status step plain
  if (!card.awaiting?.signing_approval_id) {
    // sending is the next step of the deal: it goes before «sign for the company» when both are offered
    if (
      contract.status === "project" &&
      may(contract.sent_to_client ? "client_agreed" : "send_to_client")
    )
      return "status";
    if (contract.status === "rejected" && may("revise")) return "status";
  }
  // ДОК-10: the template block has two steps of its own
  const template = contract.template?.actions ?? [];
  const terms = contract.extra_terms?.actions ?? [];
  if (template.includes("decide_deviation") || terms.includes("decide_deviation"))
    return "decide_deviation";
  return template.includes("sign_ours") ? "sign_ours" : null;
}

/** The act's button of this viewer. «Прикрепить скан» can be pressed only once a file is chosen. */
export function actButton(
  card: ProjectCard,
  fileChosen: boolean,
): "send" | "reissue" | "scan" | "accepted" | null {
  const act = card.act;
  if (!act) return null;
  if (act.can_send && !act.sent_to_client) return "send";
  if (act.actions.includes("reissue")) return "reissue";
  // until the act is sent its panel keeps the plain buttons
  if (actNotSent(act)) return null;
  if (fileChosen && act.actions.includes("attach_scan")) return "scan";
  return act.actions.includes("mark_accepted") ? "accepted" : null;
}

function actWaits(card: ProjectCard): boolean {
  // `act_blocker` is per viewer: `forbidden` for those who do not issue acts
  return card.act ? actButton(card, false) !== null : card.act_blocker === null;
}

/**
 * Has this viewer a delivery button to press? `delivery_mark` alone is the deal's next mark, not the viewer's; the marks
 * and «Клиент принял» stand only in some steps of `NextStep`.
 */
function delivers(card: ProjectCard): boolean {
  const closing = (card.delivery_closing ?? null) !== null;
  const wait = card.delivery_wait ?? null;
  const marksShown = closing || wait === null || (wait === "mark" && !card.delivery_needs_contract);
  const mark = card.delivery_mark;
  if (marksShown && mark && card.fulfillment?.actions.includes(mark)) return true;
  return (
    (closing || wait === null) && card.delivery_lines.some((l) => l.actions.includes("accept"))
  );
}
