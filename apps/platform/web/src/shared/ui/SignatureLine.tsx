import { useQueryClient } from "@tanstack/react-query";
import { Button, Popover, Radio } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { canEdit } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import type { SignaturePreview, SignatureSet } from "../api/generated/model";
import { useChooseMailSignature } from "../api/generated/platform-bff";
import { ErrorNote } from "./FormParts";
import { ChevronDownIcon } from "./lucide";

import "./signature-line.css";

/**
 * Строка «Подпись» под «Отправить» и в окне «Отправка» (SIG-3): какой набор получит письмо и переключатель в одно нажатие,
 * без подтверждения. Набор, строки обоих наборов и правило — ответ сервера (`preview`), экран их не считает. Выбор
 * запоминается за адресами получателей.
 */
export function SignatureLine({
  preview,
  failed = false,
  to,
  disabled = false,
  label = true,
}: {
  preview: SignaturePreview | undefined;
  /** Подпись не прочиталась: письмо всё равно подпишет сервер */
  failed?: boolean;
  to: readonly string[];
  disabled?: boolean;
  /** Слово «Подпись:» перед переключателем (в окне «Отправка» его даёт сама строка) */
  label?: boolean;
}) {
  const { t } = useTranslation("ui");
  const { me } = useAuth();
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const choose = useChooseMailSignature({
    mutation: {
      // Все открытые строки «Подпись» перечитываются: переписка с этим адресом могла быть открыта и в другом месте
      onSuccess: () =>
        client.invalidateQueries({
          predicate: (query) => String(query.queryKey[0]).endsWith("signature"),
        }),
    },
  });
  if (failed) return <span className="pf-hint">{t("signatureLine.unavailable")}</span>;
  if (!preview) return null;
  const shown: SignatureSet = choose.isPending
    ? choose.variables.data.signature_set
    : preview.selected;
  const name = (set: SignatureSet) => t(`signatureLine.sets.${set}`);
  const pick = (set: SignatureSet) => {
    setOpen(false);
    if (set !== shown) choose.mutate({ data: { to: [...to], signature_set: set } });
  };
  const content = (
    <div className="pf-sigline-pop">
      <Radio.Group
        className="pf-sigline-options"
        aria-label={t("signatureLine.label")}
        value={shown}
      >
        {preview.options.map((option) => (
          <Radio
            key={option.signature_set}
            value={option.signature_set}
            className="pf-sigline-option"
            onClick={() => {
              pick(option.signature_set);
            }}
          >
            <span className="pf-sigline-title">
              {name(option.signature_set)}
              {option.signature_set === preview.by_rule ? (
                <span className="pf-sigline-rule">{t("signatureLine.byRule")}</span>
              ) : null}
            </span>
            <span className="pf-sigline-block">
              {option.name ? <span className="pf-sigline-name">{option.name}</span> : null}
              {option.lines.map((line) => (
                <span key={line}>{line}</span>
              ))}
              {!option.name && option.lines.length === 0 ? (
                <span>{t("signatureLine.empty")}</span>
              ) : null}
            </span>
          </Radio>
        ))}
      </Radio.Group>
      <div className="pf-sigline-foot">
        <span>{t("signatureLine.remembered")}</span>
        {canEdit(me, "admin") ? (
          <Link className="pf-focusable" to="/admin/templates?tab=signature">
            {t("signatureLine.settings")}
          </Link>
        ) : null}
      </div>
    </div>
  );
  return (
    <span className="pf-sigline">
      {label ? <span aria-hidden="true">{t("signatureLine.label")}:</span> : null}
      <Popover
        trigger="click"
        open={open && !disabled}
        onOpenChange={setOpen}
        content={content}
        placement="top"
      >
        <Button
          size="small"
          disabled={disabled}
          loading={choose.isPending}
          aria-haspopup="dialog"
          aria-label={`${t("signatureLine.label")}: ${name(shown)}`}
          icon={<ChevronDownIcon aria-hidden />}
          iconPosition="end"
        >
          {name(shown)}
        </Button>
      </Popover>
      {choose.isError ? <ErrorNote message={t("signatureLine.failed")} /> : null}
    </span>
  );
}
