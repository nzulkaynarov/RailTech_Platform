import { Flex } from "antd";
import { useId } from "react";
import { useTranslation } from "react-i18next";

import type { ProjectCard } from "../../../shared/api/generated/model";
import type { RefusalPerson } from "../../../shared/api/errors";
import { doersSentence } from "../../../features/capabilities/holders";
import { RefButton } from "../../../features/capabilities/RefLink";
import { DisabledReason } from "../../../shared/ui/DisabledReason";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { canSee } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { invoiceCardPath } from "../../objectLinks";
import { useClaimSettle, useDeliveryAccept } from "./ClientRecord";
import { useDeliveryMarks } from "./DeliveryMarks";
import { partlyShipped } from "./model";
import { names, people } from "./people";

/**
 * Следующий шаг поставки — одна строка наверху «Исполнения» для всей лестницы (WAY-3, SHIP-NEXT-1): что сделать, кнопка
 * или ссылка тому, кто это может, остальным — кого ждём. Шаг считает ERP (`delivery_wait`, `delivery_mark`), имена — по
 * праву шага; у отгруженного проекта `who_can.mark_delivery` называет того, кто отгрузил.
 */
export function NextStep({ card, objectId }: { card: ProjectCard; objectId: string }) {
  const marks = useDeliveryMarks(objectId, card);
  // открытая претензия видна и по действию строки: у снова отгруженного проекта `delivery_closing` пуст
  const claim =
    card.delivery_closing === "claim" ||
    card.delivery_lines.some((line) => line.actions.includes("settle"));
  const accept = useDeliveryAccept(objectId, card.delivery_lines, !claim);
  const settle = useClaimSettle(objectId, card.delivery_lines);
  // окна стоят после шага, на одном месте: смена шага после отказа 409 их не закрывает
  return (
    <>
      <Step card={card} marks={marks.buttons} accept={accept.button} settle={settle.button} />
      {marks.dialog}
      {accept.dialog}
      {settle.dialog}
    </>
  );
}

function Step({
  card,
  marks,
  accept,
  settle,
}: {
  card: ProjectCard;
  marks: React.ReactNode;
  accept: React.ReactNode;
  settle: React.ReactNode;
}) {
  const wait = card.delivery_wait ?? null;
  const closing = card.delivery_closing ?? null;
  if (closing !== null) {
    return (
      <DeliveredStep card={card} closing={closing} marks={marks} accept={accept} settle={settle} />
    );
  }
  if (wait === null) {
    // ждать нечего: кнопки, которые сервер всё ещё даёт, остаются, следующий шаг не называется
    if (!accept && !marks) return null;
    return (
      <Flex
        vertical
        gap="small"
        align="flex-start"
        data-testid="project-next-step"
        className="pf-fp-quiet"
      >
        {marks}
        {accept}
      </Flex>
    );
  }
  if (card.delivery_needs_contract) return <ContractStep card={card} />;
  if (wait === "mark") return <MarkStep card={card}>{marks}</MarkStep>;
  return <WaitStep card={card} wait={wait} />;
}

/**
 * Товар у клиента: следующий шаг — его приёмка, а при замечании — закрытие претензии. Строка стоит у всех; кто записывает
 * решение клиента, называется тому, у кого такого права нет.
 */
function DeliveredStep({
  card,
  closing,
  marks,
  accept,
  settle,
}: {
  card: ProjectCard;
  closing: NonNullable<ProjectCard["delivery_closing"]>;
  marks: React.ReactNode;
  accept: React.ReactNode;
  settle: React.ReactNode;
}) {
  const { t } = useTranslation("projects");
  const claim = closing === "claim";
  // several claims are closed each at its own line: the text must not promise one button up here
  const several = card.delivery_lines.filter((line) => line.status === "disputed").length > 1;
  const recorders = card.can_mark_delivery ? [] : people(card.who_can.mark_delivery);
  return (
    <Flex
      vertical
      gap="small"
      align="flex-start"
      data-testid="project-next-step"
      className="pf-fp-quiet"
    >
      <div>
        {t(
          claim
            ? several
              ? "card.execution.next.claims"
              : "card.execution.next.claim"
            : "card.execution.next.accept",
        )}
      </div>
      {marks}
      {/* CLAIM-LATE-3: the claim first, acceptance of the other lines beside it — one row */}
      <Flex wrap gap="small">
        {settle}
        {accept}
      </Flex>
      <p className="pf-hint" data-testid="project-waits-client">
        {t("card.execution.next.waiting", {
          names: t(claim ? "card.execution.next.ourSide" : "card.execution.next.client"),
        })}
        {recorders.length > 0
          ? `. ${doersSentence(t, recorders, claim ? "card.execution.next.settledBy" : "card.execution.next.recordedBy")}`
          : ""}
      </p>
    </Flex>
  );
}

