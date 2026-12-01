import { useTranslation } from "react-i18next";

import type { ImportLink } from "../../../shared/api/generated/model";

/**
 * Что создано по импорту: «Заявка · 9». Вид записи без названия в словаре не показывается: EDS отдаёт только идентификатор
 * и тип чужой записи, домысливать название нечего. Нет ссылок — «—».
 */
export function CreatedText({ links }: { links: readonly ImportLink[] }) {
  const { t } = useTranslation("imports");
  const lines = links
    .map((link) => {
      const name = t(`links.${link.domain}.${link.record_type}`, { defaultValue: "" });
      return name === "" ? null : link.count > 1 ? `${name} · ${String(link.count)}` : name;
    })
    .filter((line): line is string => line !== null);
  if (lines.length === 0) return <span aria-hidden="true">—</span>;
  return (
    <ul className="pf-import-list">
      {lines.map((line) => (
        <li key={line}>{line}</li>
      ))}
    </ul>
  );
}
