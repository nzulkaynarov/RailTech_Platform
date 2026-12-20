import "../../../shared/ui/leadLetter.css";
import { Alert, App, Button, Input, Segmented, Select, Tag } from "antd";
import { ApiError } from "../../../shared/api/errors";
import { useId, useRef, useState } from "react";
import type { TextAreaRef } from "antd/es/input/TextArea";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import { takeLineText } from "../common/TakeLine";

import { useAuth } from "../../../app/auth/useAuth";
import type { ConversationCard } from "../../../shared/api/generated/model";
import {
  useAssistCrmReply,
  useGetCrmThread,
  useListCrmReplyTemplates,
  useNoteCrmLead,
  useReplyCrmLead,
} from "../../../shared/api/generated/platform-bff";
import { BodyEditor } from "../../../shared/ui/BodyEditor/BodyEditor";
import {
  type BodyLang,
  type BodyNode,
  bodyLang,
  bodyText,
  emptyDoc,
  paragraphOf,
  toBody,
} from "../../../shared/ui/BodyEditor/bodyModel";
import { LetterAssist } from "../../eds/new/LetterAssist";
import { useRefreshMessages } from "./actions";
import { type SendFailure, actionError, sendFailure } from "./labels";
import { PAGE_SIZE, fillTemplate } from "./logic";
import { ReplyState } from "./ReplyState";
import { newMessageKey } from "./sla";

import "../../eds/new/new.css";

export type ComposerMode = "self" | "note";

/**
 * Поле ответа: «От себя» (уходит клиенту в канал его последнего сообщения — Telegram или кабинет, CHAT-1; подпись под
 * полем говорит куда) или «Заметка команде» (клиенту не уходит), шаблоны и «Подсказать
 * ответ» (ИИ через CRM; текст вставляется в поле, отправляет человек). Ключ повтора создаётся на черновик и меняется вместе
 * с текстом: «Повторить» после «Telegram не ответил» шлёт тот же ключ — CRM не продублирует сообщение, а текст остаётся
 * в поле до успешной отправки.
 *
 * Ответ по почте (`reply_via = email`, MAIL-ED2) набирается в том же редакторе и с тем же помощником («Подготовить текст»,
 * «Перевести на английский»), что исходящее письмо и ответ на входящее: письмо уходит с оформлением, а ссылки не теряют
 * адреса. Telegram, кабинет и «Заметка команде» — простое поле, как раньше.
 */
/** Почему поле ответа закрыто: «заберите» — только там, где «Взять» есть; иначе называем, кто может ответить (RESP-1) */
function blockedReason(t: TFunction, card: ConversationCard): string {
  if (card.my?.take) return t("composer.takeFirst");
  const names = (card.my?.who_can ?? []).map((person) => person.name);
  if (card.assigned && names.length > 0) {
    return t("composer.ledByWho", { name: card.assigned.name, names: names.join(", ") });
  }
  if (card.assigned) return t("composer.ledBy", { name: card.assigned.name });
  return t("composer.readOnly");
}

