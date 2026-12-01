import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router";

import { Sheet } from "../../../shared/ui/Sheet";
import { ImportCard } from "./ImportCard";

/** Импорт в боковом окне каркаса (на телефоне — лист на весь экран), как карточка документа. */
export function ImportSheet({ id }: { id: string }) {
  const { t } = useTranslation("imports");
  const [, setParams] = useSearchParams();
  const close = () => {
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.delete("import");
        next.delete("panel");
        return next;
      },
      { replace: true },
    );
  };
  return (
    <Sheet label={t("panel.label")} onClose={close}>
      <ImportCard key={id} id={id} onClose={close} />
    </Sheet>
  );
}
