import { useTranslation } from "react-i18next";

import type { ClientReceives as ClientReceivesInfo } from "../api/generated/model";

/**
 * «Клиент получит: …» до нажатия (OUT-A2, DECISIONS 2026-12-16): строка рядом с действием, после которого что-то уходит
 * контрагенту. Решение принимает сервер (`client_receives` в карточке, которую экран уже загрузил): тот же выбор получателей
 * и каналов, что при отправке; у экрана своего правила нет. Нет описания — нет строки.
 */
export function ClientReceives({
  info,
  inline = false,
  ifChanged = false,
  whenShipped = false,
}: {
  info: ClientReceivesInfo | null | undefined;
  /** Внутри строки (`DocRow.note`): `span`, а не абзац. */
  inline?: boolean;
  /** Действие — не кнопка, а событие («Если срок изменится…»): другая вводная фраза. */
  ifChanged?: boolean;
  /** Отгрузка со склада по частям: сообщение уходит, когда ушёл весь товар. */
  whenShipped?: boolean;
}) {
  const { t } = useTranslation("ui");
  if (!info) return null;
  const Tag = inline ? "span" : "p";
  if (info.reaches_nobody) {
    return (
      <Tag className="pf-hint" data-testid="client-receives">
        {t("clientReceives.nobody")}
      </Tag>
    );
  }
  const who = info.recipients
    .map((person) => {
      const channels = person.channels.map((channel) =>
        channel === "email" && info.attachment_pdf
          ? t("clientReceives.emailPdf")
          : t(`clientReceives.${channel}`),
      );
      return `${person.name} (${channels.join(", ")})`;
    })
    .join("; ");
  return (
    <Tag className="pf-hint" data-testid="client-receives">
      {t(
        whenShipped
          ? "clientReceives.leadWhenShipped"
          : ifChanged
            ? "clientReceives.leadIfChanged"
            : "clientReceives.lead",
        { title: info.title, who },
      )}
    </Tag>
  );
}
