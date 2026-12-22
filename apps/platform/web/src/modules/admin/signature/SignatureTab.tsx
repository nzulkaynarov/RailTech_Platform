import { Button, Checkbox, Segmented, Select, Skeleton } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { canEdit } from "../../../app/access";
import { useAuth } from "../../../app/auth/useAuth";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { useDeniedReason } from "../../../features/capabilities/useDeniedReason";
import { useGetBotSettings, useSaveBotSetting } from "../../../shared/api/generated/platform-bff";
import { ErrorNote } from "../../../shared/ui/FormParts";
import { AddIcon, CloseIcon } from "../../../shared/ui/lucide";
import { StatusTag } from "../../../shared/ui/StatusTag";
import { UnsavedGuard } from "../../../shared/ui/UnsavedGuard";
import { botErrorText } from "../bot/errors";
import { useRefreshBot } from "../bot/refresh";
import {
  type Draft,
  NAMED_CASES,
  type NamedCase,
  PERSONAL_ROWS,
  type PreviewLang,
  ROWS,
  type Row,
  type RuleRow,
  SIG_SETS,
  type SigSet,
  buildPreview,
  readValues,
  sameValues,
  toDraft,
  toValues,
} from "./model";

import "../../../shared/ui/signature-sets.css";

const LANGS: PreviewLang[] = ["ru", "uz", "en"];
const SOURCE: Record<Row, string> = {
  name: "staff",
  position: "staff",
  company: "details",
  company_phone: "details",
  staff_phone: "staff",
  company_email: "mail",
  staff_email: "staff",
  site: "details",
  country: "details",
  cabinet: "site",
};

/**
 * «Настройки → Шаблоны → Подпись» (SIG-2, решение владельца 2026-12-21): состав двух наборов — галочками, текст руками не
 * набирается; правило «кому какой набор» — данными (последняя строка «Остальные письма» не удаляется). Значения хранит CRM
 * (ключ `mail_signature`), правит держатель права «Настройки», остальные видят с причиной.
 */
