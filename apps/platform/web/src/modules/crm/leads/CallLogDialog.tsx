import { Input, Radio } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { useNoteCrmLead } from "../../../shared/api/generated/platform-bff";
import { Dialog } from "../../../shared/ui/Dialog";
import { ErrorNote, FormField } from "../../../shared/ui/FormParts";
import { useRefreshMessages } from "../messages/actions";
import { actionError } from "../messages/labels";

export type CallOutcome = "reached" | "notReached" | "wrongNumber";
const OUTCOMES: readonly CallOutcome[] = ["reached", "notReached", "wrongNumber"];

/**
 * «Записать звонок» в карточке лида: на компьютере «Позвонить» нечем, поэтому итог звонка пишется в историю лида одной
 * заметкой команде — «Звонок: дозвонился. …» (исход и короткая запись). Тот же текст, что у заготовки в переписке.
 */
export function CallLogDialog({ lead, onClose }: { lead: string; onClose: () => void }) {
  const { t } = useTranslation("leads");
  const refresh = useRefreshMessages();
  const ids = { note: useId() };
  const [outcome, setOutcome] = useState<CallOutcome>("reached");
  const [comment, setComment] = useState("");
  const [failure, setFailure] = useState<string | null>(null);
  const note = useNoteCrmLead({
    mutation: {
      onSuccess: () => {
        refresh();
        onClose();
      },
      onError: (error) => {
        setFailure(actionError(t, error));
      },
    },
  });
  const submit = () => {
    setFailure(null);
    const tail = comment.trim();
    const text = `${t("callLog.prefix")}: ${t(`callLog.outcomes.${outcome}`)}.${tail ? ` ${tail}` : ""}`;
    note.mutate({ lead, data: { text } });
  };
  return (
    <Dialog
      open
      title={t("callLog.title")}
      okLabel={t("callLog.submit")}
      loading={note.isPending}
      onOk={submit}
      onCancel={onClose}
    >
      <div className="pf-fp-stack">
        <Radio.Group
          aria-label={t("callLog.outcome")}
          value={outcome}
          onChange={(event) => {
            setOutcome(event.target.value as CallOutcome);
          }}
        >
          <div className="pf-fp-stack" style={{ gap: 8 }}>
            {OUTCOMES.map((value) => (
              <Radio key={value} value={value}>
                {t(`callLog.outcomes.${value}`)}
              </Radio>
            ))}
          </div>
        </Radio.Group>
        <FormField id={ids.note} label={t("callLog.note")}>
          <Input.TextArea
            id={ids.note}
            rows={3}
            maxLength={500}
            value={comment}
            onChange={(event) => {
              setComment(event.target.value);
            }}
          />
        </FormField>
        <ErrorNote message={failure} />
      </div>
    </Dialog>
  );
}
