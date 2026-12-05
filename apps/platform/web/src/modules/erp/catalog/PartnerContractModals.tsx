import { Alert, Button, Checkbox, Input, Segmented, Select } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import type {
  OnBehalfChannel,
  PartnerApplicationItem,
  PartnerContractOptions,
} from "../../../shared/api/generated/model";
import { downloadFile } from "../../../shared/api/download";
import {
  getDownloadPartnerApplicationDocumentUrl,
  useDecidePartnerContract,
  useGetPartnerContractOptions,
  usePreparePartnerContract,
  useRecordPartnerContractRemarks,
  useUploadPartnerContractFile,
  useUploadPartnerContractRemarksFile,
} from "../../../shared/api/generated/platform-bff";
import { companyToday } from "../../../shared/lib/dates";
import { DateField } from "../../../shared/ui/DateField";
import { FileField } from "../../../shared/ui/FileField";
import { FormField } from "../../../shared/ui/FormParts";
import { OnBehalfFields } from "../../../shared/ui/OnBehalf";
import { FormPanel } from "./common";

// x-free-text: person — the contact at the candidate who told us; the candidate has no Cabinet, so there is no record to pick (ЕД-6)
const CONTRACT_MAX_BYTES = 20 * 1024 * 1024;
const CONTRACT_ACCEPT = ".pdf,.docx";
const LANGUAGES = ["ru", "en", "uz"] as const;
type Language = (typeof LANGUAGES)[number];
type Mode = "package" | "template" | "file";
type PackageRole = PartnerContractOptions["package"]["roles"][number];

/** Путь к библиотеке шаблонов договоров: там партнёрский шаблон готовят и утверждают. */
export const TEMPLATE_LIBRARY_PATH = "/eds/contract-templates";

/**
 * «Подготовить договор» (ПД-1): утверждённый партнёрский шаблон библиотеки на языке договора либо свой файл.
 * Нет ни шаблона, ни файла — подготовка не идёт, и словами сказано, чего не хватает; встроенного образца нет.
 * Шаблон без отступлений готов к отправке; файл или текст отступления уходят на решение держателя «Право».
 */
