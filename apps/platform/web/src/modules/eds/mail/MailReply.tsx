import { Alert, App, Button, Card, Checkbox, Select } from "antd";
import { ActionRow } from "../../../shared/ui/FormParts";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import { LinkButton } from "../../../shared/ui/LinkButton";
import type { InboundMail } from "../../../shared/api/generated/model";
import {
  replyInboundMail,
  useGetInboundMailSignature,
} from "../../../shared/api/generated/platform-bff";
import { BodyEditor } from "../../../shared/ui/BodyEditor/BodyEditor";
import {
  type BodyLang,
  type BodyNode,
  bodyLang,
  bodyText,
  emptyDoc,
  toBody,
} from "../../../shared/ui/BodyEditor/bodyModel";
import { SignatureLine } from "../../../shared/ui/SignatureLine";
import { signatureToSend, useSignatureSaving } from "../../../shared/ui/useSignatureSaving";
import { LetterAssist } from "../new/LetterAssist";
import { inWorkByOther, useRefreshMail } from "./mailModel";

const MAX_TEXT = 20000;

/**
 * Ответ из карточки в ту же цепочку. «Ответить» — только отправителю, «Ответить всем» — с копией остальным адресам письма
 * (без самого общего ящика). Текст набирается в том же редакторе и с тем же помощником, что исходящее письмо
 * («Подготовить текст», «Перевести на английский»; помощник — всем сотрудникам); в CRM уходит структурное тело (`body`), и письмо уходит HTML-частью и
 * текстовой частью, собранными из него: заголовки, жирный, курсив, подчёркивание, списки, таблицы и ссылки доходят до
 * получателя. Плоский `text` тут только для проверки «пусто» и счётчика — адрес ссылки в него не входит. Обычный ответ делает письмо «Разобрано: ответ отправлен»; «Ждём ответа» оставляет его в работе.
 */
export function Reply({ mail, reload }: { mail: InboundMail; reload: () => void }) {
  const { t } = useTranslation("letters");
  const { message } = App.useApp();
  const { i18n } = useTranslation();
  const refresh = useRefreshMail();
  const [doc, setDoc] = useState<BodyNode>(emptyDoc());
  // Номер замены текста снаружи (помощник): редактор берёт `doc` целиком, когда он меняется
  const [revision, setRevision] = useState(0);
  const [lang, setLang] = useState<BodyLang>(bodyLang(i18n.language));
  const body = toBody(doc, lang);
  const text = bodyText(body).trim();
  const [awaiting, setAwaiting] = useState(false);
  // «Кому» — явно (Zendesk, Help Scout): по умолчанию отправитель корня цепочки, список — адреса цепочки.
  const [chosen, setChosen] = useState<string | null>(null);
  const to = chosen !== null && mail.reply_options.includes(chosen) ? chosen : mail.reply_to;
  const [pending, setPending] = useState<"one" | "all" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const copy = mail.reply_all_copy;
  const closed = mail.status === "done" || mail.status === "spam";
  // Письмо, из которого заведён лид (или которое к нему присоединилось), отвечается в переписке лида: одно поле ответа
  // (в очереди остаётся и присоединённое письмо с файлами: его лид — `mail.lead`, не итог «Разобрано»)
  const lead = mail.lead_joined
    ? mail.lead
    : mail.status === "done"
      ? (mail.result?.lead ?? null)
      : null;
  const signature = useGetInboundMailSignature(
    mail.id,
    { to },
    { query: { enabled: !lead && !closed } },
  );
  const signatureSaving = useSignatureSaving();
  const send = async (all: boolean) => {
    setPending(all ? "all" : "one");
    setError(null);
    try {
      await replyInboundMail(mail.id, {
        body,
        to,
        reply_all: all,
        awaiting,
        ...signatureToSend(signature),
      });
      setDoc(emptyDoc());
      setRevision((n) => n + 1);
      void message.success(t(awaiting ? "mail.reply.sentAwaiting" : "mail.reply.sent"));
      await refresh();
      reload();
    } catch (failure) {
      const reason = failure instanceof ApiError ? failure.message : String(failure);
      setError(t("mail.actions.failed", { reason }));
      if (inWorkByOther(failure)) reload();
    } finally {
      setPending(null);
    }
  };
  if (lead) {
    return (
      <Card size="small">
        <LinkButton
          type="primary"
          to={`/crm/leads?lead=${lead.number}&panel=open&tab=dialog&reply=1`}
        >
          {t("mail.reply.inLead")}
        </LinkButton>
      </Card>
    );
  }
  if (closed) return null;
  return (
    <Card size="small" title={<h2 className="pf-letters-title">{t("mail.reply.title")}</h2>}>
      <div className="pf-mail-actions">
        <label htmlFor="mail-reply-to">{t("mail.reply.to")}</label>
        <Select
          id="mail-reply-to"
          value={to}
          options={mail.reply_options.map((value) => ({ value, label: value }))}
          onChange={setChosen}
        />
        <span className="pf-mail-reply-label">{t("mail.reply.label")}</span>
        <BodyEditor
          id="mail-reply-text"
          label={t("mail.reply.label")}
          value={doc}
          revision={revision}
          onChange={setDoc}
        />
        <LetterAssist
          value={doc}
          lang={lang}
          subject={mail.subject}
          recipient={to}
          incoming={mail.text}
          onReplace={(next, nextLang) => {
            setDoc(next);
            setLang(nextLang);
            setRevision((n) => n + 1);
          }}
        />
        <Checkbox
          checked={awaiting}
          onChange={(event) => {
            setAwaiting(event.target.checked);
          }}
        >
          {t("mail.reply.awaiting")}
        </Checkbox>
        <p className="pf-hint pf-mail-what">{t("mail.reply.what")}</p>
        {copy.length > 0 ? (
          <p className="pf-hint pf-mail-what">{t("mail.reply.copy", { list: copy.join(", ") })}</p>
        ) : null}
        <div>
          <ActionRow>
            <Button
              loading={pending === "one"}
              disabled={!text || text.length > MAX_TEXT || pending !== null || signatureSaving}
              onClick={() => void send(false)}
            >
              {t("mail.reply.send")}
            </Button>
            <Button
              loading={pending === "all"}
              disabled={
                !text ||
                text.length > MAX_TEXT ||
                copy.length === 0 ||
                pending !== null ||
                signatureSaving
              }
              onClick={() => void send(true)}
            >
              {t("mail.reply.sendAll")}
            </Button>
          </ActionRow>
          <div className="pf-sigline-under">
            <SignatureLine
              preview={signature.data}
              failed={signature.isError}
              to={[to]}
              about={{ kind: "inbound_mail", id: String(mail.id) }}
            />
          </div>
        </div>
        {error ? <Alert type="error" showIcon role="alert" message={error} /> : null}
      </div>
    </Card>
  );
}
