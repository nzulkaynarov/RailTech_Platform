import { createContext, useContext } from "react";

import type { ProjectCard } from "../../../shared/api/generated/model";
import { actNotSent } from "./model";

/**
 * WAY-OUT: у карточки проекта одна главная кнопка. Владелец — по срочности: своя подпись, открытая претензия клиента,
 * договор, первый не отправленный счёт, акт, поставка. Остальные кнопки тех же действий — обычные. Шаг получает главную
 * кнопку, только если его кнопка есть на экране у этого сотрудника: иначе она переходит к следующему.
 */
export type MainAction = "sign" | "claim" | "contract" | `invoice:${string}` | "act" | "delivery";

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
  if (contractWaits(card)) return "contract";
  const invoice = card.invoices.find((i) => i.can_send && !i.sent_to_client);
  if (invoice) return `invoice:${String(invoice.id)}`;
  if (actWaits(card)) return "act";
  // nothing to mark or accept: the renewal of the contract is the only step left
  const delivers =
    Boolean(card.delivery_mark) || card.delivery_lines.some((l) => l.actions.includes("accept"));
  return !delivers && card.contract?.term?.actions.includes("renew") ? "contract" : "delivery";
}

/** The contract has a step of this viewer: the same actions its blocks offer as primary. */
function contractWaits(card: ProjectCard): boolean {
  const contract = card.contract;
  if (!contract) return card.can_create_contract;
  if (contract.remark) return contract.remark.actions.length > 0;
  const may = (action: (typeof contract.actions)[number]) => contract.actions.includes(action);
  // ДОК-10: the template block offers its own two primary steps
  const template = contract.template?.actions ?? [];
  if (template.includes("sign_ours") || template.includes("decide_deviation")) return true;
  // a stalled signature of this viewer: the panel keeps its status step plain
  if (card.awaiting?.signing_approval_id) return false;
  if (contract.status === "project")
    return may(contract.sent_to_client ? "client_agreed" : "send_to_client");
  return contract.status === "rejected" && may("revise");
}

function actWaits(card: ProjectCard): boolean {
  const act = card.act;
  // `act_blocker` is per viewer: `forbidden` for those who do not issue acts
  if (!act) return card.act_blocker === null;
  if (act.can_send && !act.sent_to_client) return true;
  if (act.actions.includes("reissue")) return true;
  // until the act is sent its panel keeps the plain buttons
  return (
    !actNotSent(act) &&
    (["attach_scan", "mark_accepted"] as const).some((a) => act.actions.includes(a))
  );
}
