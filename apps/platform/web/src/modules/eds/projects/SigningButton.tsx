import { App, Button, Tooltip } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { holderNames } from "../../../features/capabilities/holders";

import { SigningBlockNote } from "../../../features/signing-block/SigningBlockNote";
import type {
  ProjectSigner,
  ProjectSigningInKind,
  SigningBlock,
  ClientReceives,
} from "../../../shared/api/generated/model";
import { useRequestEdsProjectSigning } from "../../../shared/api/generated/platform-bff";
import { useDeniedReason } from "../../../features/capabilities/useDeniedReason";
import { projectRef } from "./api";
import { ApiError } from "../../../shared/api/errors";
import { Dialog } from "../../../shared/ui/Dialog";
import { useActionError } from "./errors";
import { OffSystemDialog, OriginalDialog, SignerChoiceDialog } from "./SignerDialogs";
import { useApplyCard } from "./useProjectMutations";

/** Коды отказа ERP, для которых вместо кнопки есть что сказать (`signing_refusal`): что делать или чего ждать. */
export function signingHintKey(kind: "invoice" | "act" | "contract", refusal: string | undefined) {
  if (refusal === "CONTRACT_REMARK_OPEN") return "card.documents.remarkOpen" as const;
  if (refusal === "AGREED_EDITION_OUTSIDE") return "card.documents.agreedOutside" as const;
  if (refusal === "ALREADY_REQUESTED") return "card.documents.onSignature" as const;
  // Подпись договора названа его статусом и словом шага; у акта, подписанного только нами, метка остаётся «Выставлен»
  if (refusal === "NOT_ISSUED")
    return kind === "act"
      ? ("card.documents.signAfterReissue" as const)
      : ("card.documents.signAfterIssue" as const);
  if (refusal === "ALREADY_SIGNED" && kind !== "contract")
    return "card.documents.alreadySigned" as const;
  return null;
}

/** «На подпись»: документ уходит шагом «Подписать» уполномоченному в EDS (SIGN-4, ADR-0024). */
export function SigningButton({
  objectId,
  kind,
  documentId,
  holders = [],
  canRecordOriginal = false,
  note,
  originalReceives,
  size = "small",
}: {
  objectId: string;
  kind: ProjectSigningInKind;
  documentId: number;
  /** Кто в компании может отправить документ на визы (ERP, `who_can.request_signing`): имена в причине у закрытой кнопки */
  holders?: readonly { name: string }[];
  /** ERP отдал действие `record_original` (`contract.original_actions`): иначе пути «внести оригинал» нет */
  canRecordOriginal?: boolean;
  /** «Клиенту уйдёт» в окне оригинала, открытом отсюда */
  originalReceives?: ClientReceives | null | undefined;
  /** Причина отказа уже названа один раз над строками (`id` — её абзац): под кнопкой не повторяется */
  note?: { id: string; text: string } | undefined;
  /** `middle` — в ряду кнопок блока (договор, акт), `small` — в строке документа */
  size?: "small" | "middle";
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
  // OBL-1b: подписать вправе несколько человек или только человек без учётной записи — окно вместо текста отказа
  const [dialog, setDialog] = useState<"choose" | "offSystem" | "original" | null>(null);
  const [signers, setSigners] = useState<readonly ProjectSigner[]>([]);
  // SIGN-DEPUTY-2: nobody can sign because the signer is replaced — why, who fixes it, what to do
  const [block, setBlock] = useState<SigningBlock | null>(null);
  const request = useRequestEdsProjectSigning({
    mutation: {
      onSuccess: (card) => {
        apply(card);
        // Договор: итог «на визах» уже сказан на карточке (блокировка с ролями, слово шага) — второго сообщения о том же нет
        if (kind !== "contract") void message.success(t("signing.sent"));
      },
      onError: (error) => {
        const reason = error instanceof ApiError ? error.details["reason"] : null;
        if (error instanceof ApiError && typeof reason === "string") {
          const list = error.details["signers"];
          const stalled = error.details["block"];
          if (reason === "signer_absent" && typeof stalled === "object" && stalled !== null) {
            setBlock(stalled as SigningBlock);
            return;
          }
          if (reason === "signer_choice_required" || reason === "signing_off_system") {
            setSigners(Array.isArray(list) ? (list as ProjectSigner[]) : []);
            setDialog(reason === "signer_choice_required" ? "choose" : "offSystem");
            return;
          }
        }
        fail(error);
      },
    },
  });
  if (denied !== null) {
    // КОНТРАКТ-РОЛИ (ui-standard §15.8): причина — видимой строкой, а не только в подсказке (на телефоне её нет); с именами,
    // если ERP их назвал: «Отправляет на визы: …», иначе — слова о том, какой возможности не хватает
    const names = holderNames(t, holders);
    const reason = note?.text ?? denied;
    // Одна связь с причиной: строка под счетами уже на экране — ссылаемся на неё, иначе причина — имя обёртки
    const why = note ? { "aria-describedby": note.id } : { "aria-label": reason };
    return (
      <>
        <Tooltip title={reason} trigger={["hover", "focus"]}>
          {/* внешний span — для `Tooltip`: он ставит прямому потомку свой `aria-describedby` и затёр бы нашу связь */}
          <span>
            <span className="pf-signing-denied" tabIndex={0} role="group" {...why}>
              <Button size={size} disabled>
                {t("signing.action")}
              </Button>
            </span>
          </span>
        </Tooltip>
        {note ? null : (
          <span className="pf-hint pf-signing-why" data-testid="signing-why">
            {names === "" ? denied : t("signing.deniedBy", { names })}
          </span>
        )}
      </>
    );
  }
  const send = (signerId?: number) => {
    request.mutate({
      ref: projectRef(objectId),
      data: {
        kind,
        document_id: documentId,
        ...(signerId === undefined ? {} : { signer_crm_user_id: signerId }),
      },
    });
  };
  const original =
    kind === "contract" && canRecordOriginal
      ? () => {
          setDialog("original");
        }
      : undefined;
  const close = () => {
    setDialog(null);
  };
  return (
    <>
      <Button
        size={size}
        loading={request.isPending}
        onClick={() => {
          send();
        }}
      >
        {t("signing.action")}
      </Button>
      {dialog === "choose" ? (
        <SignerChoiceDialog
          signers={signers}
          busy={request.isPending}
          onChoose={(id) => {
            close();
            send(id);
          }}
          onOriginal={original}
          onCancel={close}
        />
      ) : null}
      {block === null ? null : (
        <Dialog
          title={t("signing.action")}
          onCancel={() => {
            setBlock(null);
          }}
        >
          <SigningBlockNote key={block.signer.id} block={block} />
        </Dialog>
      )}
      {dialog === "offSystem" ? <OffSystemDialog onOriginal={original} onCancel={close} /> : null}
      {dialog === "original" ? (
        <OriginalDialog
          objectId={objectId}
          receives={originalReceives}
          onDone={() => {
            close();
            void message.success(t("signer.originalDone"));
          }}
          onCancel={close}
        />
      ) : null}
    </>
  );
}
