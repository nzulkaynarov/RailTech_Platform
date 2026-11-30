import { Alert, App, Button, Card } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import type { LetterCard, LetterDuplicate } from "../../../shared/api/generated/model";
import { useListSimilarLetters } from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { MarkDuplicateDialog } from "./MarkDuplicate";
import { useMarkDuplicate } from "./useMarkDuplicate";

/**
 * Оригинал — письмо, зарегистрированное раньше текущего (ГОСТ Р 7.0.97: документ регистрируется первым один раз).
 * Только к нему «Это дубль» действует в один клик; позднее письмо закрывается дублем с его карточки.
 */
function isEarlier(item: LetterDuplicate, letter: LetterCard): boolean {
  if (!item.registered_at) return false;
  return new Date(item.registered_at).getTime() < new Date(letter.registered_at).getTime();
}

/**
 * «Похоже на» (ПОХ-1): у делопроизводителя на карточке входящего — похожие письма с причиной. Для более раннего письма
 * — «Это дубль ВХ-…» в один клик (направление названо на кнопке). Нет кандидатов — блока нет; другое письмо
 * находится поиском в окне «Это дубль».
 */
export function SimilarLetters({ letter }: { letter: LetterCard }) {
  const { t } = useTranslation("letters");
  const { date } = useFormat();
  const { message } = App.useApp();
  const { run, pending } = useMarkDuplicate(letter);
  const similar = useListSimilarLetters(letter.id);
  const [dialog, setDialog] = useState<{ initial: string } | null>(null);
  if (letter.status === "duplicate") return null;
  if (similar.isError) {
    return <Alert type="error" showIcon role="alert" message={t("card.similar.error")} />;
  }
  const items: LetterDuplicate[] = similar.data?.items ?? [];
  if (items.length === 0) return null;

  const duplicate = async (item: LetterDuplicate) => {
    const result = await run(item.number, "", false);
    if (result.ok) return;
    // резолюция уже есть — отмена поручений требует подтверждения в окне
    if (result.reason === "resolution_exists") setDialog({ initial: item.number });
    else void message.error(result.text);
  };

  return (
    <Card
      size="small"
      className="pf-sim"
      title={<h2 className="pf-letters-title">{t("card.similar.title")}</h2>}
    >
      <ul className="pf-sim-list">
        {items.map((item) => (
          <li key={item.id} className="pf-sim-item">
            <div className="pf-sim-main">
              <div className="pf-sim-head">
                <Link className="pf-focusable" to={item.path}>
                  {item.number}
                </Link>
                <span className="pf-hint">{date(item.received_at)}</span>
                <StatusTag kind="incoming" status={item.status} />
              </div>
              <div className="pf-sim-subject" title={item.subject}>
                {item.subject}
              </div>
              <div className="pf-hint">
                {t(`card.similar.match.${item.match ?? "same_subject"}`)}
              </div>
            </div>
            {isEarlier(item, letter) ? (
              <div className="pf-sim-actions">
                <Button
                  danger
                  disabled={pending}
                  onClick={() => {
                    void duplicate(item);
                  }}
                >
                  {t("card.similar.duplicate", { number: item.number })}
                </Button>
              </div>
            ) : null}
          </li>
        ))}
      </ul>
      {dialog ? (
        <MarkDuplicateDialog
          letter={letter}
          suggested={items}
          initial={dialog.initial}
          onClose={() => {
            setDialog(null);
          }}
        />
      ) : null}
    </Card>
  );
}
