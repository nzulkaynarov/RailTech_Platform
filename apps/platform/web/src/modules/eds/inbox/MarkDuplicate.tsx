import { Alert, Button, Checkbox, Input, Radio, Tag } from "antd";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";

import type { LetterCard, LetterDuplicate } from "../../../shared/api/generated/model";
import { getListLettersQueryKey, listLetters } from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
import { Dialog } from "../../../shared/ui/Dialog";
import { useMarkDuplicate } from "./useMarkDuplicate";

/** Плашка закрытого дубля (EDS-DUP): ссылка на оригинал. */
export function DuplicateBanner({ letter }: { letter: LetterCard }) {
  const { t } = useTranslation("letters");
  if (letter.status !== "duplicate") return null;
  const original = letter.duplicate_of;
  return (
    <Alert
      type="info"
      showIcon
      role="status"
      message={
        original ? (
          <>
            {t("card.dup.banner")}{" "}
            <Link className="pf-focusable" to={original.path}>
              {original.number}
            </Link>
          </>
        ) : (
          t("card.dup.bannerNoLink")
        )
      }
      description={t("card.dup.bannerText")}
    />
  );
}

/**
 * «Это дубль» (EDS-DUP): прежнее место действия у делопроизводителя. Открывает окно поиска оригинала; предложенные
 * «Похоже на» — в списке окна, пока запрос пуст.
 */
export function MarkDuplicateAction({
  letter,
  suggested,
}: {
  letter: LetterCard;
  suggested: readonly LetterDuplicate[];
}) {
  const { t } = useTranslation("letters");
  const [open, setOpen] = useState(false);
  if (letter.status === "duplicate") return null;
  return (
    <>
      <Button
        onClick={() => {
          setOpen(true);
        }}
      >
        {t("card.dup.action")}
      </Button>
      {open ? (
        <MarkDuplicateDialog
          letter={letter}
          suggested={suggested}
          onClose={() => {
            setOpen(false);
          }}
        />
      ) : null}
    </>
  );
}

function useDebounced(value: string, ms = 250): string {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebounced(value);
    }, ms);
    return () => {
      clearTimeout(timer);
    };
  }, [value, ms]);
  return debounced;
}

/**
 * Окно «Найти другое письмо»: оригинал выбирают поиском (номер, тема, отправитель), номер не набирают. Пока запрос
 * пуст — предложенные «Похоже на».
 */
export function MarkDuplicateDialog({
  letter,
  suggested,
  initial,
  onClose,
}: {
  letter: LetterCard;
  suggested: readonly LetterDuplicate[];
  initial?: string;
  onClose: () => void;
}) {
  const { t } = useTranslation("letters");
  const { date } = useFormat();
  const { run, pending, needsConfirm } = useMarkDuplicate(letter);
  const [query, setQuery] = useState("");
  const [picked, setPicked] = useState(initial ?? "");
  const [comment, setComment] = useState("");
  const [confirm, setConfirm] = useState(false);
  const [confirmRequired, setConfirmRequired] = useState(needsConfirm);
  const [error, setError] = useState<string | null>(null);
  const q = useDebounced(query.trim());
  const params = { q, limit: 8 };
  const found = useQuery({
    queryKey: getListLettersQueryKey(params),
    queryFn: () => listLetters(params),
    enabled: q.length > 0,
  });
  const work = (letter.instructions ?? []).filter((i) => i.status === "in_work").length;
  const options =
    q.length > 0
      ? (found.data?.items ?? [])
          .filter((row) => row.id !== letter.id && row.status !== "duplicate")
          .map((row) => ({
            number: row.number,
            subject: row.subject,
            received_at: row.received_at,
            similar: false,
          }))
      : suggested.map((row) => ({
          number: row.number,
          subject: row.subject,
          received_at: row.received_at,
          similar: true,
        }));
  const submit = async () => {
    setError(null);
    const result = await run(picked, comment, confirm);
    if (result.ok) {
      onClose();
      return;
    }
    if (result.reason === "resolution_exists") setConfirmRequired(true);
    setError(result.text);
  };
  return (
    <Dialog
      title={t("card.dup.title", { number: letter.number })}
      onCancel={onClose}
      okLabel={t("card.dup.submit")}
      danger
      loading={pending}
      okDisabled={!picked || (confirmRequired && !confirm)}
      onOk={() => void submit()}
      cancelLabel={t("card.dup.cancel")}
    >
      <div className="pf-sim-dialog">
        <label htmlFor="dup-search">{t("card.dup.original")}</label>
        <Input.Search
          id="dup-search"
          value={query}
          maxLength={200}
          allowClear
          loading={found.isFetching}
          placeholder={t("card.dup.searchPlaceholder")}
          autoComplete="off"
          onChange={(event) => {
            setQuery(event.target.value);
          }}
        />
        {options.length > 0 ? (
          <Radio.Group
            className="pf-sim-options"
            aria-label={t("card.dup.candidates")}
            value={picked}
            onChange={(event) => {
              setPicked(String(event.target.value));
            }}
          >
            {options.map((option) => (
              <Radio key={option.number} value={option.number} className="pf-sim-option">
                <span className="pf-sim-option-text">
                  <span className="pf-sim-option-head">
                    <strong>{option.number}</strong>
                    {option.similar ? <Tag>{t("card.dup.similarTag")}</Tag> : null}
                  </span>
                  <span className="pf-sim-subject" title={option.subject}>
                    {option.subject}
                  </span>
                  <span className="pf-hint">{date(option.received_at)}</span>
                </span>
              </Radio>
            ))}
          </Radio.Group>
        ) : found.isError ? (
          <Alert type="error" showIcon role="alert" message={t("card.dup.searchError")} />
        ) : (
          <p className="pf-hint" role="status">
            {q.length > 0 && !found.isFetching
              ? t("card.dup.nothingFound")
              : q.length > 0
                ? null
                : t("card.dup.searchHint")}
          </p>
        )}
        <label htmlFor="dup-comment">{t("card.dup.comment")}</label>
        <Input
          id="dup-comment"
          value={comment}
          maxLength={2000}
          autoComplete="off"
          onChange={(event) => {
            setComment(event.target.value);
          }}
        />
        {confirmRequired ? (
          <Checkbox
            checked={confirm}
            onChange={(event) => {
              setConfirm(event.target.checked);
            }}
          >
            {t("card.dup.confirm", { count: work })}
          </Checkbox>
        ) : null}
        {error ? <Alert type="error" showIcon role="alert" message={error} /> : null}
      </div>
    </Dialog>
  );
}
