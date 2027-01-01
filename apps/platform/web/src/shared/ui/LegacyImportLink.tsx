import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { useViewport } from "../../app/shell/useViewport";
import type { LegacyImportRef } from "../api/generated/model";

/**
 * «Импорт IMP-…» под прежним входом («Загрузить прайс», «Разобрать заявку»; ИМП-1г-2, ADR-0034): файл зарегистрирован в
 * реестре импортов, ссылка ведёт на строку архива «Документы → Импорт». Нет номера — ничего не показываем.
 */
export function LegacyImportLink({
  registered,
  plain = false,
}: {
  registered: LegacyImportRef | null | undefined;
  /** Только номер, без ссылки: пока окно открыто, переход в архив закрыл бы его и отменил импорт. */
  plain?: boolean;
}) {
  const { t } = useTranslation("imports");
  const { mobile } = useViewport();
  if (!registered) return null;
  if (plain) {
    return (
      <p className="pf-hint pf-legacy-import" data-testid="legacy-import">
        {t("legacy.link", { number: registered.number })}
      </p>
    );
  }
  return (
    <p className="pf-hint pf-legacy-import" data-testid="legacy-import">
      <Link
        className="pf-focusable"
        to={{
          pathname: "/eds/imports",
          search: `?import=${registered.import_id}${mobile ? "" : "&panel=open"}`,
        }}
        aria-label={t("legacy.open", { number: registered.number })}
      >
        {t("legacy.link", { number: registered.number })}
      </Link>
    </p>
  );
}

/** Откуда в архиве: прежние входы («legacy:price», «legacy:request») и окно «Импорт» («section:<тип>») названы словами,
 *  прочие ключи — как есть. Название типа — из того же списка `types`, что у колонки «Тип» (`typeLabel`). */
export function sourceRefText(
  ref: string | null,
  t: (key: string, options?: { defaultValue: string }) => string,
): string | null {
  if (ref === "legacy:price") return t("legacy.price");
  if (ref === "legacy:request" || ref?.startsWith("legacy:request:")) return t("legacy.request");
  if (ref?.startsWith("section:"))
    return t(`types.${ref.slice("section:".length)}`, { defaultValue: "" }) || t("types.other");
  return ref;
}
