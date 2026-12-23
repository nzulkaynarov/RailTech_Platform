import { type ReactNode, useEffect } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { canEdit } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import type { LetterCard } from "../../../shared/api/generated/model";
import { useGetLetter } from "../../../shared/api/generated/platform-bff";
import { useFormat } from "../../../shared/lib/useFormat";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { QueryState } from "../../../shared/ui/FormParts";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { DecisionSlot } from "../decision/DecisionSlot";
import { Attachments } from "./Parts";
import { LetterIntake } from "./LetterIntake";
import { useViewport } from "../../../app/shell/useViewport";
import { letterPath, letterRef, tasksPath } from "./api";
import { clearDraft } from "./draft";
import { OfficeResolutionForm } from "./OfficeResolutionForm";
import { ResolutionForm } from "./ResolutionForm";
import { useStateLabels } from "./labels";

function Brief({ letter }: { letter: LetterCard }) {
  const { t } = useTranslation("letters");
  const { mobile } = useViewport();
  const { date } = useFormat();
  return (
    <section className="pf-res-brief" aria-label={letter.number}>
      <div className="pf-res-brief-head">
        <h3 className="pf-fp-title">{letter.number}</h3>
        <StatusTag kind="incoming" status={letter.status} />
      </div>
      <p className="pf-res-subject">{letter.subject}</p>
      {/* ВХОД-1: в боковом окне — вверху; на телефоне лист «Резолюция» держит кнопки внизу, действия — в карточке */}
      {mobile ? null : <LetterIntake letter={letter} />}
      <DefinitionList
        items={[
          {
            label: t(
              letter.track === "office" ? "panel.brief.correspondent" : "panel.brief.client",
            ),
            value: letter.sender.name,
          },
          ...(letter.request
            ? [{ label: t("panel.brief.request"), value: letter.request.number }]
            : []),
          { label: t("panel.brief.received"), value: date(letter.received_at) },
        ]}
      />
      <h4 className="pf-res-subhead">{t("panel.brief.summary")}</h4>
      <p className="pf-res-summary">{letter.summary}</p>
      {letter.files.length > 0 ? (
        <>
          <h4 className="pf-res-subhead">{t("panel.brief.files")}</h4>
          <Attachments files={letter.files} />
        </>
      ) : null}
      <Link className="pf-focusable pf-res-open" to={letterPath(letter.number)}>
        {t("panel.briefOpen")}
      </Link>
    </section>
  );
}

function PanelBody({
  letter,
  variant,
  brief,
  onDone,
}: {
  letter: LetterCard;
  variant: "panel" | "sheet";
  brief: boolean;
  onDone?: () => void;
}) {
  const { t } = useTranslation("letters");
  const { me } = useAuth();
  const canResolve = canEdit(me, "eds.inbox");
  const canDraft = canEdit(me, "eds.inbox.register");
  // Путь резолюции решает EDS (P8b): письмо по заявке клиента — «расчёт по зонам», остальное — три типа с поручениями.
  const office = letter.track === "office";
  // Письмо уже решено, возвращено или отклонено (в том числе другим): черновик ему не нужен.
  useEffect(() => {
    if (letter.status !== "awaiting_resolution") clearDraft(me.id, letter.id);
  }, [letter.status, letter.id, me.id]);
  const done = onDone ? { onDone } : {};
  let body: ReactNode;
  if (letter.status === "awaiting_resolution" && canResolve && office) {
    body = <OfficeResolutionForm letter={letter} mode="resolve" variant={variant} {...done} />;
  } else if (letter.status === "awaiting_resolution" && canResolve) {
    body = <ResolutionForm letter={letter} variant={variant} {...done} />;
  } else if (letter.status === "awaiting_resolution" && canDraft && office) {
    // Делопроизводитель готовит проект резолюции: директор утвердит его одним нажатием (SPEC-v3 §3.2a п. 1).
    body = <OfficeResolutionForm letter={letter} mode="draft" variant={variant} {...done} />;
  } else if (letter.status === "awaiting_resolution") {
    body = (
      <EmptyState
        level={3}
        compact
        title={t("panel.awaitingReadOnly.title")}
        text={t("panel.awaitingReadOnly.text")}
      />
    );
  } else if (office && letter.office_resolution) {
    body = (
      <EmptyState
        level={3}
        compact
        title={t(`dictionary:status.incoming.${letter.status}`)}
        text={t("panel.decidedOffice.text")}
        action={
          <Link className="pf-focusable" to={tasksPath(letter.id)}>
            {t("panel.openTask")}
          </Link>
        }
      />
    );
  } else if (brief) {
    body = (
      <EmptyState
        level={3}
        compact
        title={t("panel.decided.title")}
        text={t("panel.decided.text")}
      />
    );
  } else {
    // На карточке итог резолюции — блок «Решение» и статус в шапке (ЕД-7)
    body = null;
  }
  return (
    <div className="pf-res-panel pf-letters">
      {brief ? <Brief letter={letter} /> : null}
      {body}
    </div>
  );
}

/** Содержимое вкладки «Резолюция»: письмо по `ref` (id или номер), форма для директора, пояснение остальным. */
export function ResolutionPanel({
  letterRef: ref,
  brief = false,
  variant = "panel",
  onDone,
}: {
  letterRef: string;
  brief?: boolean;
  variant?: "panel" | "sheet";
  onDone?: () => void;
}) {
  const query = useGetLetter(letterRef(ref));
  const labels = useStateLabels();
  return (
    <QueryState query={query} labels={labels} level={3} compact>
      {(letter) => (
        <PanelBody
          key={letter.id}
          letter={letter}
          variant={variant}
          brief={brief}
          {...(onDone ? { onDone } : {})}
        />
      )}
    </QueryState>
  );
}

function SheetTitle({ letterRef: ref }: { letterRef: string }) {
  const { t } = useTranslation("letters");
  const query = useGetLetter(letterRef(ref));
  return (
    <>{query.data ? t("panel.sheetTitle", { number: query.data.number }) : t("panel.sheetLabel")}</>
  );
}

/** Где живёт «Резолюция» в списке: вкладка окна, на телефоне — лист (общий `DecisionSlot`); на карточке — центр (ЕД-7). */
export function ResolutionSlot({
  letterRef: ref,
  brief = false,
}: {
  letterRef: string;
  brief?: boolean;
}) {
  const { t } = useTranslation("letters");
  return (
    <DecisionSlot
      tab="resolution"
      sheet="resolution"
      title={<SheetTitle key={ref} letterRef={ref} />}
      label={t("panel.sheetLabel")}
      closeLabel={t("panel.sheetClose")}
    >
      {(variant, onDone) => (
        <ResolutionPanel
          key={ref}
          letterRef={ref}
          brief={brief}
          variant={variant}
          {...(onDone ? { onDone } : {})}
        />
      )}
    </DecisionSlot>
  );
}
