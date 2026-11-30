import { App, Button, Card } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import type { LetterCard, LetterDuplicate } from "../../../shared/api/generated/model";
import { useListSimilarLetters } from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { MarkDuplicateDialog } from "./MarkDuplicate";
import { useMarkDuplicate } from "./useMarkDuplicate";

const storageKey = (id: string) => `rt.similar.dismissed.${id}`;

/** «Не то» помнится в этом браузере (удобство одного человека, не данные): ошибки хранилища не мешают экрану. */
function readDismissed(id: string): string[] {
  try {
    const raw = window.localStorage.getItem(storageKey(id));
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

function writeDismissed(id: string, value: string[]) {
  try {
    window.localStorage.setItem(storageKey(id), JSON.stringify(value));
  } catch {
    /* хранилище недоступно — «Не то» действует до перезагрузки */
  }
}

/**
 * «Похоже на» (ПОХ-1): у делопроизводителя на карточке входящего — похожие письма с причиной и двумя ответами:
 * «Дубль» (закрыть в один клик) и «Не то» (больше не предлагать). Другое письмо находится поиском в окне, номер не набирают.
 */
export function SimilarLetters({ letter }: { letter: LetterCard }) {
  const { t } = useTranslation("letters");
  const { date } = useFormat();
  const { message } = App.useApp();
  const { run, pending } = useMarkDuplicate(letter);
  const similar = useListSimilarLetters(letter.id);
  const [dismissed, setDismissed] = useState(() => readDismissed(letter.id));
  const [dialog, setDialog] = useState<{ initial?: string } | null>(null);
  if (letter.status === "duplicate") return null;
  const all: LetterDuplicate[] = similar.data?.items ?? [];
  const items = all.filter((item) => !dismissed.includes(item.id));

  const notThat = (item: LetterDuplicate) => {
    const next = [...dismissed, item.id];
    setDismissed(next);
    writeDismissed(letter.id, next);
  };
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
      {items.length > 0 ? (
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
              <div className="pf-sim-actions">
                <Button
                  danger
                  disabled={pending}
                  onClick={() => {
                    void duplicate(item);
                  }}
                >
                  {t("card.similar.duplicate")}
                </Button>
                <Button
                  onClick={() => {
                    notThat(item);
                  }}
                >
                  {t("card.similar.notThat")}
                </Button>
              </div>
            </li>
          ))}
        </ul>
      ) : (
        <p className="pf-hint">{t("card.similar.none")}</p>
      )}
      <Button
        type="link"
        className="pf-sim-find"
        onClick={() => {
          setDialog({});
        }}
      >
        {t("card.similar.find")}
      </Button>
      {dialog ? (
        <MarkDuplicateDialog
          letter={letter}
          suggested={items}
          {...(dialog.initial ? { initial: dialog.initial } : {})}
          onClose={() => {
            setDialog(null);
          }}
        />
      ) : null}
    </Card>
  );
}
