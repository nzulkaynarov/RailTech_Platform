import { Button, Radio } from "antd";
import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  ClientReceives as ClientReceivesInfo,
  ProjectSigner,
} from "../../../shared/api/generated/model";
import { ClientReceives } from "../../../shared/ui/ClientReceives";
import {
  useListEdsProjectContractSigners,
  useRecordEdsProjectContractOriginal,
} from "../../../shared/api/generated/platform-bff";
import { SignatureBarNote } from "../../../features/signing-block/SignatureBarNote";
import { companyToday, formatDate } from "../../../shared/lib/dates";
import { DateField } from "../../../shared/ui/DateField";
import { Dialog } from "../../../shared/ui/Dialog";
import { EmployeePicker } from "../../../shared/ui/EmployeePicker";
import { FileField } from "../../../shared/ui/FileField";
import { ErrorNote, FormField } from "../../../shared/ui/FormParts";
import { projectRef } from "./api";
import { useFailedText, useReasonText } from "./errors";
import { signerKey } from "./signerKey";
import { useApplyCard } from "./useProjectMutations";

const ACCEPT = ".pdf,.jpg,.jpeg,.png,.webp";
const MAX_SIZE = 20 * 1024 * 1024;

/** Список уполномоченных договора; отказ или сбой реестра — словами (причина, а не «нет уполномоченных»). */
function useSigners(objectId: string, enabled = true) {
  const query = useListEdsProjectContractSigners(projectRef(objectId), {
    query: { enabled },
  });
  const describe = useReasonText();
  const [described, setDescribed] = useState<string | null>(null);
  const failure: unknown = query.error;
  useEffect(() => {
    if (failure === null || failure === undefined) return;
    void describe(failure, false).then(setDescribed);
  }, [failure, describe]);
  const problem = failure === null || failure === undefined ? null : described;
  return { items: query.data?.items ?? [], loading: query.isLoading, problem };
}

/** SIGN-DEPUTY-3: what to say beside a holder: replaced (by whom, until when), cannot sign this document. */
function useMarks() {
  const { t } = useTranslation("projects");
  return (s: ProjectSigner) =>
    [
      s.replaced_by
        ? t("signer.replaced", { name: s.replaced_by, date: formatDate(s.replaced_until) })
        : null,
      s.signature_bar ? t("signer.barred") : null,
    ].filter((mark): mark is string => mark !== null);
}

/** Holders as options of the picker: the marks sit with the position. */
function useSignerOptions(items: readonly ProjectSigner[]) {
  const { t } = useTranslation("projects");
  const marks = useMarks();
  return items.map((s) => ({
    id: signerKey(s),
    name: s.signs_off_system ? `${s.full_name} · ${t("signer.offSystem")}` : s.full_name,
    position: [s.position, ...marks(s)].filter(Boolean).join(" · "),
    disabled: Boolean(s.signature_bar),
  }));
}

/**
 * Подписать вправе несколько человек, и подписант не назван: отправитель выбирает из списка держателей. Человек без
 * учётной записи в списке есть, но кликом подписать не может — он помечен «вне системы» и недоступен для выбора.
 */
export function SignerChoiceDialog({
  signers,
  busy,
  onChoose,
  onOriginal,
  onCancel,
}: {
  signers: readonly ProjectSigner[];
  busy: boolean;
  onChoose: (crmUserId: number) => void;
  /** Подписание вне системы: внести подписанный оригинал вместо запроса подписи */
  onOriginal?: (() => void) | undefined;
  onCancel: () => void;
}) {
  const { t } = useTranslation("projects");
  const marks = useMarks();
  const [picked, setPicked] = useState<number | null>(null);
  const canClick = signers.some((s) => s.crm_user_id !== null);
  return (
    <Dialog
      title={t("signer.choiceTitle")}
      okLabel={canClick ? t("signing.action") : undefined}
      okDisabled={picked === null}
      loading={busy}
      onOk={() => {
        if (picked !== null) onChoose(picked);
      }}
      onCancel={onCancel}
    >
      <Radio.Group
        value={picked ?? undefined}
        onChange={(event) => {
          setPicked(event.target.value as number);
        }}
        className="pf-fp-form"
        aria-label={t("signer.choiceTitle")}
      >
        {signers.map((s) => (
          <Radio
            key={signerKey(s)}
            value={s.crm_user_id ?? signerKey(s)}
            disabled={s.crm_user_id === null}
          >
            {s.full_name}
            {s.position ? ` · ${s.position}` : ""}
            {marks(s).map((mark) => (
              <span key={mark} className="pf-hint">
                {" "}
                · {mark}
              </span>
            ))}
            {s.signs_off_system ? (
              <span className="pf-hint"> · {t("signer.offSystem")}</span>
            ) : null}
          </Radio>
        ))}
      </Radio.Group>
      {signers.some((s) => s.signs_off_system) ? (
        <p className="pf-hint">{t("signer.offSystemHint")}</p>
      ) : null}
      {onOriginal ? (
        <Button type="link" onClick={onOriginal} className="pf-signer-link">
          {t("signer.recordOriginal")}
        </Button>
      ) : null}
    </Dialog>
  );
}

