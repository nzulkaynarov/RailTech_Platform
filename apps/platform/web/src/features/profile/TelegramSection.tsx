import { useQueryClient } from "@tanstack/react-query";
import { Alert, App, Button, Modal, QRCode } from "antd";
import { useTranslation } from "react-i18next";

import type { Profile } from "../../shared/api/generated/model";
import {
  getGetProfileQueryKey,
  useDeleteTelegramLink,
} from "../../shared/api/generated/platform-bff";
import { ActionRow } from "../../shared/ui/FormParts";
import { profileErrorText } from "./errors";
import { Section } from "./Section";
import { useTelegramBinding } from "./useTelegramBinding";
import { confirmFooter } from "../../shared/ui/footerOrder";

/**
 * «Telegram для уведомлений»: сотрудник привязывает сам. Кнопка выпускает одноразовую ссылку `t.me/<бот>?start=…` на 10
 * минут, окно показывает её кнопкой и QR и опрашивает профиль, пока бот не подтвердит привязку (или срок не выйдет).
 */
export function TelegramSection({ profile }: { profile: Profile }) {
  const { t } = useTranslation("profile");
  const { message, modal } = App.useApp();
  const queryClient = useQueryClient();
  const { ticket, expired, create, refresh, issue, drop } = useTelegramBinding({
    linked: profile.telegram.linked,
    onLinked: () => {
      void message.success(t("telegram.doneLinked"));
    },
  });
  const unlink = useDeleteTelegramLink({
    mutation: {
      onSuccess: (next) => {
        queryClient.setQueryData(getGetProfileQueryKey(), next);
        refresh();
        void message.success(t("telegram.unlinked"));
      },
    },
  });

  const linked = profile.telegram.linked;
  const username = profile.telegram.username;
  const status = linked
    ? username
      ? t("telegram.linkedAs", { name: username })
      : t("telegram.linked")
    : t("telegram.notLinked");
  const error = create.isError
    ? profileErrorText(t, "telegram", create.error)
    : unlink.isError
      ? profileErrorText(t, "telegram", unlink.error)
      : null;

  const confirmUnlink = () => {
    modal.confirm({
      footer: confirmFooter,
      title: t("telegram.unlinkTitle"),
      content: t("telegram.unlinkText"),
      okText: t("telegram.unlinkConfirm"),
      cancelText: t("telegram.unlinkCancel"),
      okButtonProps: { danger: true },
      onOk: () =>
        unlink.mutateAsync().then(
          () => undefined,
          () => undefined,
        ),
    });
  };

  return (
    <Section title={t("telegram.title")} lead={t("telegram.lead")} testId="profile-telegram">
      <p>
        <strong>{status}</strong>
      </p>
      {error ? <Alert type="error" showIcon role="alert" message={error} /> : null}
      <ActionRow>
        {linked ? (
          <Button onClick={confirmUnlink} loading={unlink.isPending}>
            {t("telegram.unlink")}
          </Button>
        ) : (
          <Button loading={create.isPending} onClick={issue}>
            {t("telegram.link")}
          </Button>
        )}
      </ActionRow>

      <Modal
        open={ticket !== null}
        title={t("telegram.modalTitle")}
        onCancel={drop}
        destroyOnHidden
        width={360}
        footer={<Button onClick={drop}>{t("telegram.close")}</Button>}
      >
        {ticket ? (
          <div className="pf-profile-qr">
            <p style={{ margin: 0 }}>{t("telegram.step1")}</p>
            {expired ? (
              <>
                <Alert type="info" showIcon message={t("telegram.expired")} />
                <Button loading={create.isPending} onClick={issue}>
                  {t("telegram.again")}
                </Button>
              </>
            ) : (
              <>
                <div role="img" aria-label={t("telegram.qrLabel")}>
                  {/* Имя картинке даёт обёртка; сам svg для скринридера скрыт (он без подписи) */}
                  <div aria-hidden="true">
                    <QRCode type="svg" value={ticket.url} size={176} bordered={false} />
                  </div>
                </div>
                <Button type="primary" href={ticket.url} target="_blank" rel="noopener noreferrer">
                  {t("telegram.open")}
                </Button>
                <p className="pf-hint" style={{ margin: 0 }}>
                  {t("telegram.step2")}
                </p>
                <p className="pf-hint" role="status" style={{ margin: 0 }}>
                  {t("telegram.waiting")} {t("telegram.validFor")}
                </p>
              </>
            )}
          </div>
        ) : null}
      </Modal>
    </Section>
  );
}
