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
  afterSignature = false,
  afterBoth = false,
  partner = false,
  group = false,
}: {
  info: ClientReceivesInfo | null | undefined;
  /** Внутри строки (`DocRow.note`): `span`, а не абзац. */
  inline?: boolean;
  /** Действие — не кнопка, а событие («Если срок изменится…»): другая вводная фраза. */
  ifChanged?: boolean;
  /** Отгрузка со склада по частям: сообщение уходит, когда ушёл весь товар. */
  whenShipped?: boolean;
  /** Отметка появится не по этой кнопке, а когда наш подписант подпишет документ. */
  afterSignature?: boolean;
  /** Отметка появится, когда клиент согласует и мы подпишем. */
  afterBoth?: boolean;
  /** Получатель — партнёр, а не клиент. */
  partner?: boolean;
  /** Сообщение в группу мессенджера: людей поимённо нет. */
  group?: boolean;
}) {
  const { t } = useTranslation("ui");
  if (!info) return null;
  const Tag = inline ? "span" : "p";
  if (group) {
    return (
      <Tag className="pf-hint" data-testid="client-receives">
        {t("clientReceives.leadGroup", { title: info.title })}
      </Tag>
    );
  }
  if (info.reaches_nobody) {
    return (
      <Tag className="pf-hint" data-testid="client-receives">
        {t(partner ? "clientReceives.nobodyPartner" : "clientReceives.nobody")}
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
  const lead = whenShipped
    ? "leadWhenShipped"
    : ifChanged
      ? "leadIfChanged"
      : afterSignature
        ? "leadAfterSignature"
        : afterBoth
          ? "leadAfterBoth"
          : partner
            ? "leadPartner"
            : "lead";
  return (
    <Tag className="pf-hint" data-testid="client-receives">
      {t(`clientReceives.${lead}`, { title: info.title, who })}
    </Tag>
  );
}
