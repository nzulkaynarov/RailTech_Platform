import { Alert, Button, Input } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import type { LetterCard } from "../../../shared/api/generated/model";
import { resubmitLetter } from "../../../shared/api/generated/platform-bff";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { Dialog } from "../../../shared/ui/Dialog";
import { useRefreshLetters } from "./api";

/**
 * Возвращённое письмо (директор вернул регистратору с комментарием): плашка с причиной и «Отправить повторно» —
 * правка темы и краткого содержания, пояснение, что исправлено; номер прежний, письмо снова ждёт резолюции.
 */
export function ReturnedBanner({
  letter,
  canRegister,
}: {
  letter: LetterCard;
  canRegister: boolean;
}) {
  const { t } = useTranslation("letters");
  const [open, setOpen] = useState(false);
  if (letter.status !== "returned") return null;
  return (
    <>
      <Alert
        type="info"
        showIcon
        role="status"
        message={t("card.resubmit.banner")}
        description={letter.return_comment ?? undefined}
        action={
          canRegister ? (
            <Button
              type="primary"
              onClick={() => {
                setOpen(true);
              }}
            >
              {t("card.resubmit.action")}
            </Button>
          ) : undefined
        }
      />
      {open ? (
        <ResubmitDialog
          letter={letter}
          onClose={() => {
            setOpen(false);
          }}
        />
      ) : null}
    </>
  );
}

function ResubmitDialog({ letter, onClose }: { letter: LetterCard; onClose: () => void }) {
  const { t } = useTranslation("letters");
  const notify = useNotify();
  const refresh = useRefreshLetters();
  const [subject, setSubject] = useState(letter.subject);
  const [summary, setSummary] = useState(letter.summary);
  const [comment, setComment] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = async () => {
    setPending(true);
    setError(null);
    try {
      await resubmitLetter(letter.id, {
        ...(subject.trim() && subject.trim() !== letter.subject ? { subject: subject.trim() } : {}),
        ...(summary.trim() && summary.trim() !== letter.summary ? { summary: summary.trim() } : {}),
        ...(comment.trim() ? { comment: comment.trim() } : {}),
      });
      notify.success(t("card.resubmit.done", { number: letter.number }));
      await refresh();
      onClose();
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : t("card.resubmit.failed"));
    } finally {
      setPending(false);
    }
  };
  return (
    <Dialog
      title={t("card.resubmit.title", { number: letter.number })}
      onCancel={onClose}
      okLabel={t("card.resubmit.submit")}
      cancelLabel={t("card.resubmit.cancel")}
      okDisabled={!subject.trim()}
      loading={pending}
      onOk={() => void submit()}
    >
      <div className="pf-sim-dialog">
        <label htmlFor="resubmit-subject">{t("card.resubmit.subject")}</label>
        <Input
          id="resubmit-subject"
          value={subject}
          maxLength={300}
          onChange={(event) => {
            setSubject(event.target.value);
          }}
        />
        <label htmlFor="resubmit-summary">{t("card.resubmit.summary")}</label>
        <Input.TextArea
          id="resubmit-summary"
          value={summary}
          rows={4}
          maxLength={10000}
          onChange={(event) => {
            setSummary(event.target.value);
          }}
        />
        <label htmlFor="resubmit-comment">{t("card.resubmit.comment")}</label>
        <Input
          id="resubmit-comment"
          value={comment}
          maxLength={4000}
          autoComplete="off"
          onChange={(event) => {
            setComment(event.target.value);
          }}
        />
        {error ? <Alert type="error" showIcon role="alert" message={error} /> : null}
      </div>
    </Dialog>
  );
}
