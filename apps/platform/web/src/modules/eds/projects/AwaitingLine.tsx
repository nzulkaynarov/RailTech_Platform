import { Button } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

const SHOWN = 3;

/** «Ждём: …» — первые имена и «и ещё N»; полный список открывается кнопкой и в подсказке. */
export function AwaitingLine({ what, names }: { what: string; names: string[] }) {
  const { t } = useTranslation("projects");
  const [open, setOpen] = useState(false);
  if (names.length === 0) {
    return (
      <p className="pf-dec-note pf-proj-awaiting" data-testid="project-awaiting">
        {what}
      </p>
    );
  }
  const long = names.length > SHOWN + 1;
  const shown = long && !open ? names.slice(0, SHOWN) : names;
  return (
    <p
      className="pf-dec-note pf-proj-awaiting"
      data-testid="project-awaiting"
      title={long ? names.join(", ") : undefined}
    >
      {t("card.awaiting.withWho", { what, names: shown.join(", ") })}
      {long ? (
        <>
          {" "}
          <Button
            type="link"
            size="small"
            className="pf-proj-awaiting-more"
            aria-expanded={open}
            onClick={() => {
              setOpen((v) => !v);
            }}
          >
            {open ? t("card.awaiting.fewer") : t("card.awaiting.more", { n: names.length - SHOWN })}
          </Button>
        </>
      ) : null}
    </p>
  );
}
