import { Button } from "antd";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import type { ClientReceives, ProjectContract } from "../../../shared/api/generated/model";
import { useFormat } from "../../../shared/lib/useFormat";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { ActionRow } from "../../../shared/ui/FormParts";
import { OriginalDialog } from "./SignerDialogs";

/**
 * Подписано на бумаге вне системы (OBL-1): кнопка «Внести подписанный оригинал», пока договор не подписан, и — после —
 * кто подписал и кто внёс. Это отдельное действие: настройка позже может его выключить.
 */
export function PaperOriginalBlock({
  objectId,
  contract,
  before,
  receives,
}: {
  objectId: string;
  contract: ProjectContract;
  /** Шаг перед оригиналом («На подпись») — в одном ряду с ним: одна ширина и один порядок */
  before?: ReactNode;
  /** «Клиенту уйдёт» после «Внести подписанный оригинал» */
  receives?: ClientReceives | null | undefined;
}) {
  const { t } = useTranslation("projects");
  const { date } = useFormat();
  const [open, setOpen] = useState(false);
  const paper = contract.paper_original;
  const may = contract.original_actions?.includes("record_original") ?? false;
  if (!paper && !may && !before) return null;
  return (
    <section className="pf-dec-brief" aria-label={t("signer.originalTitle")}>
      {paper ? (
        <>
          <DefinitionList
            items={[
              {
                label: t("signer.fields.signer"),
                value: [
                  paper.signer_name,
                  paper.signer_position,
                  paper.signer_without_account ? t("signer.offSystem") : "",
                ]
                  .filter(Boolean)
                  .join(" · "),
              },
              {
                label: t("signer.fields.signedOn"),
                value: paper.signed_on ? date(paper.signed_on) : null,
              },
              {
                label: t("signer.fields.recordedBy"),
                value: [
                  paper.recorded_by,
                  paper.recorded_at ? date(paper.recorded_at, "datetime") : "",
                ]
                  .filter(Boolean)
                  .join(" · "),
              },
            ]}
          />
          {paper.visas_skipped ? <p className="pf-hint">{t("signer.visasSkipped")}</p> : null}
        </>
      ) : null}
      {may || before ? (
        <ActionRow long>
          {before}
          {may ? (
            <Button
              onClick={() => {
                setOpen(true);
              }}
            >
              {t("signer.recordOriginal")}
            </Button>
          ) : null}
        </ActionRow>
      ) : null}
      {open ? (
        <OriginalDialog
          objectId={objectId}
          clientScanOnly={contract.signed_by_us === true}
          receives={receives}
          onDone={() => {
            setOpen(false);
          }}
          onCancel={() => {
            setOpen(false);
          }}
        />
      ) : null}
    </section>
  );
}
