import { Alert, Button, Card } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import type { LetterCard, LetterDuplicate } from "../../../shared/api/generated/model";
import { useListSimilarLetters } from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { MarkDuplicateAction, MarkDuplicateDialog } from "./MarkDuplicate";

/**
 * Оригинал — письмо, зарегистрированное раньше текущего (ГОСТ Р 7.0.97: документ регистрируется первым один раз).
 * Только у него есть кнопка «Это дубль ВХ-…»; позднее письмо закрывается дублем с его карточки.
 */
function isEarlier(item: LetterDuplicate, letter: LetterCard): boolean {
  if (!item.registered_at) return false;
  return new Date(item.registered_at).getTime() < new Date(letter.registered_at).getTime();
}

/**
 * «Похоже на» (ПОХ-1): у делопроизводителя на карточке входящего — похожие письма с причиной. Кнопка у более раннего
 * письма открывает окно с этим письмом уже выбранным; «Отметить дублем» в окне — подтверждение необратимого действия.
 * Единственный вход — внутри блока: «Найти другое письмо». Нет кандидатов — блока нет, остаётся прежнее «Это дубль».
 */
export function SimilarLetters({ letter }: { letter: LetterCard }) {
  const { t } = useTranslation("letters");
  const { date } = useFormat();
  const similar = useListSimilarLetters(letter.id);
  const [dialog, setDialog] = useState<{ initial: string } | null>(null);
  if (letter.status === "duplicate") return null;
  if (similar.isPending) return null;
  const items: LetterDuplicate[] = similar.data?.items ?? [];
  if (items.length === 0) {
    return (
      <>
        {similar.isError ? (
          <Alert type="error" showIcon role="alert" message={t("card.similar.error")} />
        ) : null}
        <div>
          <MarkDuplicateAction letter={letter} suggested={items} />
        </div>
      </>
    );
  }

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
                  onClick={() => {
                    setDialog({ initial: item.number });
                  }}
                >
                  {t("card.similar.duplicate", { number: item.number })}
                </Button>
              </div>
            ) : null}
          </li>
        ))}
      </ul>
      <Button
        type="link"
        className="pf-sim-find"
        onClick={() => {
          setDialog({ initial: "" });
        }}
      >
        {t("card.similar.find")}
      </Button>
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
