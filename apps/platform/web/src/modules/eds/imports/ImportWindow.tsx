import { useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Input, Radio } from "antd";
import { type DragEvent, useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router";

import { useViewport } from "../../../app/shell/useViewport";
import type { ImportDetail, ImportTypes } from "../../../shared/api/generated/model";
import {
  getDownloadImportPriceTemplateUrl,
  getExportDictionaryUrl,
  getGetEdsImportCountsQueryKey,
  getListEdsImportsQueryKey,
  useGetEdsImport,
  useGetEdsImportCounts,
  useListEdsImportTypes,
  useRegisterEdsImport,
} from "../../../shared/api/generated/platform-bff";
import { actionReason } from "../../../shared/api/actionError";
import { downloadFile } from "../../../shared/api/download";
import { ApiError } from "../../../shared/api/errors";
import { DefinitionList } from "../../../shared/ui/DefinitionList";
import { Dialog } from "../../../shared/ui/Dialog";
import { FilePicker } from "../../../shared/ui/FileField";
import { ImportStateTag } from "./ImportStateTag";
import { typeLabel } from "./params";
import { importPath, reviewPath } from "./importPath";

import "./imports.css";

/** Предел EDS: 25 МБ на файл (`PAYLOAD_TOO_LARGE`); большой файл не уходит в сеть зря. */
export const MAX_IMPORT_BYTES = 25 * 1024 * 1024;

/** Ширина окна «Импорт» — по макету владельца (доска 149): зона перетаскивания и подсказка в одну строку. */
const IMPORT_WINDOW_WIDTH = 768;

/** Форматы словами; справочник файлом читается только по шаблону — таблицей */
function formatsOf(data: ImportTypes | undefined, type: string | undefined): string {
  return (data?.formats ?? [])
    .filter((ext) => type !== "dictionary" || ext === "xlsx")
    .map((ext) => ext.toUpperCase())
    .join(", ");
}

type Step = { kind: "pick" } | { kind: "paste" } | { kind: "done"; result: ImportDetail };

/**
 * Окно «Импорт» (ИМП-1г, ADR-0034, макет доска 149): перетащить файл или письмо, «Выбрать файл» или «вставить текст».
 * После загрузки — номер, файл, состояние, ссылка на строку архива и подсказка о повторе (не запрет). Закрыть можно на
 * любом шаге: загрузка, уже отправленная в EDS, продолжается и попадает в архив.
 */
export function ImportWindow({
  onClose,
  type,
  supplier,
  dictionaryKind,
}: {
  onClose: () => void;
  /** Тип документа, выбранный заранее экраном-источником (прайс каталога — `price_list`); без него — по таблице */
  type?: string;
  /** Поставщик, известный экрану-источнику: окно проверки подставит его в шапку */
  supplier?: { id: string; name: string };
  /** Вид справочника, с экрана которого открыто окно (`type="dictionary"`): проверка подставит его сама */
  dictionaryKind?: string;
}) {
  const { t, i18n } = useTranslation("imports");
  const { mobile } = useViewport();
  const queryClient = useQueryClient();
  const register = useRegisterEdsImport();
  const counts = useGetEdsImportCounts();
  // Типы, которые этому сотруднику можно регистрировать (одна карта на BFF): без «Импорта» тип обязателен
  const types = useListEdsImportTypes();
  // Без «Импорта» тип обязателен: при нескольких своих разделах человек называет его сам
  const [picked, setPicked] = useState<string | null>(null);
  const typeFor = async (): Promise<string | undefined> => {
    if (type) return type;
    const list = types.data ?? (await types.refetch()).data;
    return list && !list.any ? (picked ?? list.types[0]) : undefined;
  };
  const choices = !type && types.data && !types.data.any ? types.data.types : [];
  const formats = formatsOf(types.data, type);
  const [step, setStep] = useState<Step>({ kind: "pick" });
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const textId = useId();

  const send = async (data: { file: File } | { text: string }) => {
    setError(null);
    try {
      const chosen = await typeFor();
      const result = await register.mutateAsync({
        data,
        ...(chosen ? { params: { type: chosen } } : {}),
      });
      void queryClient.invalidateQueries({
        predicate: (query) => String(query.queryKey[0]).startsWith("/api/v1/eds/imports"),
      });
      setText("");
      setStep({ kind: "done", result });
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 415) {
        // список форматов — тот же, что называет окно; он мог прийти уже после выбора файла
        const list = formatsOf(types.data ?? (await types.refetch()).data, type);
        setError(
          list ? t("errors.unsupportedFormats", { formats: list }) : t("errors.unsupported"),
        );
        return;
      }
      setError(actionReason(t, caught, "imports"));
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
            supplier={supplier}
            dictionaryKind={dictionaryKind}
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
            {types.data ? (
              <p className="pf-hint pf-import-drop-text">
                {t("window.dropText", {
                  // тип, выбранный экраном-источником, называется сам: справочник в общем списке сервера не значится
                  types: (type ? [type] : types.data.types)
                    .map((code) => typeLabel(t, code))
                    .join(", "),
                  formats,
                })}
              </p>
            ) : null}
            {choices.length > 1 ? (
              <Radio.Group
                aria-label={t("window.typeLabel")}
                value={picked ?? choices[0]}
                options={choices.map((code) => ({ value: code, label: typeLabel(t, code) }))}
                onChange={(event) => {
                  setPicked(event.target.value as string);
                }}
              />
            ) : null}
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
            {type === "dictionary" && dictionaryKind ? (
              <Button
                type="link"
                onClick={() => {
                  void downloadFile(
                    getExportDictionaryUrl(dictionaryKind, { format: "xlsx" }),
                    `${dictionaryKind}.xlsx`,
                  ).catch(() => {
                    setError(t("window.templateError"));
                  });
                }}
              >
                {t("window.template")}
              </Button>
            ) : null}
            {type === "price_list" ? (
              <Button
                type="link"
                onClick={() => {
                  void downloadFile(
                    getDownloadImportPriceTemplateUrl(),
                    "price-template.xlsx",
                    // the template speaks the interface language, not the browser's
                    { "Accept-Language": i18n.language.slice(0, 2) },
                  ).catch(() => {
                    setError(t("window.templateError"));
                  });
                }}
              >
                {t("window.template")}
              </Button>
            ) : null}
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
  supplier,
  dictionaryKind,
  onAnother,
  onClose,
}: {
  result: ImportDetail;
  supplier?: { id: string; name: string } | undefined;
  dictionaryKind?: string | undefined;
  onAnother: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation("imports");
  const navigate = useNavigate();
  const duplicate = result.duplicate_of;
  // Состояние в окне не застывает на «Разбирается»: пока ERP читает файл, окно спрашивает реестр, как карточка архива.
  const live = useGetEdsImport(result.id, {
    query: { refetchInterval: (q) => (q.state.data?.state === "parsing" ? 3000 : false) },
  });
  const state = live.data?.state ?? result.state;
  // Файл прочитан — «Ждут проверки» и архив меняются только сейчас, а не в момент загрузки
  const queryClient = useQueryClient();
  useEffect(() => {
    if (state === "parsing") return;
    void queryClient.invalidateQueries({ queryKey: getGetEdsImportCountsQueryKey() });
    void queryClient.invalidateQueries({ queryKey: getListEdsImportsQueryKey() });
  }, [state, queryClient]);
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
        {state === "awaiting_review" && live.data?.can_review !== false ? (
          <Button
            type="primary"
            href={reviewPath(result.id)}
            onClick={(event) => {
              event.preventDefault();
              onClose();
              void navigate(reviewPath(result.id), {
                state: supplier ? { supplier } : dictionaryKind ? { dictionaryKind } : undefined,
              });
            }}
          >
            {t("window.openReview")}
          </Button>
        ) : null}
        <Link to={importPath(result.id)} className="pf-focusable" onClick={onClose}>
          {t("window.openRow")}
        </Link>
        <Button onClick={onAnother}>{t("window.another")}</Button>
      </div>
    </div>
  );
}
