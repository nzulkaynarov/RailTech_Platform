import { Alert, Button, Checkbox, Skeleton } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  MailMissedItem,
  MailMissedList,
  MailMissedQueued,
} from "../../../shared/api/generated/model";
import {
  useCancelMissedMail,
  useListMissedMail,
  useSendMissedMail,
} from "../../../shared/api/generated/platform-bff";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { useFormat } from "../../../shared/lib/useFormat";
import { Dialog } from "../../../shared/ui/Dialog";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { FormSheet } from "../../../shared/ui/FormSheet";
import { ErrorNote } from "./parts";
import { usePurposeWords } from "./purpose";
import { useRefreshIntegrations } from "./refresh";

const DAY_MS = 86_400_000;

/** A row that cannot or should not go unless the person says so. */
const tickedByDefault = (item: MailMissedItem) => !item.link_expired && item.to_email !== "";

/**
 * «Письма ждут отправки» (СЦ-3): что, кому и каким каналом уйдёт. Отмечены все строки, кроме писем с неработающей
 * ссылкой; «Отправить» и «Не отправлять» берут только отмеченные письма, которые человек видел. Список сам под рукой не
 * меняется и перечитывается только после отправки, в которой что-то не ушло.
 */
export function MissedMail({ from, onClose }: { from: string; onClose: () => void }) {
  const { t } = useTranslation("integrations");
  const notify = useNotify();
  const refresh = useRefreshIntegrations();
  const list = useListMissedMail({
    query: { staleTime: Infinity, gcTime: 0, refetchOnWindowFocus: false },
  });
  const [choice, setChoice] = useState<ReadonlyMap<number, boolean>>(new Map());
  const [result, setResult] = useState<MailMissedQueued | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [now] = useState(() => Date.now());
  const done = (text: string) => {
    notify.success(text);
    refresh();
    onClose();
  };
  const send = useSendMissedMail({
    mutation: {
      onSuccess: (out) => {
        if (out.failed.length === 0) {
          done(
            out.queued > 0 ? t("mail.missedQueued", { count: out.queued }) : t("mail.waiting.gone"),
          );
          return;
        }
        // Some did not go: the window stays with the reasons and what still waits
        setResult(out);
        refresh();
        void list.refetch();
      },
    },
  });
  const cancel = useCancelMissedMail({
    mutation: {
      onSuccess: (out) => {
        done(t("mail.waiting.cancelled", { count: out.cancelled }));
      },
    },
  });
  const ticked = (item: MailMissedItem) =>
    item.to_email !== "" && (choice.get(item.id) ?? tickedByDefault(item));
  const ids = (list.data?.items ?? []).filter(ticked).map((item) => item.id);
  const tick = (keys: number[], on: boolean) => {
    const next = new Map(choice);
    for (const key of keys) next.set(key, on);
    setChoice(next);
  };
  const busy = send.isPending || cancel.isPending;
  return (
    <>
      <FormSheet
        layer="drawer"
        wide
        title={t("mail.waiting.title")}
        submitLabel={t("mail.waiting.send", { count: ids.length })}
        saving={send.isPending}
        submitDisabled={ids.length === 0 || busy}
        secondary={
          <Button
            disabled={ids.length === 0 || busy}
            loading={cancel.isPending}
            onClick={() => {
              setConfirming(true);
            }}
          >
            {t("mail.waiting.cancel", { count: ids.length })}
          </Button>
        }
        onSubmit={() => {
          setResult(null);
          send.mutate({ data: { ids } });
        }}
        onCancel={onClose}
        error={<ErrorNote error={send.error ?? cancel.error} />}
      >
        <p className="pf-hint pf-flush">{t("mail.waiting.channel", { from })}</p>
        <p className="pf-hint pf-flush">{t("mail.waiting.secrets")}</p>
        {result === null ? null : <Failed result={result} />}
        {list.isPending ? (
          <Skeleton active paragraph={{ rows: 6 }} />
        ) : list.isError ? (
          <ErrorNote error={list.error} />
        ) : list.data.items.length === 0 ? (
          <EmptyState
            compact
            level={3}
            title={t("mail.waiting.empty")}
            text={t("mail.waiting.emptyText")}
          />
        ) : (
          <>
            {ids.length === 0 ? (
              <p className="pf-hint pf-flush">{t("mail.waiting.noTick")}</p>
            ) : null}
            <Groups data={list.data} ticked={ticked} tick={tick} now={now} />
          </>
        )}
      </FormSheet>
      <Dialog
        open={confirming}
        title={t("mail.waiting.confirm.title", { count: ids.length })}
        okLabel={t("mail.waiting.confirm.ok")}
        danger
        loading={cancel.isPending}
        onOk={() => {
          setConfirming(false);
          cancel.mutate({ data: { ids } });
        }}
        onCancel={() => {
          setConfirming(false);
        }}
      >
        <p className="pf-flush">{t("mail.waiting.confirm.text")}</p>
      </Dialog>
    </>
  );
}