export function SignatureTab() {
  const { t, i18n } = useTranslation(["company", "shell"]);
  const { me } = useAuth();
  const notify = useNotify();
  const editable = canEdit(me, "admin");
  const reason = useDeniedReason("admin", "full");
  const settings = useGetBotSettings();
  const refresh = useRefreshBot();
  const [draft, setDraft] = useState<Draft | null>(null);
  const [lang, setLang] = useState<PreviewLang>("ru");
  const [nextId, setNextId] = useState(100);

  const saved = readValues(settings.data?.values["mail_signature"]);
  const current = draft ?? toDraft(saved);
  const dirty = draft !== null && !sameValues(toValues(draft), saved);

  const save = useSaveBotSetting({
    mutation: {
      onSuccess: async () => {
        await refresh();
        notify.success(t("signature.saved"));
        setDraft(null);
      },
    },
  });

  const change = (next: Draft) => {
    save.reset();
    setDraft(next);
  };
  const toggle = (set: SigSet, row: Row, on: boolean) => {
    const rows = current[set].filter((r) => r !== row);
    change({ ...current, [set]: on ? [...rows, row] : rows });
  };
  const patchRow = (id: number, patch: Partial<RuleRow>) => {
    change({ ...current, rows: current.rows.map((r) => (r.id === id ? { ...r, ...patch } : r)) });
  };
  const used = (except: number): NamedCase[] =>
    current.rows.filter((r) => r.id !== except).flatMap((r) => r.cases);
  const free = NAMED_CASES.filter((c) => !used(-1).includes(c));

  const otherError = save.isError ? botErrorText(t, save.error) : null;

  // образец — на языке просмотра: должность, компания и страна берутся из словаря этого языка
  const tl = i18n.getFixedT(lang, "company");
  const sample = {
    name: tl("signature.sample.name"),
    position: tl("signature.sample.position"),
    company: tl("signature.sample.company"),
    companyPhone: "+998 00 000-00-00",
    staffPhone: "+998 00 000-00-11",
    companyEmail: "sales@demo.example",
    staffEmail: "manager@demo.example",
    site: "www.demo.example",
    country: tl("signature.sample.country"),
    cabinet: "https://cabinet.demo.example",
  };

  if (settings.isPending) return <Skeleton active paragraph={{ rows: 6 }} title={false} />;
  if (settings.isError) return <ErrorNote message={botErrorText(t, settings.error)} />;

  return (
    <section className="pf-sg" aria-labelledby="pf-sg-title">
      <UnsavedGuard when={dirty} busy={save.isPending} params={["tab"]} />
      <header className="pf-co-head">
        <h2 className="pf-co-title" id="pf-sg-title">
          {t("signature.title")}
        </h2>
        <p className="pf-co-hint">{t("signature.hint")}</p>
        {editable ? null : (
          <p className="pf-hint" role="status">
            {reason ?? t("signature.readOnly")}
          </p>
        )}
      </header>
      <div className="pf-sg-grid">
        <div className="pf-sg-left">
          <div className="pf-sg-sets">
            {SIG_SETS.map((set) => (
              <fieldset key={set} className="pf-sg-set" disabled={!editable || save.isPending}>
                <legend className="pf-sg-legend">
                  {t(`signature.sets.${set}`)}
                  <span className="pf-sg-count">
                    {t("signature.count", { n: current[set].length, total: ROWS.length })}
                  </span>
                </legend>
                <ul className="pf-sg-rows">
                  {ROWS.map((row) => (
                    <li key={row}>
                      <Checkbox
                        checked={current[set].includes(row)}
                        disabled={
                          !editable ||
                          save.isPending ||
                          (set === "company" && PERSONAL_ROWS.includes(row))
                        }
                        onChange={(e) => {
                          toggle(set, row, e.target.checked);
                        }}
                      >
                        <span className="pf-sg-name">{t(`signature.rows.${row}`)}</span>
                        {row === "staff_phone" && set === "direct" ? (
                          <span className="pf-sg-sub">{t("signature.staffPhoneNote")}</span>
                        ) : null}
                        {set === "company" && PERSONAL_ROWS.includes(row) ? (
                          <span className="pf-sg-sub">{t("signature.personalRefused")}</span>
                        ) : null}
                      </Checkbox>
                      <span className="pf-sg-src">{t(`signature.source.${SOURCE[row]}`)}</span>
                    </li>
                  ))}
                </ul>
              </fieldset>
            ))}
          </div>

          <section className="pf-sg-card" aria-labelledby="pf-sg-rules">
            <h3 className="pf-sg-h3" id="pf-sg-rules">
              {t("signature.rules.title")}
            </h3>
            <div className="pf-sg-rule" role="group" aria-labelledby="pf-sg-rules">
              <div className="pf-sg-rule-head" aria-hidden="true">
                <span>{t("signature.rules.who")}</span>
                <span>{t("signature.rules.set")}</span>
              </div>
              <ul className="pf-sg-rule-rows">
                {current.rows.map((row) => (
                  <li key={row.id}>
                    {editable ? (
                      <Select
                        mode="multiple"
                        className="pf-sg-select"
                        aria-label={t("signature.rules.who")}
                        disabled={save.isPending}
                        value={row.cases}
                        placeholder={t("signature.rules.pick")}
                        options={NAMED_CASES.filter(
                          (c) => row.cases.includes(c) || !used(row.id).includes(c),
                        ).map((c) => ({ value: c, label: t(`signature.cases.${c}`) }))}
                        onChange={(cases: NamedCase[]) => {
                          patchRow(row.id, { cases });
                        }}
                      />
                    ) : (
                      <span className="pf-sg-ro">
                        {row.cases.map((c) => t(`signature.cases.${c}`)).join(", ")}
                      </span>
                    )}
                    <SetSelect
                      value={row.set}
                      disabled={save.isPending}
                      readOnly={!editable}
                      onChange={(set) => {
                        patchRow(row.id, { set });
                      }}
                    />
                    {editable ? (
                      <Button
                        type="text"
                        size="small"
                        icon={<CloseIcon />}
                        aria-label={t("signature.rules.remove")}
                        disabled={save.isPending}
                        onClick={() => {
                          change({ ...current, rows: current.rows.filter((r) => r.id !== row.id) });
                        }}
                      />
                    ) : (
                      <span />
                    )}
                  </li>
                ))}
                <li>
                  <div>
                    <span className="pf-sg-fixed">{t("signature.cases.other")}</span>
                    <span className="pf-hint pf-sg-fixed">{t("signature.rules.fixed")}</span>
                  </div>
                  <SetSelect
                    value={current.other}
                    disabled={save.isPending}
                    readOnly={!editable}
                    onChange={(other) => {
                      change({ ...current, other });
                    }}
                  />
                  <span />
                </li>
              </ul>
            </div>
            <div className="pf-sg-add">
              {editable ? (
                <Button
                  size="small"
                  icon={<AddIcon />}
                  disabled={free.length === 0 || save.isPending}
                  onClick={() => {
                    change({
                      ...current,
                      rows: [...current.rows, { id: nextId, cases: [], set: "company" }],
                    });
                    setNextId(nextId + 1);
                  }}
                >
                  {t("signature.rules.add")}
                </Button>
              ) : null}
              <span className="pf-hint">{t("signature.rules.notices")}</span>
            </div>
          </section>
        </div>

        <aside className="pf-sg-card" aria-labelledby="pf-sg-preview">
          <h3 className="pf-sg-h3" id="pf-sg-preview">
            {t("signature.preview.title")}
          </h3>
          <Segmented
            aria-label={t("signature.preview.language")}
            value={lang}
            options={LANGS.map((l) => ({ value: l, label: t(`shell:languages.${l}`) }))}
            onChange={(value) => {
              setLang(value);
            }}
          />
          <div className="pf-sg-pvbox">
            {SIG_SETS.map((set) => {
              const p = buildPreview(current[set], lang, sample);
              return (
                <div key={set} className="pf-sg-pvb" data-set={set}>
                  <span className="pf-sg-pvh">{t(`signature.sets.${set}`)}</span>
                  <div className="pf-sg-sig">
                    {p.name ? <div className="pf-sg-sig-n">{p.name}</div> : null}
                    {p.title.length > 0 ? <Line key="title" items={p.title} /> : null}
                    {p.lines.map((line) => (
                      <Line
                        key={line.map((c) => `${c.label}${c.value}`).join("|")}
                        items={line.map((c) => `${c.label ? `${c.label}: ` : ""}${c.value}`)}
                      />
                    ))}
                  </div>
                </div>
              );
            })}
          </div>
          <span className="pf-hint">{t("signature.preview.note", { name: sample.name })}</span>
        </aside>
      </div>

      <ErrorNote message={otherError} />
      {editable ? (
        <div className="pf-sg-actions">
          <span role="status">
            {dirty ? (
              <StatusTag tone="default">{t("signature.unsaved")}</StatusTag>
            ) : (
              <span className="pf-hint">{t("signature.allSaved")}</span>
            )}
          </span>
          {dirty ? (
            <Button
              onClick={() => {
                save.reset();
                setDraft(null);
              }}
            >
              {t("signature.discard")}
            </Button>
          ) : null}
          <Button
            type="primary"
            loading={save.isPending}
            disabled={!dirty}
            onClick={() => {
              save.mutate({ key: "mail_signature", data: { ...toValues(current) } });
            }}
          >
            {t("save")}
          </Button>
        </div>
      ) : null}
    </section>
  );
}

function SetSelect({
  value,
  disabled,
  readOnly,
  onChange,
}: {
  value: SigSet;
  disabled: boolean;
  readOnly: boolean;
  onChange: (set: SigSet) => void;
}) {
  const { t } = useTranslation("company");
  // Только просмотр — словами, не заблокированным полем (контраст отключённых полей axe не принимает)
  if (readOnly) return <span className="pf-sg-ro">{t(`signature.sets.${value}`)}</span>;
  return (
    <Select
      className="pf-sg-select"
      aria-label={t("signature.rules.set")}
      disabled={disabled}
      value={value}
      options={SIG_SETS.map((s) => ({ value: s, label: t(`signature.sets.${s}`) }))}
      onChange={onChange}
    />
  );
}

/** Строка просмотра: части склеены точкой, но точка не кончает строку — при переносе она уходит за край (CSS). */
function Line({ items }: { items: string[] }) {
  return (
    <div className="pf-sg-line">
      <div className="pf-sg-line-in">
        {items.map((text) => (
          <span key={text} className="pf-sg-it">
            {text.replace(/ /g, "\u00a0")}
          </span>
        ))}
      </div>
    </div>
  );
}