/** Единственный держатель без учётной записи: подпись ставится вне системы — путь «подписано вне системы + скан». */
export function OffSystemDialog({
  onOriginal,
  onCancel,
}: {
  onOriginal?: (() => void) | undefined;
  onCancel: () => void;
}) {
  const { t } = useTranslation("projects");
  return (
    <Dialog
      title={t("signer.offSystemTitle")}
      okLabel={onOriginal ? t("signer.recordOriginal") : undefined}
      onOk={onOriginal}
      onCancel={onCancel}
    >
      <p>{t("signer.offSystemText")}</p>
    </Dialog>
  );
}

/**
 * «Внести подписанный оригинал»: договор подписан на бумаге вне системы. Подписант — из реестра полномочий (с учётной
 * записью или без), скан обязателен; кто внёс, система записывает сама — это тот, кто нажал.
 */
export function OriginalDialog({
  objectId,
  clientScanOnly = false,
  receives,
  onDone,
  onCancel,
}: {
  objectId: string;
  /** Наша подпись уже стоит (подписали в EDS): вносится только скан клиента и дата, подписант не спрашивается */
  clientScanOnly?: boolean;
  receives?: ClientReceivesInfo | null | undefined;
  onDone: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation("projects");
  const ids = { signer: useId(), date: useId(), file: useId() };
  const apply = useApplyCard(objectId);
  const failed = useFailedText();
  const signers = useSigners(objectId, !clientScanOnly);
  const [signer, setSigner] = useState<string | undefined>(undefined);
  const [signedOn, setSignedOn] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [error, setError] = useState<string | null>(null);
  const record = useRecordEdsProjectContractOriginal({
    mutation: {
      onSuccess: (card) => {
        apply(card);
        onDone();
      },
      onError: (e) => {
        failed(e, setError);
      },
    },
  });
  const items = signers.items;
  const options = useSignerOptions(items);
  const bar = items.find((s) => s.signature_bar)?.signature_bar;
  const chosen = items.find((s) => signerKey(s) === signer);
  const today = companyToday();
  const ready = (clientScanOnly || chosen !== undefined) && signedOn !== "" && files.length === 1;
  return (
    <Dialog
      title={t(clientScanOnly ? "signer.clientScanTitle" : "signer.originalTitle")}
      okLabel={t("signer.originalAction")}
      okDisabled={!ready}
      loading={record.isPending}
      onOk={() => {
        const file = files[0];
        if (!file || (!clientScanOnly && !chosen)) return;
        setError(null);
        record.mutate({
          ref: projectRef(objectId),
          data: {
            file,
            signed_on: signedOn,
            ...(chosen === undefined || clientScanOnly
              ? {}
              : chosen.crm_user_id !== null
                ? { signer_crm_user_id: chosen.crm_user_id }
                : { signer_person_id: chosen.erp_person_id ?? 0 }),
          },
        });
      }}
      onCancel={onCancel}
    >
      {clientScanOnly ? <p className="pf-hint">{t("signer.clientScanHint")}</p> : null}
      {clientScanOnly ? null : (
        <FormField id={ids.signer} label={t("signer.who")}>
          <EmployeePicker
            id={ids.signer}
            value={signer}
            loading={signers.loading}
            emptyText={signers.problem ?? t("signer.none")}
            options={options}
            onChange={setSigner}
          />
        </FormField>
      )}
      {bar && !clientScanOnly ? <SignatureBarNote bar={bar} /> : null}
      <FormField id={ids.date} label={t("signer.signedOn")}>
        <DateField id={ids.date} value={signedOn} max={today} onChange={setSignedOn} />
      </FormField>
      <FormField id={ids.file} label={t("signer.scan")} hint={t("signer.scanHint")}>
        <FileField
          id={ids.file}
          value={files}
          onChange={setFiles}
          accept={ACCEPT}
          maxSize={MAX_SIZE}
        />
      </FormField>
      <ClientReceives info={receives} />
      <ErrorNote message={signers.problem ?? error} />
    </Dialog>
  );
}

/**
 * «Подписать от компании» до отправки клиенту: подписанта называет нажавший из списка уполномоченных (с учётной записью
 * и без неё); сам он подписантом не записывается. Подписи нет без выбора.
 */
export function SignerPickDialog({
  objectId,
  busy,
  onPick,
  onCancel,
}: {
  objectId: string;
  busy: boolean;
  onPick: (signer: { signer_crm_user_id?: number; signer_person_id?: number }) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation("projects");
  const id = useId();
  const signers = useSigners(objectId);
  const [signer, setSigner] = useState<string | undefined>(undefined);
  const chosen = signers.items.find((s) => signerKey(s) === signer);
  const options = useSignerOptions(signers.items);
  const bar = signers.items.find((s) => s.signature_bar)?.signature_bar;
  return (
    <Dialog
      title={t("signer.pickTitle")}
      okLabel={t("contract.template.action.sign_ours")}
      okDisabled={chosen === undefined}
      loading={busy}
      onOk={() => {
        if (!chosen) return;
        onPick(
          chosen.crm_user_id !== null
            ? { signer_crm_user_id: chosen.crm_user_id }
            : { signer_person_id: chosen.erp_person_id ?? 0 },
        );
      }}
      onCancel={onCancel}
    >
      <FormField id={id} label={t("signer.whoSigns")}>
        <EmployeePicker
          id={id}
          value={signer}
          loading={signers.loading}
          emptyText={signers.problem ?? t("signer.none")}
          options={options}
          onChange={setSigner}
        />
      </FormField>
      {bar ? <SignatureBarNote bar={bar} /> : null}
      <ErrorNote message={signers.problem} />
    </Dialog>
  );
}
