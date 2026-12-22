import { useTranslation } from "react-i18next";

import { Dialog } from "./Dialog";
import { ErrorNote } from "./FormParts";
import { DefinitionList } from "./DefinitionList";

/** Отзыв приглашения: гасит ссылку и код письма; вошедшего это не касается — для него приостановка доступа. */
export function RevokeInviteConfirm({
  name,
  loading,
  error,
  onOk,
  onCancel,
}: {
  name: string;
  loading?: boolean;
  error?: string | null;
  onOk: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation("ui");
  return (
    <Dialog
      title={t("inviteConfirm.revokeTitle")}
      okLabel={t("inviteConfirm.revokeOk")}
      danger
      loading={loading ?? false}
      onOk={onOk}
      onCancel={onCancel}
    >
      <DefinitionList items={[{ label: t("inviteConfirm.to"), value: name }]} />
      <p className="pf-hint">{t("inviteConfirm.revokeText")}</p>
      <ErrorNote message={error ?? null} />
    </Dialog>
  );
}
