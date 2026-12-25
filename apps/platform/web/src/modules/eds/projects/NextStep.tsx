import { Flex } from "antd";
import { useId } from "react";
import { useTranslation } from "react-i18next";

import type { ProjectCard } from "../../../shared/api/generated/model";
import type { RefusalPerson } from "../../../shared/api/errors";
import { doersSentence } from "../../../features/capabilities/holders";
import { DisabledReason } from "../../../shared/ui/DisabledReason";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { INVOICES_TO_ISSUE_PATH } from "../../objectLinks";
import { useDeliveryAccept } from "./ClientRecord";
import { useDeliveryMarks } from "./DeliveryMarks";
import { names, people } from "./people";

/**
 * Следующий шаг поставки — одна строка наверху «Исполнения» для всей лестницы (WAY-3, SHIP-NEXT-1): что сделать, кнопка
 * или ссылка тому, кто это может, остальным — кого ждём. Шаг считает ERP (`delivery_wait`, `delivery_mark`), имена — по
 * праву шага; у отгруженного проекта `who_can.mark_delivery` называет того, кто отгрузил.
 */
export function NextStep({ card, objectId }: { card: ProjectCard; objectId: string }) {
  const marks = useDeliveryMarks(objectId, card);
  const accept = useDeliveryAccept(objectId, card.delivery_lines);
  // окна стоят после шага, на одном месте: смена шага после отказа 409 их не закрывает
  return (
    <>
      <Step card={card} marks={marks.buttons} accept={accept.button} />
      {marks.dialog}
      {accept.dialog}
    </>
  );
}

function Step({
  card,
  marks,
  accept,
}: {
  card: ProjectCard;
  marks: React.ReactNode;
  accept: React.ReactNode;
}) {
  const { t } = useTranslation("projects");
  const wait = card.delivery_wait ?? null;
  if (wait === null) {
    // проект закрыт или доставлен: остаётся приёмка клиентом; отметки, которые сервер всё ещё даёт, не прячем
    if (!accept && !marks) return null;
    return (
      <Flex
        vertical
        gap="small"
        align="flex-start"
        data-testid="project-next-step"
        className="pf-fp-quiet"
      >
        {accept ? <div>{t("card.execution.next.accept")}</div> : null}
        {marks}
        {accept}
      </Flex>
    );
  }
  if (card.delivery_needs_contract) return <ContractStep card={card} />;
  if (wait === "mark") return <MarkStep card={card}>{marks}</MarkStep>;
  return <WaitStep card={card} wait={wait} />;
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
          {own
            ? t("card.execution.wait.contract")
            : `${t("card.execution.wait.contract")} ${doersSentence(t, people(card.who_can.mark_signed), "card.execution.wait.signedBy")}`}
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
  const link = named || !card.delivery_can_act ? null : stepLink(card, wait);
  const order = card.delivery_order ?? "";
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
          {`${t(`card.execution.wait.${wait}`, { number: order })}${invoicers}`}
        </DisabledReason>
        {link ? (
          <LinkButton size="small" to={link.to}>
            {t(`card.execution.wait.${link.label}`, { number: order })}
          </LinkButton>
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

/** Где делается шаг; у «выставить счёт» действие уже на самой карточке. */
function stepLink(card: ProjectCard, wait: NonNullable<ProjectCard["delivery_wait"]>) {
  const number = encodeURIComponent(card.number);
  switch (wait) {
    case "invoice":
      // черновик счёта выставляют в «Финансах»; нет черновика — форма счёта на самой карточке
      return card.invoices.some((invoice) => invoice.status === "to_issue")
        ? { to: INVOICES_TO_ISSUE_PATH, label: "toIssueInvoice" as const }
        : null;
    case "reserve":
      return {
        to: `/erp/calc/${encodeURIComponent(card.request_number || card.number)}`,
        label: "toReserve" as const,
      };
    case "order":
      return { to: `/erp/stock/new?mode=shortage&request=${number}`, label: "toOrder" as const };
    case "send_order":
    case "confirm":
    case "receipt":
      return card.delivery_order
        ? {
            to: `/erp/stock/${encodeURIComponent(card.delivery_order)}`,
            label: "toOrderCard" as const,
          }
        : null;
    case "shipment":
      return { to: `/erp/stock?view=shipments&request=${number}`, label: "toShipments" as const };
    default:
      return null;
  }
}
