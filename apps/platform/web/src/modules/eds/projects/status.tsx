import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import type { ProjectActRef, ProjectContract } from "../../../shared/api/generated/model";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { actStateKey, signingStep } from "./model";

/**
 * Статусы документов проекта словами SPEC-v3 §2.4 (слова — `projects:status.*`), цвет — общая карта `STATUS_TONE`
 * (`shared/lib/statuses`, UX-2b). Слова договора, счёта и акта здесь — полный набор D2-5 (в `dictionary` для них прежняя,
 * более короткая карта); неизвестное слово (BFF опередил фронт) показывается как есть нейтральным тегом.
 */
type Kind = "contract" | "invoice" | "act";

export function ProjectStatusTag({
  kind,
  status,
  children,
}: {
  kind: Kind;
  status: string;
  /** Своё слово вместо словарного («Проект · у клиента») */
  children?: ReactNode;
}) {
  const { t } = useTranslation("projects");
  return (
    <StatusTag kind={kind} status={status}>
      {children ?? t(`status.${kind}.${status}`, { defaultValue: status })}
    </StatusTag>
  );
}

/** Тег договора: «Проект» не отправленный — шаг пути подписи; «Проект» у клиента на согласовании редакции — «На согласовании у клиента» (словарь §3), а не «Черновик». */
export function ContractStatusTag({
  contract,
}: {
  contract: {
    status: string;
    sent_to_client?: boolean;
    client_reachable?: boolean | null;
    signing_state?: ProjectContract["signing_state"];
  };
}) {
  const { t } = useTranslation("projects");
  // ДОГОВОР-ПОДПИСЬ: не отправленный клиенту проект называет шаг пути подписи, а не «Черновик» (`signing_state` ERP)
  const step =
    contract.status === "project" && !contract.sent_to_client
      ? signingStep(contract.signing_state)
      : null;
  // Клиент согласовал редакцию, а подпись нашей стороны уже есть: «Ожидает подписания» было бы неправдой — ждём подписи клиента
  const agreedSigned =
    (contract.status === "client_agreed" || contract.status === "issued_at_operator") &&
    signingStep(contract.signing_state) === "signed";
  const atClient =
    contract.status === "project" &&
    contract.sent_to_client === true &&
    contract.client_reachable !== false;
  return (
    <ProjectStatusTag kind="contract" status={contract.status}>
      {agreedSigned
        ? t("status.contract.signed_ours")
        : atClient
          ? t("status.contract.at_client")
          : step === null
            ? undefined
            : t(`status.contract.${step === "signed" ? "signed_ours" : step}`)}
    </ProjectStatusTag>
  );
}

/** Тег акта: цвет — по статусу ERP, слово — по факту скана (`actStateKey`). */
export function ActStatusTag({ act }: { act: Pick<ProjectActRef, "status" | "has_scan"> }) {
  const { t } = useTranslation("projects");
  const key = actStateKey(act);
  return (
    <ProjectStatusTag kind="act" status={act.status}>
      {t(`status.act.${key}`, { defaultValue: act.status })}
    </ProjectStatusTag>
  );
}

export function QuoteAcceptedTag() {
  const { t } = useTranslation("projects");
  return (
    <StatusTag kind="quote" status="accepted">
      {t("status.quote.accepted")}
    </StatusTag>
  );
}
