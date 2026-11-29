import { Button } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useQueryClient } from "@tanstack/react-query";

import {
  getGetCatalogSupplierQueryKey,
  useConfirmSupplierOffers,
} from "../../../shared/api/generated/platform-bff";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { Dialog } from "../../../shared/ui/Dialog";
import { ErrorNote } from "../../../shared/ui/FormParts";
import { useErrorText } from "../stock/api";
import { emptySource, sourceReady } from "../stock/partnerSource";
import { SourceFields } from "../stock/PartnerSource";

/**
 * «Подтвердить актуальность» за партнёра (ПАРТНЁР-ЗА-1): партнёр сообщил, что цены действуют, письмом, звонком, в
 * мессенджере или на бумаге. Выбранные цены или все; свежесть считается так же, как после подтверждения в кабинете.
 */
export function ConfirmOffersDialog({
  supplierId,
  offerIds,
  onClose,
  onDone,
}: {
  supplierId: string;
  /** Выбранные цены; пусто — все цены партнёра */
  offerIds: readonly string[];
  onClose: () => void;
  onDone: () => void;
}) {
  const { t } = useTranslation("catalog");
  const notify = useNotify();
  const queryClient = useQueryClient();
  const errorText = useErrorText();
  const [source, setSource] = useState(emptySource());
  const [touched, setTouched] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const confirm = useConfirmSupplierOffers({
    mutation: {
      onSuccess: (result) => {
        void queryClient.invalidateQueries({ queryKey: getGetCatalogSupplierQueryKey(supplierId) });
        notify.success(
          result.expired > 0
            ? t("offers.confirmedExpired", { n: result.confirmed, expired: result.expired })
            : t("offers.confirmed", { n: result.confirmed }),
        );
        onDone();
      },
      onError: (error) => {
        setFailure(errorText(error));
      },
    },
  });
  const submit = () => {
    setTouched(true);
    if (!sourceReady(source) || source.channel === null) return;
    setFailure(null);
    confirm.mutate({
      id: supplierId,
      data: {
        ...(offerIds.length > 0 ? { offer_ids: [...offerIds] } : {}),
        channel: source.channel,
        from_name: source.from.trim(),
        occurred_on: source.date,
      },
    });
  };
  return (
    <Dialog
      open
      title={t("offers.confirmTitle")}
      onCancel={onClose}
      footer={[
        <Button key="cancel" onClick={onClose}>
          {t("cancel")}
        </Button>,
        <Button key="ok" type="primary" loading={confirm.isPending} onClick={submit}>
          {t("offers.confirmSubmit")}
        </Button>,
      ]}
    >
      <p className="pf-hint">
        {offerIds.length > 0
          ? t("offers.confirmScopePicked", { n: offerIds.length })
          : t("offers.confirmScopeAll")}
      </p>
      <SourceFields value={source} touched={touched} onChange={setSource} />
      <ErrorNote message={failure} />
    </Dialog>
  );
}
