import { useQueryClient } from "@tanstack/react-query";
import { Button, Popover, Radio } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { canEdit } from "../../app/access";
import { useAuth } from "../../app/auth/useAuth";
import type {
  SignatureAbout,
  SignatureOption,
  SignaturePreview,
  SignatureSet,
} from "../api/generated/model";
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
  about,
  revealed,
  revealFailed = false,
  onOpen,
  disabled = false,
  label = true,
}: {
  preview: SignaturePreview | undefined;
  /** Подпись не прочиталась: письмо всё равно подпишет сервер */
  failed?: boolean;
  to: readonly string[];
  /** О чём письмо — для журнала переключения */
  about: SignatureAbout;
  /** Строки обоих наборов после показа чужих контактов (`onOpen`) */
  revealed?: SignatureOption[] | undefined;
  revealFailed?: boolean;
  onOpen?: () => void;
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
  // null — у получателей наборы разные: ни один не назван за всех
  const shown: SignatureSet | null = choose.isPending
    ? choose.variables.data.signature_set
    : preview.selected;
  const name = (set: SignatureSet) => t(`signatureLine.sets.${set}`);
  const current = shown ? name(shown) : t("signatureLine.mixed");
  const pick = (set: SignatureSet) => {
    setOpen(false);
    if (set !== shown) choose.mutate({ data: { to: [...to], signature_set: set, about } });
  };
  const content = (
    <div className="pf-sigline-pop">
      <Radio.Group
        className="pf-sigline-options"
        aria-label={t("signatureLine.label")}
        value={shown}
      >
        {(revealed ?? preview.options).map((option) => (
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
              {option.hidden ? (
                <span>{t(revealFailed ? "signatureLine.hidden" : "signatureLine.opening")}</span>
              ) : !option.name && option.lines.length === 0 ? (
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
        onOpenChange={(next) => {
          setOpen(next);
          if (next) onOpen?.();
        }}
        content={content}
        placement="top"
        rootClassName="pf-sigline-overlay"
      >
        <Button
          size="small"
          disabled={disabled}
          loading={choose.isPending}
          aria-haspopup="dialog"
          aria-label={`${t("signatureLine.label")}: ${current}`}
          icon={<ChevronDownIcon aria-hidden />}
          iconPosition="end"
        >
          {current}
        </Button>
      </Popover>
      {choose.isError ? <ErrorNote message={t("signatureLine.failed")} /> : null}
      {shown === null ? (
        <ul className="pf-sigline-each">
          {preview.by_address.map((recipient) => (
            <li key={recipient.address}>
              {recipient.address} — {name(recipient.selected)}
            </li>
          ))}
        </ul>
      ) : null}
    </span>
  );
}
