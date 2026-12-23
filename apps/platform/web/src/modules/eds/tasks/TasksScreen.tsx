import { Alert, Button, Card, Skeleton } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { canEdit, canSee } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { ApiError } from "../../../shared/api/errors";
import type { LetterCard } from "../../../shared/api/generated/model";
import { useGetLetter } from "../../../shared/api/generated/platform-bff";
import { useCrumbTitle } from "../../../shared/lib/crumbTitle";
import { useDocumentTitle } from "../../../shared/lib/useDocumentTitle";
import { useFormat } from "../../../shared/lib/useFormat";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { EmptyState } from "../../../shared/ui/EmptyState";
import { QueryState } from "../../../shared/ui/FormParts";
import { LinkButton } from "../../../shared/ui/LinkButton";
import { PageHeader } from "../../../shared/ui/PageHeader";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { letterPath, letterRef } from "../inbox/api";
import { InstructionsCard, OfficeDecision } from "../inbox/Instructions";
import { useStateLabels } from "../inbox/labels";
import { Attachments } from "../inbox/Parts";
import { ResolutionPanel } from "../inbox/ResolutionPanel";
import { previewText } from "../mail/frameDoc";
import { ClosedBanner } from "./LetterOutcomes";
import { ReplyCard } from "./ReplyBlock";
import { useActor } from "./actor";
import { AcquaintAction, MyInstruction } from "./TaskActions";
import { PageFrame } from "../../../shared/ui/PageFrame";

import "../inbox/inbox.css";
import "../mail/mail.css";
import "../new/new.css";

/** Строк письма до «Показать полностью». */
const BODY_PREVIEW_LINES = 12;

/**
 * Само письмо на экране поручения (решение владельца 2026-11-11): текст из «Почты», сохранённый при регистрации ВХ,
 * и вложения. Нет текста (бумажное письмо или ВХ до 2026-11-11) — краткое содержание.
 */
function LetterBody({ letter }: { letter: LetterCard }) {
  const { t } = useTranslation("letters");
  const [full, setFull] = useState(false);
  const text = letter.body_text ?? "";
  const preview = previewText(text, BODY_PREVIEW_LINES);
  return (
    <Card size="small" title={<h2 className="pf-letters-title">{t("tasks.letter")}</h2>}>
      {text !== "" ? (
        <>
          <pre className="pf-mail-text">{full ? text : preview.shown}</pre>
          {preview.more ? (
            <Button
              type="link"
              aria-expanded={full}
              onClick={() => {
                setFull((prev) => !prev);
              }}
            >
              {t(full ? "tasks.body.collapse" : "tasks.body.showAll")}
            </Button>
          ) : null}
        </>
      ) : (
        <p className="pf-letters-summary">{letter.summary}</p>
      )}
      {letter.files.length > 0 ? (
        <>
          <h3 className="pf-res-subhead">{t("card.files")}</h3>
          <Attachments files={letter.files} />
        </>
      ) : null}
    </Card>
  );
}

/** Задания нет: письмо ждёт резолюции (форма — у того, за кем действие; остальным — у кого письмо), возвращено или исполнено. */
function NoTask({ letter }: { letter: LetterCard }) {
  const { t } = useTranslation("letters");
  const { me } = useAuth();
  if (letter.status === "awaiting_resolution") {
    if (canEdit(me, "eds.inbox"))
      return <ResolutionPanel key={letter.id} letterRef={letterRef(letter.id)} />;
    return (
      <EmptyState
        level={2}
        compact
        title={t("tasks.awaitsResolutionAt.title", { name: letter.addressee.name })}
        text={t("tasks.awaitsResolutionAt.text")}
      />
    );
  }
  if (letter.status === "returned") {
    return (
      <EmptyState
        level={2}
        compact
        title={t("tasks.returnedNoTask.title")}
        text={t("tasks.returnedNoTask.text")}
      />
    );
  }
  return (
    <EmptyState level={2} compact title={t("tasks.noTask.title")} text={t("tasks.noTask.text")} />
  );
}

