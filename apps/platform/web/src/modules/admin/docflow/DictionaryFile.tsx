import { App, Button } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import type { Dictionary } from "../../../shared/api/generated/model";
import { getExportDictionaryUrl } from "../../../shared/api/generated/platform-bff";
import { downloadFile } from "../../../shared/api/download";
import { ImportWindow } from "../../eds/imports/ImportWindow";

/**
 * «Скачать» и «Загрузить» у справочника (решение владельца 2026-11-11): шаблон — это выгрузка списка. Загрузка идёт
 * общим окном «Импорт» с видом «справочник» (IMPORT-DICT-1, ADR-0034): проверка до записи, итог «было → стало» и номер
 * импорта — там. Файлом грузятся справочники ERP; у справочников EDS и CRM кнопки загрузки нет (следующий срез IMPORT).
 */
export function DictionaryFile({
  dictionary,
  readOnly,
}: {
  dictionary: Dictionary;
  readOnly: boolean;
}) {
  const { t } = useTranslation("letters");
  const { message } = App.useApp();
  const [importing, setImporting] = useState(false);
  const kind = dictionary.kind;
  const download = async () => {
    try {
      await downloadFile(getExportDictionaryUrl(kind, { format: "xlsx" }), `${kind}.xlsx`);
    } catch (failure) {
      void message.error(
        failure instanceof ApiError && failure.message
          ? failure.message
          : t("settings.dict.file.failed"),
      );
    }
  };
  return (
    <>
      <Button onClick={() => void download()}>{t("settings.dict.file.download")}</Button>
      {dictionary.owner === "erp" ? (
        <Button
          disabled={readOnly}
          onClick={() => {
            setImporting(true);
          }}
        >
          {t("settings.dict.file.upload")}
        </Button>
      ) : null}
      {importing ? (
        <ImportWindow
          type="dictionary"
          dictionaryKind={kind}
          onClose={() => {
            setImporting(false);
          }}
        />
      ) : null}
    </>
  );
}