/** Отгружать и отмечать поставку рано: договор не подписан. Договор — строкой ниже, подписывает тот, у кого право. */
function ContractStep({ card }: { card: ProjectCard }) {
  const { t } = useTranslation("projects");
  const id = useId();
  const contract = card.contract;
  const own =
    (contract?.actions.includes("mark_signed") ?? false) ||
    (contract?.original_actions?.includes("record_original") ?? false);
  return (
    <Flex
      vertical
      gap="small"
      align="flex-start"
      data-testid="project-next-step"
      className="pf-fp-quiet"
    >
      <Flex wrap gap="small" align="center" data-testid="project-delivery-wait">
        <DisabledReason id={id}>
          {[
            partlyShipped(card) ? t("card.execution.wait.partly") : "",
            t("card.execution.wait.contract"),
            own
              ? ""
              : doersSentence(t, people(card.who_can.mark_signed), "card.execution.wait.signedBy"),
          ]
            .filter(Boolean)
            .join(" ")}
        </DisabledReason>
        {contract ? (
          <LinkButton size="small" to={`?focus=contract:${String(contract.id)}`}>
            {t("card.execution.wait.toContract")}
          </LinkButton>
        ) : null}
      </Flex>
    </Flex>
  );
}

function MarkStep({ card, children }: { card: ProjectCard; children: React.ReactNode }) {
  const { t } = useTranslation("projects");
  const holders = card.can_mark_delivery ? [] : (card.who_can.mark_delivery ?? []);
  return (
    <Flex
      vertical
      gap="small"
      align="flex-start"
      data-testid="project-next-step"
      className="pf-fp-quiet"
    >
      <div>{t(`card.execution.next.${card.delivery_mark ?? "mark"}`)}</div>
      {children}
      {holders.length > 0 ? (
        <p className="pf-hint" data-testid="project-marks-by">
          {t("card.execution.next.waiting", {
            names: names(holders, (n) => t("card.execution.marksByMore", { n })),
          })}
        </p>
      ) : null}
    </Flex>
  );
}

/**
 * WAY-3 (WAY-OUT): почему «Доставлено» здесь нет и что должно случиться раньше. Ссылка на действие стоит только у того,
 * кто его может; SUPPLY-STUCK (F5): у сотрудника без права на отметки — строка с именами по праву склада.
 */
function WaitStep({
  card,
  wait,
}: {
  card: ProjectCard;
  wait: NonNullable<ProjectCard["delivery_wait"]>;
}) {
  const { t } = useTranslation("projects");
  const id = useId();
  const { me } = useAuth();
  const partly = partlyShipped(card);
  // Блок «Не хватает» уже называет, кто заказывает, и даёт кнопку заказа: на этом шаге они не повторяются
  const named = wait === "order" && (card.missing_items ?? []).length > 0;
  const holders = card.can_mark_delivery ? [] : (card.who_can.mark_delivery ?? []);
  let who: readonly RefusalPerson[] = [];
  if (!card.delivery_can_act && !named && wait !== "shipment" && wait !== "invoice") {
    who = people(card.who_can.supply);
  }
  const invoicers =
    !card.delivery_can_act && wait === "invoice"
      ? ` ${doersSentence(t, people(card.who_can.create_invoice), "card.execution.wait.invoicedBy")}`
      : "";
  const link =
    named || !card.delivery_can_act
      ? null
      : stepLink(card, wait, canSee(me, { resource: "eds.payments" }));
  const order = card.delivery_order ?? "";
  let text = t(`card.execution.wait.${wait}`, { number: order });
  if (partly) {
    text =
      wait === "shipment"
        ? t("card.execution.wait.shipmentRest")
        : `${t("card.execution.wait.partly")} ${text}`;
  }
  return (
    <Flex
      vertical
      gap="small"
      align="flex-start"
      data-testid="project-next-step"
      className="pf-fp-quiet"
    >
      <Flex wrap gap="small" align="center" data-testid="project-delivery-wait">
        <DisabledReason id={id} who={who}>
          {`${text}${invoicers}`}
        </DisabledReason>
        {link ? (
          <RefButton path={link.to}>
            {t(`card.execution.wait.${link.label}`, { number: link.number ?? order })}
          </RefButton>
        ) : null}
      </Flex>
      {holders.length > 0 ? (
        <p className="pf-hint" data-testid="project-marks-by">
          {t(wait === "shipment" ? "card.execution.shipsBy" : "card.execution.marksBy", {
            names: names(holders, (n) => t("card.execution.marksByMore", { n })),
          })}
        </p>
      ) : null}
    </Flex>
  );
}

/** Где делается шаг; у «выставить счёт» без черновика действие уже на самой карточке. */
function stepLink(
  card: ProjectCard,
  wait: NonNullable<ProjectCard["delivery_wait"]>,
  payments: boolean,
): { to: string; label: string; number?: string } | null {
  const number = encodeURIComponent(card.number);
  switch (wait) {
    case "invoice": {
      // черновик счёта этого проекта выставляют на его карточке в «Финансах»
      const draft = card.invoices.find((invoice) => invoice.status === "to_issue");
      return draft && payments
        ? { to: invoiceCardPath(draft.id), label: "toDraftInvoice", number: draft.number }
        : null;
    }
    case "reserve":
      return {
        to: `/erp/calc/${encodeURIComponent(card.request_number || card.number)}`,
        label: "toReserve",
      };
    case "order":
      return { to: `/erp/stock/new?mode=shortage&request=${number}`, label: "toOrder" };
    case "send_order":
    case "confirm":
    case "receipt":
      return card.delivery_order
        ? {
            to: `/erp/stock/${encodeURIComponent(card.delivery_order)}`,
            label: "toOrderCard",
          }
        : null;
    case "shipment":
      return { to: `/erp/stock?view=shipments&request=${number}`, label: "toShipments" };
    default:
      return null;
  }
}
