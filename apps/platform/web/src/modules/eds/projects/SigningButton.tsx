import { App, Button, Tooltip } from "antd";
import { useTranslation } from "react-i18next";

import type { ProjectSigningInKind } from "../../../shared/api/generated/model";
import { useRequestEdsProjectSigning } from "../../../shared/api/generated/platform-bff";
import { useDeniedReason } from "../../../features/capabilities/useDeniedReason";
import { projectRef } from "./api";
import { useActionError } from "./errors";
import { useApplyCard } from "./useProjectMutations";

/** «На подпись»: документ уходит шагом «Подписать» уполномоченному в EDS (SIGN-4, ADR-0024). */
export function SigningButton({
  objectId,
  kind,
  documentId,
  holders = [],
}: {
  objectId: string;
  kind: ProjectSigningInKind;
  documentId: number;
  /** Кто в компании может отправить документ на визы (ERP, `who_can.request_signing`): имена в причине у закрытой кнопки */
  holders?: readonly { name: string }[];
}) {
  const { t } = useTranslation("projects");
  const { message } = App.useApp();
  const apply = useApplyCard(objectId);
  // Отправка на подпись — действие раздела «Проекты» (полный доступ), как проверяет BFF; ERP проверяет ещё и вид документа:
  // для счёта нужен полный «Операции · Финансы» (`finance.invoice`). Без права кнопка закрыта, а не тихо отказывает (403).
  const projectsDenied = useDeniedReason("eds.projects", "full");
  const paymentsDenied = useDeniedReason("eds.payments", "full");
  const denied = projectsDenied ?? (kind === "invoice" ? paymentsDenied : null);
  const fail = useActionError(t("signing.failed"));
  const request = useRequestEdsProjectSigning({
    mutation: {
      onSuccess: (card) => {
        apply(card);
        // Договор: итог «на визах» уже сказан на карточке (блокировка с ролями, слово шага) — второго сообщения о том же нет
        if (kind !== "contract") void message.success(t("signing.sent"));
      },
      onError: fail,
    },
  });
  if (denied !== null) {
    // КОНТРАКТ-РОЛИ (ui-standard §15.8): причина — видимой строкой, а не только в подсказке (на телефоне её нет); с именами,
    // если ERP их назвал: «Отправляет на визы: …», иначе — слова о том, какой возможности не хватает
    const names = holders.map((h) => h.name).join(", ");
    return (
      <>
        <Tooltip title={denied} trigger={["hover", "focus"]}>
          <span className="pf-signing-denied" tabIndex={0} role="group" aria-label={denied}>
            <Button size="small" disabled>
              {t("signing.action")}
            </Button>
          </span>
        </Tooltip>
        <span className="pf-hint pf-signing-why" data-testid="signing-why">
          {names === "" ? denied : t("signing.deniedBy", { names })}
        </span>
      </>
    );
  }
  return (
    <Button
      size="small"
      loading={request.isPending}
      onClick={() => {
        request.mutate({ ref: projectRef(objectId), data: { kind, document_id: documentId } });
      }}
    >
      {t("signing.action")}
    </Button>
  );
}