/** What did not go and why: these rows keep waiting. */
function Failed({ result }: { result: MailMissedQueued }) {
  const { t, i18n } = useTranslation("integrations");
  const words = (code: string) =>
    i18n.exists(`mail.waiting.reason.${code}`, { ns: "integrations" })
      ? t(`mail.waiting.reason.${code}`)
      : t("mail.waiting.reason.other");
  return (
    <Alert
      type="error"
      showIcon
      role="alert"
      message={t("mail.waiting.failedTitle", {
        sent: result.queued,
        failed: result.failed.length,
      })}
      description={
        <ul className="pf-int-list">
          {result.failed.map((failure) => (
            <li key={failure.id}>
              {failure.to_email ? `${failure.to_email} — ` : ""}
              {words(failure.reason)}
            </li>
          ))}
        </ul>
      }
    />
  );
}

function Groups({
  data,
  ticked: isTicked,
  tick,
  now,
}: {
  data: MailMissedList;
  ticked: (item: MailMissedItem) => boolean;
  tick: (ids: number[], on: boolean) => void;
  now: number;
}) {
  const purpose = usePurposeWords();
  // Два кода с одним названием («Письмо») — одна группа: человек различает по словам, не по коду
  const groups = new Map<string, MailMissedItem[]>();
  for (const item of data.items) {
    const title = purpose(item.kind);
    groups.set(title, [...(groups.get(title) ?? []), item]);
  }
  return (
    <>
      {[...groups].map(([title, items]) => {
        const keys = items.map((item) => item.id);
        const ticked = items.filter(isTicked).length;
        return (
          <section key={title} className="pf-int-block" aria-label={title}>
            <Checkbox
              checked={ticked === keys.length}
              indeterminate={ticked > 0 && ticked < keys.length}
              onChange={(event) => {
                tick(keys, event.target.checked);
              }}
            >
              <span className="pf-int-subhead">
                {title} · {keys.length}
              </span>
            </Checkbox>
            <ul className="pf-int-list pf-check-lines" aria-label={title}>
              {items.map((item) => (
                <Row
                  key={item.id}
                  item={item}
                  checked={isTicked(item)}
                  onChange={(on) => {
                    tick([item.id], on);
                  }}
                  now={now}
                />
              ))}
            </ul>
          </section>
        );
      })}
    </>
  );
}

function Row({
  item,
  checked,
  onChange,
  now,
}: {
  item: MailMissedItem;
  checked: boolean;
  onChange: (on: boolean) => void;
  now: number;
}) {
  const { t } = useTranslation("integrations");
  const { date } = useFormat();
  const days = Math.floor((now - Date.parse(item.created_at)) / DAY_MS);
  return (
    <li>
      <Checkbox
        disabled={item.to_email === ""}
        checked={checked}
        onChange={(event) => {
          onChange(event.target.checked);
        }}
      >
        <span className="pf-int-item-title">
          {[item.to_name, item.to_email].filter(Boolean).join(" · ")}
        </span>
        {item.to_email === "" ? (
          <span className="pf-int-sub">{t("mail.waiting.noAddress")}</span>
        ) : item.previous_email ? (
          <span className="pf-int-sub">
            {t("mail.waiting.wasAddress", { email: item.previous_email })}
          </span>
        ) : null}
        {item.link_expired ? (
          <span className="pf-int-sub">{t("mail.waiting.linkExpired")}</span>
        ) : null}
        <span className="pf-int-sub">{item.subject}</span>
        <span className="pf-int-sub">
          {date(item.created_at, "datetime")}
          {days > 0 ? ` · ${t("mail.waiting.age", { count: days })}` : ""}
        </span>
      </Checkbox>
    </li>
  );
}
