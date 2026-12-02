import { useTranslation } from "react-i18next";

import type { ImportLink } from "../../../shared/api/generated/model";

/** Сколько записей даёт ссылка: строка «ещё N» (`rest`) и ссылки на записи несут `count`, прежние ссылки — общее число. */
function totalsByKind(
  links: readonly ImportLink[],
): Map<string, { domain: string; type: string; count: number }> {
  const found = new Map<string, { domain: string; type: string; count: number }>();
  for (const link of links) {
    const key = `${link.domain}.${link.record_type}`;
    const prev = found.get(key);
    found.set(key, {
      domain: link.domain,
      type: link.record_type,
      count: (prev?.count ?? 0) + link.count,
    });
  }
  return found;
}

/**
 * Что создано по импорту, коротко: «Карточки · 2, цены · 2». Вид записи без названия в словаре не показывается: EDS отдаёт
 * только идентификатор и тип чужой записи, домысливать название нечего. Нет ссылок — «—». Числа по виду складываются
 * (ссылка на запись и строка «ещё N» одного вида — одно число).
 */
export function CreatedText({ links }: { links: readonly ImportLink[] }) {
  const { t, i18n } = useTranslation("imports");
  const parts = [...totalsByKind(links).values()]
    .map(({ domain, type, count }) => {
      const name = t(`links.${domain}.${type}`, { defaultValue: "" });
      return name === "" ? null : { name, count };
    })
    .filter((part): part is { name: string; count: number } => part !== null)
    .map(({ name, count }, index) => {
      const label = index === 0 ? name : name.toLocaleLowerCase(i18n.language);
      return `${label} · ${String(count)}`;
    });
  if (parts.length === 0) return <span aria-hidden="true">—</span>;
  return <span className="pf-import-created">{parts.join(", ")}</span>;
}