export function Composer({ card }: { card: ConversationCard }) {
  const { t } = useTranslation(["messages", "leads"]);
  const { me } = useAuth();
  const { message } = App.useApp();
  const refresh = useRefreshMessages();
  const fieldId = useId();
  const hintId = useId();
  const [chosen, setMode] = useState<ComposerMode>("self");
  const area = useRef<TextAreaRef>(null);
  // CH-1: канал ответа решает CRM; отвечать некуда — поля «От себя» нет, остаётся «Заметка команде».
  const via = card.reply_via ?? null;
  const mode: ComposerMode = via ? chosen : "note";
  // Канал, который экран показал: CRM откажет, если к отправке он уже другой (409 `reply_channel_changed`)
  const shownVia = via === "telegram" || via === "cabinet" || via === "email" ? via : undefined;
  const [text, setText] = useState("");
  // Редактор — только для письма клиенту: в мессенджере оформления нет, заметка — простой текст
  const rich = mode === "self" && via === "email";
  const { i18n } = useTranslation();
  const [doc, setDoc] = useState<BodyNode>(emptyDoc());
  const [revision, setRevision] = useState(0);
  const [lang, setLang] = useState<BodyLang>(bodyLang(i18n.language));
  const letter = toBody(doc, lang);
  const filled = rich ? bodyText(letter).trim() !== "" : text.trim() !== "";
  const [key, setKey] = useState(newMessageKey);
  const [failed, setFailed] = useState<SendFailure | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // Копия ответа по почте (CONV-1): по умолчанию — адреса последнего письма клиента, каждый можно убрать
  const [dropped, setDropped] = useState<string[]>([]);
  const copy = (card.reply_cc ?? []).filter((address) => !dropped.includes(address));
  // Тот же запрос, что у ленты (общий кэш): последнее письмо клиента — контекст помощника ответа по почте
  const thread = useGetCrmThread(card.lead, { limit: PAGE_SIZE }, { query: { enabled: rich } });
  const incoming = thread.data?.items.filter((m) => m.author === "lead").at(-1)?.text ?? "";
  const templates = useListCrmReplyTemplates({ query: { staleTime: 60_000 } });

  const touched = () => {
    // Итог прежней отправки неизвестен: правленый текст уйдёт новым сообщением — говорим об этом прямо.
    if (failed?.unknown) setNotice(t("composer.editAfterUnknown"));
    setKey(newMessageKey());
    setFailed(null);
  };
  const edit = (value: string) => {
    setText(value);
    touched();
  };
  const editDoc = (next: BodyNode) => {
    setDoc(next);
    touched();
  };
  const done = (note: string) => {
    setText("");
    setDoc(emptyDoc());
    setRevision((n) => n + 1);
    setKey(newMessageKey());
    setFailed(null);
    setNotice(null);
    void message.success(note);
    refresh();
  };

  const reply = useReplyCrmLead({
    mutation: {
      onSuccess: () => {
        done(t("composer.sent"));
      },
      onError: (error) => {
        setFailed(sendFailure(t, error, via));
        // Канал сменился, пока набирали: карточка перечитывается, поле покажет, куда уйдёт ответ теперь
        if (error instanceof ApiError && error.details["reason"] === "reply_channel_changed") {
          refresh();
        }
      },
    },
  });
  const note = useNoteCrmLead({
    mutation: {
      onSuccess: () => {
        done(t("composer.noteSaved"));
      },
      onError: (error) => {
        setFailed({ text: actionError(t, error), retry: false });
      },
    },
  });
  const assist = useAssistCrmReply({
    mutation: {
      onSuccess: (data) => {
        setText(data.text);
        setKey(newMessageKey());
        setFailed(null);
        setNotice(
          data.notice ? t(`composer.assistNotice.${data.notice}`) : t("composer.assistDone"),
        );
      },
      onError: (error) => {
        setNotice(actionError(t, error));
      },
    },
  });

  // Поле ответа открывает ответ CRM (`my.reply`, RESP-1): первый ответ свободному лиду берёт его сам, отдельного «Взять» нет
  const blocked = mode === "self" && card.my?.reply !== true;
  const replyLine = takeLineText(t, card.my?.take_notice, card.my?.take_asks_phone);
  const blockedHint = blockedReason(t, card);
  const busy = reply.isPending || note.isPending;
  const send = () => {
    if (!filled || busy) return;
    setFailed(null);
    if (rich)
      reply.mutate({
        lead: card.lead,
        data: { body: letter, client_message_id: key, cc: copy, via },
      });
    else if (mode === "note") note.mutate({ lead: card.lead, data: { text: text.trim() } });
    else
      reply.mutate({
        lead: card.lead,
        data: { text: text.trim(), client_message_id: key, via: shownVia },
      });
  };

  return (
    <form
      className={rich ? "pf-msg-composer pf-msg-composer--rich" : "pf-msg-composer"}
      onSubmit={(event) => {
        event.preventDefault();
        send();
      }}
    >
      {via ? null : (
        <ReplyState
          card={card}
          onLogCall={() => {
            if (!text.trim()) setText(t("composer.callDraft"));
            area.current?.focus();
          }}
        />
      )}
      <div className="pf-msg-composer-bar">
        {via ? (
          <Segmented<ComposerMode>
            aria-label={t("composer.mode")}
            value={mode}
            onChange={(value) => {
              setMode(value);
              setFailed(null);
            }}
            options={[
              { value: "self", label: t("composer.self") },
              { value: "note", label: t("composer.note") },
            ]}
          />
        ) : null}
        {mode === "self" && !blocked ? (
          <div className="pf-msg-composer-tools">
            <Select
              aria-label={t("composer.templates")}
              placeholder={t("composer.templatesPlaceholder")}
              value={null}
              size="small"
              style={{ minWidth: 180 }}
              showSearch
              optionFilterProp="label"
              loading={templates.isPending}
              options={(templates.data?.items ?? []).map((tpl) => ({
                value: tpl.id,
                label: tpl.title,
              }))}
              onChange={(id: number | null) => {
                const tpl = templates.data?.items.find((x) => x.id === id);
                if (!tpl) return;
                const filledText = fillTemplate(tpl.text, card.language, card.name, me.name);
                if (rich) {
                  editDoc({ type: "doc", content: filledText.split("\n\n").map(paragraphOf) });
                  setRevision((n) => n + 1);
                } else edit(filledText);
              }}
            />
            {rich ? null : (
              <Button
                size="small"
                loading={assist.isPending}
                onClick={() => {
                  assist.mutate({
                    lead: card.lead,
                    data: text.trim() ? { mode: "improve", text: text.trim() } : { mode: "draft" },
                  });
                }}
              >
                {t("composer.assist")}
              </Button>
            )}
          </div>
        ) : null}
      </div>
      {rich ? (
        <span className="pf-msg-composer-label">{t("composer.selfLabel")}</span>
      ) : (
        <label htmlFor={fieldId} className="pf-msg-composer-label">
          {mode === "self" ? t("composer.selfLabel") : t("composer.noteLabel")}
        </label>
      )}
      {rich ? (
        <>
          <BodyEditor
            id={fieldId}
            label={t("composer.selfLabel")}
            value={doc}
            revision={revision}
            disabled={blocked}
            describedBy={hintId}
            onChange={editDoc}
          />
          {copy.length ? (
            <div className="pf-msg-composer-cc">
              <span>{t("composer.copy")}</span>
              {copy.map((address) => (
                <Tag
                  key={address}
                  closable={!blocked}
                  closeIcon={<span aria-label={t("composer.copyRemove", { address })}>×</span>}
                  onClose={() => {
                    setDropped((prev) => [...prev, address]);
                    touched();
                  }}
                >
                  {address}
                </Tag>
              ))}
            </div>
          ) : null}
          {!blocked ? (
            <LetterAssist
              value={doc}
              lang={lang}
              subject={card.lead}
              recipient={card.contacts.email ?? ""}
              incoming={incoming}
              onReplace={(next, nextLang) => {
                setDoc(next);
                setLang(nextLang);
                setRevision((n) => n + 1);
                touched();
              }}
            />
          ) : null}
        </>
      ) : (
        <Input.TextArea
          id={fieldId}
          ref={area}
          value={text}
          autoSize={{ minRows: 2, maxRows: 6 }}
          maxLength={4000}
          disabled={blocked}
          aria-describedby={hintId}
          onChange={(event) => {
            edit(event.target.value);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) send();
          }}
        />
      )}
      {mode === "self" && !blocked && replyLine ? (
        <p className="pf-hint" data-testid="client-gets-reply">
          {replyLine}
        </p>
      ) : null}
      <div className="pf-msg-composer-foot">
        <span
          id={hintId}
          className={mode === "note" ? "pf-msg-hint pf-msg-hint--note" : "pf-msg-hint"}
        >
          {blocked
            ? blockedHint
            : mode === "self"
              ? via === "email"
                ? t("composer.selfHintEmail", { email: card.contacts.email ?? "" })
                : t(via === "cabinet" ? "composer.selfHintCabinet" : "composer.selfHint")
              : t("composer.noteHint")}
        </span>
        <Button type="primary" htmlType="submit" loading={busy} disabled={blocked || !filled}>
          {mode === "self" ? t("composer.send") : t("composer.save")}
        </Button>
      </div>
      {notice ? (
        <p className="pf-msg-notice" role="status">
          {notice}
        </p>
      ) : null}
      {failed && !busy ? (
        <Alert
          type="error"
          showIcon
          role="alert"
          message={failed.text}
          action={
            failed.retry ? (
              <Button size="small" danger onClick={send}>
                {t("composer.retry")}
              </Button>
            ) : undefined
          }
        />
      ) : null}
    </form>
  );
}
