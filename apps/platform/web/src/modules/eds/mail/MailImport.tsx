import { Alert, Button } from "antd";
import { useTranslation } from "react-i18next";

import { canEdit } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import type { InboundMail } from "../../../shared/api/generated/model";
import { importInboundMail } from "../../../shared/api/generated/platform-bff";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { canOpenReview, reviewPath } from "../imports/importPath";
import { useMailRun } from "./useMailRun";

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
        <p className="pf-mail-what">
          {number ? t("mail.import.done", { number }) : t("mail.import.waiting")}
        </p>
        <div className="pf-fp-row">
          {number && canOpenReview(me) ? (
            <LinkButton to={reviewPath(mail.import_id)}>{t("mail.import.open")}</LinkButton>
          ) : null}
          {number ? null : <Button onClick={reload}>{t("mail.refresh")}</Button>}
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
