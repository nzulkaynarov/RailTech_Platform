import { useId } from "react";
import { useTranslation } from "react-i18next";

import { canSee } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { pickText } from "../../../features/capabilities/model";
import type { ProjectCard } from "../../../shared/api/generated/model";
import { useGetMyCapabilities } from "../../../shared/api/generated/platform-bff";
import type { RefusalPerson } from "../../../shared/api/errors";
import { DisabledReason } from "../../../shared/ui/DisabledReason";
import { useFormat } from "../../../shared/lib/useFormat";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { settingByKey } from "../../admin/settingsRegistry";

const SHOWN = 3;

/** Имена в подсказке: первые три и «и ещё N» (как в строке «Ждём: …»). */
function names(
  people: readonly { name: string; position?: string | null | undefined }[],
  more: (n: number) => string,
): string {
  const shown = people
    .slice(0, SHOWN)
    .map((p) => (p.position ? `${p.name} (${p.position})` : p.name));
  return people.length > SHOWN
    ? `${shown.join(", ")} ${more(people.length - SHOWN)}`
    : shown.join(", ");
}

/**
 * SUPPLY-STUCK (F4): позиции принятого КП, которые не закрыты ни складом, ни резервом, ни заказом партнёру. Без них проект
 * не дойдёт до «Отгружено», поэтому карточка называет каждую позицию и действие: «Заказать у партнёра» — тому, у кого
 * есть право снабжения, остальным — «это делает: …» с именами (если право не выдано никому — подсказка, где его выдать). Подсказка про резерв — только тем, у кого есть действие. Что именно не хватает, считает ERP (та же формула, что у
 * задачи «Заказать недостающее»).
 */
export function MissingItems({ card }: { card: ProjectCard }) {
  const { t, i18n } = useTranslation("projects");
  const { t: tCap } = useTranslation("capabilities");
  const { qty } = useFormat();
  const { me } = useAuth();
  const org = settingByKey("org");
  const canOpenOrg = org !== undefined && canSee(me, org.access);
  const items = card.missing_items ?? [];
  const supply = card.who_can.supply ?? [];
  // Право называется так, как в матрице «Кто что может»: имя строки каталога, не слово из кода; каталог не пришёл — общие слова.
  const nobody = items.length > 0 && supply.length === 0;
  const catalog = useGetMyCapabilities({ query: { enabled: nobody, retry: false } });
  const row = catalog.data?.groups.flatMap((g) => g.rows).find((r) => r.key === "purchases");
  const right = row ? `«${pickText(row.name, i18n.language)}» · «${tCap("level.work")}»` : null;
  if (items.length === 0) return null;
  const more = (n: number) => t("card.execution.marksByMore", { n });
  return (
    <div className="pf-proj-missing" data-testid="project-missing-items">
      <h4 className="pf-dec-subhead">{t("card.execution.missing.title")}</h4>
      <ul className="pf-proj-lines">
        {items.map((item) => (
          <li key={item.item_id}>
            <span>
              {t("card.execution.missing.item", {
                title: item.title,
                qty: qty(item.quantity),
                unit: item.unit,
              })}
            </span>
            {item.actions.includes("order") ? (
              <LinkButton
                size="small"
                to={`/erp/stock/new?mode=shortage&request=${encodeURIComponent(card.number)}`}
              >
                {t("card.execution.missing.order")}
              </LinkButton>
            ) : (
              <span className="pf-hint">
                {supply.length > 0 ? (
                  t("card.execution.missing.by", { names: names(supply, more) })
                ) : (
                  <>
                    {right === null
                      ? t("card.execution.missing.byNobodyPlain")
                      : t("card.execution.missing.byNobody", { right })}
                    {canOpenOrg ? (
                      <LinkButton size="small" to="/admin/org">
                        {t("card.execution.missing.byNobodyLink")}
                      </LinkButton>
                    ) : null}
                  </>
                )}
              </span>
            )}
          </li>
        ))}
      </ul>
      {items.some((item) => item.actions.length > 0) ? (
        <p className="pf-hint">{t("card.execution.missing.hint")}</p>
      ) : null}
    </div>
  );
}

/** Люди из карточки проекта — в вид общего «Это могут: …». */
function people(list: ProjectCard["who_can"]["supply"]): RefusalPerson[] {
  return (list ?? []).map((p) => ({
    name: p.name,
    ...(p.position ? { position: p.position } : {}),
    assign: p.assign ?? null,
  }));
}

/**
 * WAY-3 (WAY-OUT): почему «Доставлено» здесь нет и что должно случиться раньше — шаг считает ERP (`delivery_wait`), «кто
 * может» — имена по праву этого шага. Ссылка на действие стоит только у того, кто его может.
 * SUPPLY-STUCK (F5): у сотрудника без права на отметки «Отправлено, в пути» / «Доставлено» (например, менеджер, который
 * ведёт проект) — строка с именами по праву склада; служебные записи и администраторы не названы.
 */
export function DeliveryWait({ card }: { card: ProjectCard }) {
  const { t } = useTranslation("projects");
  const id = useId();
  const wait = card.delivery_wait;
  if (!wait) return null;
  // Блок «Не хватает» уже называет, кто заказывает, и даёт кнопку заказа: на этом шаге они не повторяются
  const named = wait === "order" && (card.missing_items ?? []).length > 0;
  const holders = card.can_mark_delivery ? [] : (card.who_can.mark_delivery ?? []);
  let who: readonly RefusalPerson[] = [];
  if (!card.delivery_can_act && !named && wait !== "shipment" && wait !== "mark") {
    who = people(wait === "invoice" ? card.who_can.create_invoice : card.who_can.supply);
  }
  const link = named || !card.delivery_can_act ? null : stepLink(card, wait);
  const order = card.delivery_order ?? "";
  return (
    <>
      {wait === "mark" ? null : (
        <div data-testid="project-delivery-wait">
          <DisabledReason id={id} who={who}>
            {t(`card.execution.wait.${wait}`, { number: order })}
          </DisabledReason>
          {link ? (
            <div className="pf-dec-row">
              <LinkButton size="small" to={link.to}>
                {t(`card.execution.wait.${link.label}`, { number: order })}
              </LinkButton>
            </div>
          ) : null}
        </div>
      )}
      {holders.length > 0 ? (
        <p className="pf-hint" data-testid="project-marks-by">
          {t(wait === "shipment" ? "card.execution.shipsBy" : "card.execution.marksBy", {
            names: names(holders, (n) => t("card.execution.marksByMore", { n })),
          })}
        </p>
      ) : null}
    </>
  );
}

/** Где делается шаг; у «выставить счёт» и «отметить» действие уже на самой карточке. */
function stepLink(card: ProjectCard, wait: NonNullable<ProjectCard["delivery_wait"]>) {
  const number = encodeURIComponent(card.number);
  switch (wait) {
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
