import { Button } from "antd";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { holderNames } from "../../../features/capabilities/holders";

const SHOWN = 3;

/** «Ждём: …» — первые имена и «и ещё N»; полный список открывается кнопкой и в подсказке. */
export function AwaitingLine({
  what,
  names,
  signing = false,
  deputies = [],
  action,
  testId = "project-awaiting",
}: {
  what: string;
  names: string[];
  /** Шаг подписи: «Ждём подпись: <имя>» */
  signing?: boolean;
  /** Кто ставит визу за отсутствующего из `names`: «… или заместитель: <имя>» */
  deputies?: readonly { name: string }[];
  /** Что может сделать этот сотрудник: кнопка, открывающая окно подписи или визы */
  action?: ReactNode;
  testId?: string;
}) {
  const { t } = useTranslation("projects");
  const { t: tc } = useTranslation("capabilities");
  const [open, setOpen] = useState(false);
  const row = (line: ReactNode) =>
    action ? (
      <div className="pf-dec-row">
        {line}
        {action}
      </div>
    ) : (
      line
    );
  if (names.length === 0) {
    return row(
      <p className="pf-dec-note pf-proj-awaiting" data-testid={testId}>
        {what}
      </p>,
    );
  }
  const long = names.length > SHOWN;
  const shown = long && !open ? names.slice(0, SHOWN) : names;
  return row(
    <p
      className="pf-dec-note pf-proj-awaiting"
      data-testid={testId}
      title={long ? names.join(", ") : undefined}
    >
      {signing
        ? t("card.awaiting.signBy", { names: shown.join(", ") })
        : t("card.awaiting.withWho", { what, names: shown.join(", ") })}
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
      {deputies.length > 0
        ? ` ${t("card.awaiting.orDeputy", { names: holderNames(tc, deputies) })}`
        : null}
    </p>,
  );
}
