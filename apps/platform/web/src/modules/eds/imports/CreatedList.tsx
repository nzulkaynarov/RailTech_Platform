import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import type { ImportLink } from "../../../shared/api/generated/model";
import { CreatedText } from "./CreatedText";

/** Строка «ещё N» у EDS: записи, не вошедшие в усечённый список события ERP. */
const REST = "rest";

/**
 * Куда ведёт запись, созданная ERP. Адрес строит Платформа по виду и ссылке: EDS отдаёт только идентификаторы.
 * Карточка — в каталоге; цена открывается на карточке, к которой относится; строка — в расчёте по заявке.
 * Вид без известного адреса — просто текст.
 */
export function createdPath(link: ImportLink): string | null {
  if (link.domain !== "erp" || link.record_id === REST) return null;
  switch (link.record_type) {
    case "catalog_item":
      return `/erp/catalog?item=${encodeURIComponent(link.record_id)}`;
    case "supplier_price":
      return link.parent_ref ? `/erp/catalog?item=${encodeURIComponent(link.parent_ref)}` : null;
    case "request_line":
      return link.parent_ref ? `/erp/calc/${encodeURIComponent(link.parent_ref)}` : null;
    default:
      return null;
  }
}

/**
 * «Создано» в боковом окне импорта: короткая сводка и список записей — название и переход к карточке, цене или строке
 * заявки; не вошедшие в список — «и ещё N». Нет ссылок — «—».
 */
export function CreatedList({ links }: { links: readonly ImportLink[] }) {
  const { t } = useTranslation("imports");
  const rows = links.filter(
    (link) => t(`links.${link.domain}.${link.record_type}`, { defaultValue: "" }) !== "",
  );
  if (rows.length === 0) return <CreatedText links={links} />;
  const more = rows.filter((link) => link.record_id === REST);
  const named = rows.filter((link) => link.record_id !== REST && link.label);
  return (
    <div className="pf-import-created-list">
      <CreatedText links={links} />
      {named.length > 0 ? (
        <ul className="pf-import-list" data-testid="import-created-list">
          {named.map((link) => {
            const path = createdPath(link);
            const kind = t(`links.${link.domain}.${link.record_type}`);
            return (
              <li key={`${link.record_type}:${link.record_id}`}>
                <span className="pf-hint">{kind}: </span>
                {path ? (
                  <Link className="pf-focusable" to={path}>
                    {link.label}
                  </Link>
                ) : (
                  link.label
                )}
              </li>
            );
          })}
          {more.map((link) => (
            <li key={`${link.record_type}:rest`} className="pf-hint">
              {t(`links.${link.domain}.${link.record_type}`)}:{" "}
              {t("panel.createdMore", { count: link.count })}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