export function PrepareContractModal({
  item,
  onDone,
  onClose,
}: {
  item: PartnerApplicationItem;
  onDone: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation("catalog");
  const options = useGetPartnerContractOptions();
  const data = options.data;
  // Панель открывается, когда шаблоны получены: иначе она перерисовывалась бы на полпути
  if (!data) {
    if (!options.error) return null;
    return (
      <FormPanel
        title={t("partnerApplications.prepareModal.title", { name: item.company_name })}
        okLabel={t("partnerApplications.prepareModal.ok")}
        loading={false}
        error={options.error}
        disabled
        onOk={() => undefined}
        onCancel={onClose}
      >
        <p className="pf-hint">{t("partnerApplications.prepareModal.loading")}</p>
      </FormPanel>
    );
  }
  return (
    <PrepareForm
      item={item}
      templates={data.templates}
      defaultTemplateId={data.default_template_id}
      approvers={data.approvers}
      deviationsAllowed={data.deviations_allowed}
      pack={data.package}
      onDone={onDone}
      onClose={onClose}
    />
  );
}

function PrepareForm({
  item,
  templates,
  defaultTemplateId,
  approvers,
  deviationsAllowed,
  pack,
  onDone,
  onClose,
}: {
  item: PartnerApplicationItem;
  templates: { id: string; name: string; edition: number; languages: Language[] }[];
  defaultTemplateId: string | null;
  approvers: string[];
  deviationsAllowed: boolean;
  pack: PartnerContractOptions["package"];
  onDone: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation("catalog");
  const ids = { template: useId(), language: useId(), file: useId(), deviation: useId() };
  const numId = useId();
  const dateId = useId();
  const hasTemplates = templates.length > 0;
  const hasPackage = pack.roles.length > 0;
  const missing = pack.roles.filter((role) => role.template_id === null);
  const [mode, setMode] = useState<Mode>(
    hasPackage ? "package" : hasTemplates ? "template" : "file",
  );
  const [templateId, setTemplateId] = useState<string | undefined>(
    defaultTemplateId ?? (templates.length === 1 ? templates[0]?.id : undefined),
  );
  const chosen = templates.find((tpl) => tpl.id === templateId);
  const [language, setLanguage] = useState<Language>(item.language);
  const [file, setFile] = useState<File | null>(null);
  const [deviation, setDeviation] = useState("");
  const [number, setNumber] = useState(item.contract_number);
  const [date, setDate] = useState(item.contract_date ?? "");
  const languages: readonly Language[] =
    mode === "template" && chosen ? chosen.languages : LANGUAGES;
  const packageMode = mode === "package";
  const shownLanguage = languages.includes(language) ? language : "ru";

  const prepare = usePreparePartnerContract({ mutation: { onSuccess: onDone } });
  const upload = useUploadPartnerContractFile({ mutation: { onSuccess: onDone } });
  const pending = prepare.isPending || upload.isPending;
  const error = prepare.error ?? upload.error;
  const extra = {
    ...(number.trim() ? { contract_number: number.trim() } : {}),
    ...(date ? { contract_date: date } : {}),
  };
  const needsApproval = mode === "file" || (!packageMode && deviation.trim() !== "");

  return (
    <FormPanel
      title={t("partnerApplications.prepareModal.title", { name: item.company_name })}
      okLabel={t("partnerApplications.prepareModal.ok")}
      loading={pending}
      error={error}
      disabled={packageMode ? !pack.ready : mode === "template" ? !templateId : file === null}
      onOk={() => {
        if (packageMode) {
          prepare.mutate({
            id: item.id,
            data: { package: true, language: shownLanguage, ...extra },
          });
        } else if (mode === "template" && templateId) {
          prepare.mutate({
            id: item.id,
            data: {
              template_id: templateId,
              language: shownLanguage,
              ...(deviation.trim() ? { deviation_text: deviation.trim() } : {}),
              ...extra,
            },
          });
        } else if (file) {
          upload.mutate({
            id: item.id,
            data: {
              file,
              language: shownLanguage,
              ...(deviation.trim() ? { deviation_text: deviation.trim() } : {}),
              ...extra,
            },
          });
        }
      }}
      onCancel={onClose}
    >
      {hasTemplates || hasPackage ? null : (
        <Alert
          type="warning"
          showIcon
          role="status"
          message={t("partnerApplications.prepareModal.noTemplate")}
          description={
            <Link to={TEMPLATE_LIBRARY_PATH}>
              {t("partnerApplications.prepareModal.openLibrary")}
            </Link>
          }
        />
      )}
      {hasTemplates || hasPackage ? (
        <Segmented
          block
          aria-label={t("partnerApplications.prepareModal.mode")}
          value={mode}
          options={[
            ...(hasPackage
              ? [{ value: "package", label: t("partnerApplications.prepareModal.package") }]
              : []),
            ...(hasTemplates
              ? [{ value: "template", label: t("partnerApplications.prepareModal.fromTemplate") }]
              : []),
            { value: "file", label: t("partnerApplications.prepareModal.ownFile") },
          ]}
          onChange={(value) => {
            setMode(value as Mode);
          }}
        />
      ) : null}

      {packageMode ? (
        <PackageList roles={pack.roles} missing={missing} />
      ) : mode === "template" ? (
        <FormField id={ids.template} label={t("partnerApplications.prepareModal.template")}>
          <Select
            id={ids.template}
            value={templateId}
            placeholder={t("partnerApplications.prepareModal.templatePlaceholder")}
            options={templates.map((tpl) => ({
              value: tpl.id,
              label: t("partnerApplications.prepareModal.templateOption", {
                name: tpl.name,
                edition: tpl.edition,
              }),
            }))}
            onChange={(value) => {
              setTemplateId(value);
            }}
          />
        </FormField>
      ) : (
        <FormField
          id={ids.file}
          label={t("partnerApplications.prepareModal.file")}
          hint={t("partnerApplications.prepareModal.fileHint")}
        >
          <FileField
            id={ids.file}
            value={file ? [file] : []}
            accept={CONTRACT_ACCEPT}
            maxSize={CONTRACT_MAX_BYTES}
            aria-describedby={`${ids.file}-hint`}
            onChange={(files) => {
              setFile(files[0] ?? null);
            }}
          />
        </FormField>
      )}

      <FormField id={ids.language} label={t("partnerApplications.prepareModal.language")}>
        <Select
          id={ids.language}
          value={shownLanguage}
          options={languages.map((code) => ({
            value: code,
            label: t(`partnerApplications.prepareModal.languages.${code}`),
          }))}
          onChange={(value) => {
            setLanguage(value);
          }}
        />
      </FormField>

      <FormField id={numId} label={t("partnerApplications.contractNumber")}>
        <Input
          id={numId}
          value={number}
          maxLength={64}
          placeholder={t("partnerApplications.contractNumberPlaceholder")}
          onChange={(event) => {
            setNumber(event.target.value);
          }}
        />
      </FormField>
      <FormField id={dateId} label={t("partnerApplications.contractDate")}>
        <DateField id={dateId} value={date} onChange={setDate} />
      </FormField>

      {deviationsAllowed && !packageMode ? (
        <FormField
          id={ids.deviation}
          label={t("partnerApplications.prepareModal.deviation")}
          hint={t("partnerApplications.prepareModal.deviationHint")}
        >
          <Input.TextArea
            id={ids.deviation}
            rows={3}
            value={deviation}
            maxLength={4000}
            aria-describedby={`${ids.deviation}-hint`}
            onChange={(event) => {
              setDeviation(event.target.value);
            }}
          />
        </FormField>
      ) : null}

      <p className="pf-hint" role="note">
        {packageMode
          ? t("partnerApplications.prepareModal.packageReady")
          : needsApproval
            ? t("partnerApplications.prepareModal.needsApproval", {
                who:
                  approvers.length > 0
                    ? approvers.join(", ")
                    : t("partnerApplications.noApprovers"),
              })
            : t("partnerApplications.prepareModal.readyToSend")}
      </p>
    </FormPanel>
  );
}

/**
 * Пакет базовых документов (ОСН-1): что получит кандидат. Нет утверждённого шаблона роли — обычная фраза «Нет утверждённого
 * шаблона: …» и ссылка на «Шаблоны договоров»; кнопки, которая ничего не сделает, нет.
 */
function PackageList({ roles, missing }: { roles: PackageRole[]; missing: PackageRole[] }) {
  const { t } = useTranslation("catalog");
  return (
    <div>
      <p className="pf-hint">{t("partnerApplications.prepareModal.packageHint")}</p>
      <ul>
        {roles
          .filter((role) => role.template_id !== null)
          .map((role) => (
            <li key={role.base_role}>
              {t("partnerApplications.prepareModal.packageItem", {
                name: role.name ?? "",
                edition: role.edition ?? 1,
              })}
            </li>
          ))}
      </ul>
      {missing.map((role) => (
        <div key={role.base_role} role="status">
          <p className="pf-cat-danger">
            {t("partnerApplications.prepareModal.packageMissing", { role: role.role_name })}
          </p>
          <p>
            <Link to={TEMPLATE_LIBRARY_PATH}>{t("partnerApplications.contractLine.library")}</Link>
          </p>
        </div>
      ))}
    </div>
  );
}

/** Решение держателя зоны «Право» по своему файлу или отступлению: согласовать или вернуть с замечанием. */
export function ContractDecisionModal({
  item,
  onDone,
  onClose,
}: {
  item: PartnerApplicationItem;
  onDone: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation("catalog");
  const noteId = useId();
  const [decision, setDecision] = useState<"approve" | "return">("approve");
  const [note, setNote] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const mutation = useDecidePartnerContract({ mutation: { onSuccess: onDone } });
  return (
    <FormPanel
      title={t("partnerApplications.decisionModal.title", { name: item.company_name })}
      okLabel={t(`partnerApplications.decisionModal.ok.${decision}`)}
      loading={mutation.isPending}
      error={mutation.error}
      disabled={
        (decision === "return" && note.trim() === "") ||
        (item.decision_needs_confirmation && !confirmed)
      }
      onOk={() => {
        mutation.mutate({
          id: item.id,
          data: {
            decision,
            ...(note.trim() ? { note: note.trim() } : {}),
            ...(item.decision_needs_confirmation ? { confirm_self: true } : {}),
          },
        });
      }}
      onCancel={onClose}
    >
      <p>
        {item.has_candidate_file
          ? t("partnerApplications.decisionModal.hintRemarks")
          : item.contract_source === "upload"
            ? t("partnerApplications.decisionModal.hintFile")
            : t("partnerApplications.decisionModal.hintDeviation")}
      </p>
      {item.contract_disagreement ? (
        <Alert type="info" showIcon message={t("partnerApplications.decisionModal.hintDirector")} />
      ) : null}
      {item.has_candidate_file ? (
        <Button
          type="link"
          onClick={() => {
            void downloadFile(
              getDownloadPartnerApplicationDocumentUrl(item.id, { which: "candidate" }),
              `candidate-${item.id}`,
            ).catch(() => undefined);
          }}
        >
          {t("partnerApplications.contractLine.openCandidateFile")}
        </Button>
      ) : null}
      {item.candidate_notes ? (
        <blockquote className="pf-hint">{item.candidate_notes}</blockquote>
      ) : null}
      <Button
        type="link"
        onClick={() => {
          void downloadFile(
            getDownloadPartnerApplicationDocumentUrl(item.id, { which: "contract" }),
            `contract-${item.id}`,
          ).catch(() => undefined);
        }}
      >
        {t("partnerApplications.contractLine.openContract")}
      </Button>
      {item.contract_deviation_text ? (
        <blockquote className="pf-hint">{item.contract_deviation_text}</blockquote>
      ) : null}
      {item.decision_needs_confirmation ? (
        <Checkbox
          checked={confirmed}
          onChange={(event) => {
            setConfirmed(event.target.checked);
          }}
        >
          {t("partnerApplications.decisionModal.selfConfirm")}
        </Checkbox>
      ) : null}
      <Segmented
        block
        aria-label={t("partnerApplications.decisionModal.decision")}
        value={decision}
        options={[
          { value: "approve", label: t("partnerApplications.decisionModal.approve") },
          { value: "return", label: t("partnerApplications.decisionModal.return") },
        ]}
        onChange={(value) => {
          setDecision(value as "approve" | "return");
        }}
      />
      <FormField id={noteId} label={t("partnerApplications.decisionModal.note")}>
        <Input.TextArea
          id={noteId}
          rows={3}
          value={note}
          maxLength={1000}
          onChange={(event) => {
            setNote(event.target.value);
          }}
        />
      </FormField>
    </FormPanel>
  );
}

const REMARKS_ACCEPT = ".docx";

/**
 * «Записать замечания партнёра» (ПАРТНЁР-ЗАМЕЧАНИЯ): кандидат без Кабинета сообщил замечания к договору письмом, звонком
 * или на бумаге. Сотрудник называет, как и кто у кандидата сообщил и когда, пишет замечания и, если кандидат прислал свою
 * редакцию, прикладывает её (DOCX): она идёт на согласование ответственных, как из Кабинета. Дальше — тот же путь.
 */
export function RecordRemarksModal({
  item,
  onDone,
  onClose,
}: {
  item: PartnerApplicationItem;
  onDone: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation("catalog");
  const ids = { notes: useId(), date: useId(), file: useId(), document: useId() };
  const today = companyToday();
  const [channel, setChannel] = useState<OnBehalfChannel | null>(null);
  const [person, setPerson] = useState(item.contact_name);
  const [occurredOn, setOccurredOn] = useState(today);
  const [notes, setNotes] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [documentId, setDocumentId] = useState<string | null>(null);
  const [touched, setTouched] = useState(false);
  // ОСН-1: в пакете из нескольких документов замечание и редакция относятся к названному документу
  const inPackage = item.package.length > 1;
  const plain = useRecordPartnerContractRemarks({ mutation: { onSuccess: onDone } });
  const withFile = useUploadPartnerContractRemarksFile({ mutation: { onSuccess: onDone } });
  const dateOk = occurredOn !== "" && occurredOn <= today;
  const ready =
    channel !== null &&
    person.trim() !== "" &&
    dateOk &&
    (!inPackage || documentId !== null) &&
    (notes.trim() !== "" || file !== null);
  return (
    <FormPanel
      title={t("partnerApplications.remarksModal.title", { name: item.company_name })}
      okLabel={t("partnerApplications.remarksModal.ok")}
      loading={plain.isPending || withFile.isPending}
      error={plain.error ?? withFile.error}
      disabled={touched && !ready}
      onOk={() => {
        setTouched(true);
        if (!ready) return;
        const attribution = {
          source: channel,
          person: person.trim(),
          occurred_on: occurredOn,
          ...(inPackage && documentId ? { document: documentId } : {}),
        };
        if (file) {
          withFile.mutate({
            id: item.id,
            data: { ...attribution, ...(notes.trim() ? { notes: notes.trim() } : {}), file },
          });
        } else {
          plain.mutate({ id: item.id, data: { ...attribution, notes: notes.trim() } });
        }
      }}
      onCancel={onClose}
    >
      <p>{t("partnerApplications.remarksModal.hint")}</p>
      <OnBehalfFields
        ids={{ channel: `${ids.date}-channel`, person: `${ids.date}-person` }}
        channel={channel}
        person={person}
        touched={touched}
        labels={{
          channel: t("partnerApplications.remarksModal.channel"),
          channelRequired: t("partnerApplications.remarksModal.channelRequired"),
          person: t("partnerApplications.remarksModal.person"),
          personRequired: t("partnerApplications.remarksModal.personRequired"),
        }}
        onChannel={setChannel}
        onPerson={setPerson}
      />
      <FormField id={ids.date} label={t("partnerApplications.remarksModal.date")}>
        <DateField id={ids.date} value={occurredOn} max={today} onChange={setOccurredOn} />
      </FormField>
      {inPackage ? (
        <FormField
          id={ids.document}
          label={t("partnerApplications.remarksModal.document")}
          hint={
            touched && documentId === null
              ? t("partnerApplications.remarksModal.documentRequired")
              : undefined
          }
        >
          <Select
            id={ids.document}
            value={documentId}
            options={item.package.map((doc) => ({ value: doc.id, label: doc.title }))}
            onChange={(value) => {
              setDocumentId(value);
            }}
          />
        </FormField>
      ) : null}
      <FormField
        id={ids.notes}
        label={t("partnerApplications.remarksModal.notes")}
        hint={
          touched && notes.trim() === "" && file === null
            ? t("partnerApplications.remarksModal.notesRequired")
            : undefined
        }
      >
        <Input.TextArea
          id={ids.notes}
          rows={4}
          maxLength={1000}
          value={notes}
          onChange={(event) => {
            setNotes(event.target.value);
          }}
        />
      </FormField>
      <FormField
        id={ids.file}
        label={t("partnerApplications.remarksModal.file")}
        hint={t("partnerApplications.remarksModal.fileHint")}
      >
        <FileField
          id={ids.file}
          value={file ? [file] : []}
          accept={REMARKS_ACCEPT}
          maxSize={CONTRACT_MAX_BYTES}
          aria-describedby={`${ids.file}-hint`}
          onChange={(files) => {
            setFile(files[0] ?? null);
          }}
        />
      </FormField>
    </FormPanel>
  );
}
