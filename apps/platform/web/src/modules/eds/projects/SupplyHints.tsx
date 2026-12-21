import { useTranslation } from "react-i18next";

import { canSee } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { pickText } from "../../../features/capabilities/model";
import type { ProjectCard } from "../../../shared/api/generated/model";
import { useGetMyCapabilities } from "../../../shared/api/generated/platform-bff";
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

/**
 * SUPPLY-STUCK (F5): у сотрудника без права на отметки «Отправлено, в пути» / «Доставлено» (например, менеджер, который
 * ведёт проект) — строка «Отметки ставит: …» с именами по праву склада; служебные записи и администраторы не названы.
 */
export function MarksHint({ card }: { card: ProjectCard }) {
  const { t } = useTranslation("projects");
  const holders = card.who_can.mark_delivery ?? [];
  if (
    card.can_mark_delivery ||
    holders.length === 0 ||
    card.step === "DONE" ||
    card.fulfillment?.delivered_at ||
    card.invoices.length === 0
  )
    return null;
  const label = names(holders, (n) => t("card.execution.marksByMore", { n }));
  return (
    <p className="pf-hint" data-testid="project-marks-by">
      {t("card.execution.marksBy", { names: label })}
    </p>
  );
}
