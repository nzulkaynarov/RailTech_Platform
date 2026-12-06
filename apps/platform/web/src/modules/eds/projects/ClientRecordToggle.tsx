import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { ProjectCard } from "../../../shared/api/generated/model";
import { ActionToggle } from "../../../shared/ui/FormParts";
import { RecordRemarksForm } from "./ClientRecordForms";

/** «Записать замечания клиента» (КЛИЕНТ-ЗАМЕЧАНИЯ): кнопка раскрывает форму; после записи карточка меняется и кнопка уходит. */
export function ClientRecordToggle({
  objectId,
  busy,
  onRecorded,
}: {
  objectId: string;
  busy: boolean;
  onRecorded: (card: ProjectCard) => void;
}) {
  const { t } = useTranslation("projects");
  const [open, setOpen] = useState(false);
  return (
    <ActionToggle
      label={t("contract.record.remarks.open")}
      open={open}
      hideWhenOpen
      disabled={busy}
      onToggle={setOpen}
    >
      <RecordRemarksForm
        objectId={objectId}
        busy={busy}
        onRecorded={onRecorded}
        onCancel={() => {
          setOpen(false);
        }}
      />
    </ActionToggle>
  );
}