function Content({ letter }: { letter: LetterCard }) {
  const { t } = useTranslation("letters");
  const { me } = useAuth();
  const actor = useActor();
  const { date } = useFormat();
  const mine = (letter.instructions ?? []).find(
    (i) => i.person.id === actor.id && i.status === "in_work",
  );
  // «Ознакомиться» — только за себя: замещение на ознакомление не распространяется
  const acquaint = (letter.acquaintances ?? []).find(
    (a) => a.person.id === me.id && !a.acknowledged_at,
  );
  const author = letter.office_resolution?.decided_by.id === actor.id;
  const waitsAuthor =
    author &&
    (letter.instructions ?? []).some((i) => i.extensions.some((e) => e.status === "pending"));
  const canOpenCard = canSee(me, { anyOf: ["eds.inbox", "eds.inbox.register"] });
  return (
    <PageFrame layout="registry">
      <div className="pf-letters">
        <PageHeader
          title={t("tasks.title", { number: letter.number })}
          subtitle={letter.subject}
          extra={
            <div className="pf-fp-row">
              {letter.urgent ? (
                <StatusTag kind="urgency" status="urgent">
                  {t("card.urgent")}
                </StatusTag>
              ) : null}
              <StatusTag kind="incoming" status={letter.status} />
              {letter.on_control ? <StatusTag tone="blue">{t("card.onControl")}</StatusTag> : null}
            </div>
          }
        />
        <div className="pf-letters-grid">
          <div className="pf-letters-main">
            {actor.forName ? (
              <Alert type="info" showIcon message={t("tasks.onBehalf", { name: actor.forName })} />
            ) : null}
            <ClosedBanner letter={letter} />
            <LetterBody letter={letter} />
            {mine ? <MyInstruction letter={letter} instruction={mine} /> : null}
            {acquaint ? <AcquaintAction letter={letter} /> : null}
            {!mine && !acquaint && !waitsAuthor ? (
              // Состояние — из статуса и права, как в очереди и в колокольчике: действие за директором — форма здесь же
              <NoTask letter={letter} />
            ) : null}
            <ReplyCard letter={letter} />
            <InstructionsCard letter={letter} />
            <OfficeDecision letter={letter} />
          </div>
          <aside className="pf-letters-side" aria-label={t("tasks.details")}>
            <Card size="small" title={<h2 className="pf-letters-title">{t("tasks.details")}</h2>}>
              <DefinitionList
                items={[
                  {
                    label: t(
                      letter.track === "office"
                        ? "card.fields.correspondent"
                        : "card.fields.client",
                    ),
                    value: letter.sender.name,
                  },
                  { label: t("card.fields.received"), value: date(letter.received_at) },
                  {
                    label: t("card.fields.documentDue"),
                    value: letter.document_due ? date(letter.document_due) : null,
                  },
                  { label: t("card.fields.addressee"), value: letter.addressee.name },
                ]}
              />
              {letter.body_text ? (
                <>
                  <h3 className="pf-res-subhead">{t("card.summary")}</h3>
                  <p className="pf-letters-summary">{letter.summary}</p>
                </>
              ) : null}
              {canOpenCard ? (
                <LinkButton size="small" to={letterPath(letter.number)}>
                  {t("tasks.openCard")}
                </LinkButton>
              ) : null}
            </Card>
          </aside>
        </div>
      </div>
    </PageFrame>
  );
}

/**
 * Рабочий экран поручения (P8b, SPEC-v3 §3.2a п. 3–4): «Мои задачи» → поручение, перенос срока или «Ознакомиться».
 * Исполнитель видит письмо своего поручения даже без раздела «Входящие» — карточку отдаёт BFF (решает EDS).
 */
export function TasksScreen({ objectId }: { objectId?: string | undefined }) {
  const { t } = useTranslation("letters");
  const query = useGetLetter(letterRef(objectId ?? ""), {
    query: { enabled: Boolean(objectId) },
  });
  const labels = useStateLabels();
  useDocumentTitle(t("tasks.title", { number: query.data?.number ?? objectId ?? "" }));
  useCrumbTitle(query.data?.number);
  if (!objectId) {
    return <EmptyState title={t("tasks.noTask.title")} text={t("tasks.noTask.text")} />;
  }
  const error = query.error;
  if (error instanceof ApiError && error.status === 404) {
    return <EmptyState title={t("state.notFound.title")} text={t("state.notFound.text")} />;
  }
  if (query.isPending) {
    return (
      <div className="pf-letters">
        <Skeleton active paragraph={{ rows: 6 }} />
      </div>
    );
  }
  return (
    <QueryState query={query} labels={labels}>
      {(letter) => <Content letter={letter} />}
    </QueryState>
  );
}
