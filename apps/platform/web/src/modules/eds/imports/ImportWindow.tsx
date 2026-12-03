import { useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Input } from "antd";
import { type DragEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { useViewport } from "../../../app/shell/useViewport";
import type { ImportDetail } from "../../../shared/api/generated/model";
import {
  useGetEdsImport,
  useGetEdsImportCounts,
  useRegisterEdsImport,
} from "../../../shared/api/generated/platform-bff";
import { actionReason } from "../../../shared/api/actionError";
import { ApiError } from "../../../shared/api/errors";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { Dialog } from "../../../shared/ui/Dialog";
import { FilePicker } from "../../../shared/ui/FileField";
import { ImportStateTag } from "./ImportStateTag";
import { importPath } from "./importPath";

import "./imports.css";

/** Предел EDS: 25 МБ на файл (`PAYLOAD_TOO_LARGE`); большой файл не уходит в сеть зря. */
export const MAX_IMPORT_BYTES = 25 * 1024 * 1024;

/** Ширина окна «Импорт» — по макету владельца (доска 149): зона перетаскивания и подсказка в одну строку. */
const IMPORT_WINDOW_WIDTH = 768;

type Step = { kind: "pick" } | { kind: "paste" } | { kind: "done"; result: ImportDetail };

/**
 * Окно «Импорт» (ИМП-1г, ADR-0034, макет доска 149): перетащить файл или письмо, «Выбрать файл» или «вставить текст».
 * После загрузки — номер, файл, состояние, ссылка на строку архива и подсказка о повторе (не запрет). Закрыть можно на
 * любом шаге: загрузка, уже отправленная в EDS, продолжается и попадает в архив.
 */
export function ImportWindow({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation("imports");
  const { mobile } = useViewport();
  const queryClient = useQueryClient();
  const register = useRegisterEdsImport();
  const counts = useGetEdsImportCounts();
  const [step, setStep] = useState<Step>({ kind: "pick" });
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const textId = useId();

  const send = async (data: { file: File } | { text: string }) => {
    setError(null);
    try {
      const result = await register.mutateAsync({ data });
      void queryClient.invalidateQueries({
        predicate: (query) => String(query.queryKey[0]).startsWith("/api/v1/eds/imports"),
      });
      setText("");
      setStep({ kind: "done", result });
    } catch (caught) {
      setError(
        caught instanceof ApiError && caught.status === 415
          ? t("errors.unsupported")
          : actionReason(t, caught, "imports"),
      );
    }
  };

  const pick = (files: readonly File[]) => {
    const file = files[0];
    if (!file) return;
    if (file.size > MAX_IMPORT_BYTES) {
      setError(t("errors.payload"));
      return;
    }
    void send({ file });
  };

  const onDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
    pick(Array.from(event.dataTransfer.files));
  };

  const waiting = counts.data?.waiting ?? 0;
  const busy = register.isPending;

  return (
    <Dialog
      title={
        step.kind === "done"
          ? t("window.doneTitle", { number: step.result.number })
          : t("window.title")
      }
      footer={null}
      onCancel={onClose}
      width={mobile ? undefined : IMPORT_WINDOW_WIDTH}
    >
      <div className="pf-import-body">
        {step.kind === "done" ? (
          <ImportDone
            result={step.result}
            onAnother={() => {
              setStep({ kind: "pick" });
            }}
            onClose={onClose}
          />
        ) : step.kind === "paste" ? (
          <div className="pf-import-paste">
            <label htmlFor={textId} className="pf-import-label">
              {t("window.pasteLabel")}
            </label>
            <Input.TextArea
              id={textId}
              autoFocus
              rows={8}
              value={text}
              placeholder={t("window.pastePlaceholder")}
              onChange={(event) => {
                setText(event.target.value);
              }}
            />
            <div className="pf-import-actions">
              <Button
                type="primary"
                loading={busy}
                disabled={text.trim() === ""}
                onClick={() => {
                  void send({ text });
                }}
              >
                {t("window.send")}
              </Button>
              <Button
                type="link"
                onClick={() => {
                  setError(null);
                  setStep({ kind: "pick" });
                }}
              >
                {t("window.back")}
              </Button>
            </div>
          </div>
        ) : (
          <div
            role="group"
            aria-label={t("window.dropTitle")}
            className={dragging ? "pf-import-drop pf-import-drop--active" : "pf-import-drop"}
            onDragOver={(event) => {
              event.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => {
              setDragging(false);
            }}
            onDrop={onDrop}
          >
            <p className="pf-import-drop-title">
              {dragging ? t("window.dropActive") : t("window.dropTitle")}
            </p>
            <p className="pf-hint pf-import-drop-text">{t("window.dropText")}</p>
            <FilePicker
              loading={busy}
              disabled={busy}
              inputLabel={t("window.choose")}
              onPick={pick}
              trigger={
                <Button type="primary" loading={busy} disabled={busy}>
                  {busy ? t("window.uploading") : t("window.choose")}
                </Button>
              }
            />
            <Button
              type="link"
              disabled={busy}
              onClick={() => {
                setError(null);
                setStep({ kind: "paste" });
              }}
            >
              {t("window.pasteLink")}
            </Button>
          </div>
        )}
        {error ? <Alert type="error" showIcon={false} message={error} role="alert" /> : null}
        <div className="pf-import-foot">
          <span className="pf-hint">
            {waiting > 0 ? t("window.waiting", { count: waiting }) : null}
          </span>
          <Link to="/eds/imports" className="pf-focusable" onClick={onClose}>
            {t("window.archive")}
          </Link>
        </div>
      </div>
    </Dialog>
  );
}

function ImportDone({
  result,
  onAnother,
  onClose,
}: {
  result: ImportDetail;
  onAnother: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation("imports");
  const duplicate = result.duplicate_of;
  // Состояние в окне не застывает на «Разбирается»: пока ERP читает файл, окно спрашивает реестр, как карточка архива.
  const live = useGetEdsImport(result.id, {
    query: { refetchInterval: (q) => (q.state.data?.state === "parsing" ? 3000 : false) },
  });
  const state = live.data?.state ?? result.state;
  return (
    <div className="pf-import-done">
      <DefinitionList
        items={[
          { label: t("window.doneFile"), value: result.file?.name ?? t("textName") },
          { label: t("window.doneState"), value: <ImportStateTag state={state} /> },
        ]}
      />
      {duplicate ? (
        <Alert
          type="info"
          showIcon={false}
          message={
            <>
              {t("window.duplicate", { number: duplicate.number })}{" "}
              <Link to={importPath(duplicate.id)} className="pf-focusable" onClick={onClose}>
                {t("window.openDuplicate")}
              </Link>
            </>
          }
        />
      ) : null}
      <div className="pf-import-actions">
        <Link to={importPath(result.id)} className="pf-focusable" onClick={onClose}>
          {t("window.openRow")}
        </Link>
        <Button onClick={onAnother}>{t("window.another")}</Button>
      </div>
    </div>
  );
}
