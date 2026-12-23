import { Alert, Button } from "antd";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { canEdit } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import type { InboundMail } from "../../../shared/api/generated/model";
import { importInboundMail, useGetEdsImport } from "../../../shared/api/generated/platform-bff";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { canOpenReview, reviewPath } from "../imports/importPath";
import { GIVE_UP_MS, POLL_MS } from "./mailModel";
import { useMailRun } from "./useMailRun";

/** «Открыть проверку» письма: окно открывает ERP (`can_review` импорта); пока ответа нет — по правам раздела. */
function ReviewLink({ importId, assigneeMine }: { importId: string; assigneeMine: boolean }) {
  const { t } = useTranslation("letters");
  const { me } = useAuth();
  const query = useGetEdsImport(importId, { query: { retry: false, staleTime: 60_000 } });
  const canReview = query.data?.can_review ?? canOpenReview(me, assigneeMine);
  if (!canReview) return null;
  return <LinkButton to={reviewPath(importId)}>{t("mail.import.open")}</LinkButton>;
}

function NumberPending({ reload }: { reload: () => void }) {
  const { t } = useTranslation("letters");
  const [gaveUp, setGaveUp] = useState(false);
  // `reload` меняется при каждой перерисовке: таймеры от него не зависят, иначе минута никогда бы не истекла
  const latest = useRef(reload);
  useEffect(() => {
    latest.current = reload;
  });
  useEffect(() => {
    const poll = setInterval(() => {
      latest.current();
    }, POLL_MS);
    const giveUp = setTimeout(() => {
      clearInterval(poll);
      setGaveUp(true);
    }, GIVE_UP_MS);
    return () => {
      clearInterval(poll);
      clearTimeout(giveUp);
    };
  }, []);
  return (
    <>
      {gaveUp ? (
        <Alert type="error" showIcon role="alert" message={t("mail.import.timeout")} />
      ) : (
        <p className="pf-mail-what" role="status">
          {t("mail.import.waiting")}
        </p>
      )}
      <div className="pf-fp-row">
        <Button onClick={reload}>{t("mail.refresh")}</Button>
      </div>
    </>
  );
}

/**
 * «Импорт» у письма (ИМП-4, ADR-0034 §4 п. 5): письмо с вложениями уходит в единый импорт действием сотрудника —
 * оригиналы хранит реестр, распознаёт общая служба, итог проверяют в окне импорта. Само письмо в импорт не уходит.
 * После нажатия вместо кнопки — номер импорта и «Открыть проверку»: окно проверки этого импорта.
 */
export function MailImport({
  mail,
  reload,
  showButton,
}: {
  mail: InboundMail;
  reload: () => void;
  showButton: boolean;
}) {
  const { t } = useTranslation("letters");
  const { me } = useAuth();
  const { run, pending, error } = useMailRun(reload);
  if (mail.import_id) {
    const number = mail.import_number;
    return (
      <section aria-labelledby="mail-import-title" className="pf-mail-actions">
        <h3 id="mail-import-title" className="pf-res-subhead">
          {t("mail.import.title")}
        </h3>
        {number ? (
          <p className="pf-mail-what">{t("mail.import.done", { number })}</p>
        ) : (
          <NumberPending reload={reload} />
        )}
        <div className="pf-fp-row">
          {number ? (
            <ReviewLink
              key={mail.import_id}
              importId={mail.import_id}
              assigneeMine={mail.assignee != null && String(mail.assignee.id) === me.id}
            />
          ) : null}
        </div>
      </section>
    );
  }
  if (!showButton || !canEdit(me, "eds.inbox.register")) return null;
  return (
    <section aria-labelledby="mail-import-title" className="pf-mail-actions">
      <h3 id="mail-import-title" className="pf-res-subhead">
        {t("mail.import.title")}
      </h3>
      <div>
        <Button
          loading={pending}
          onClick={() =>
            void run(async () => {
              await importInboundMail(mail.id);
              return t("mail.import.sent");
            }, reload)
          }
        >
          {t("mail.import.button")}
        </Button>
      </div>
      {error ? <Alert type="error" showIcon role="alert" message={error} /> : null}
    </section>
  );
}
