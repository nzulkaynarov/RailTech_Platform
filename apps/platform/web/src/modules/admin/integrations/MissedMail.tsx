import { Button, Checkbox, Skeleton } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { MailMissedItem, MailMissedList } from "../../../shared/api/generated/model";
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

/**
 * «Письма ждут отправки» (СЦ-3): что, кому и каким каналом уйдёт. Все строки отмечены; «Отправить» и «Не отправлять»
 * берут только отмеченные письма, которые человек видел. Список читается один раз и сам под рукой не меняется.
 */
export function MissedMail({ from, onClose }: { from: string; onClose: () => void }) {
  const { t } = useTranslation("integrations");
  const notify = useNotify();
  const refresh = useRefreshIntegrations();
  const list = useListMissedMail({
    query: { staleTime: Infinity, gcTime: 0, refetchOnWindowFocus: false },
  });
  const [unticked, setUnticked] = useState<ReadonlySet<number>>(new Set());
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
        done(t("mail.missedQueued", { count: out.queued }));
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
  const ids = (list.data?.items ?? []).map((item) => item.id).filter((id) => !unticked.has(id));
  const tick = (keys: number[], on: boolean) => {
    const next = new Set(unticked);
    for (const key of keys) {
      if (on) next.delete(key);
      else next.add(key);
    }
    setUnticked(next);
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
          send.mutate({ data: { ids } });
        }}
        onCancel={onClose}
        error={<ErrorNote error={send.error ?? cancel.error} />}
      >
        <p className="pf-hint pf-flush">{t("mail.waiting.channel", { from })}</p>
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
          <Groups data={list.data} unticked={unticked} tick={tick} now={now} />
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

function Groups({
  data,
  unticked,
  tick,
  now,
}: {
  data: MailMissedList;
  unticked: ReadonlySet<number>;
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
        const ticked = keys.filter((key) => !unticked.has(key)).length;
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
                  checked={!unticked.has(item.id)}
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
        checked={checked}
        onChange={(event) => {
          onChange(event.target.checked);
        }}
      >
        <span className="pf-int-item-title">
          {item.to_name ? `${item.to_name} · ${item.to_email}` : item.to_email}
        </span>
        <span className="pf-int-sub">{item.subject}</span>
        <span className="pf-int-sub">
          {date(item.created_at, "datetime")}
          {days > 0 ? ` · ${t("mail.waiting.age", { count: days })}` : ""}
        </span>
      </Checkbox>
    </li>
  );
}
