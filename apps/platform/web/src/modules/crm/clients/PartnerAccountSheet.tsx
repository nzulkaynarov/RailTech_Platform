import { Input, Radio, Select } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import type { OnBehalfChannel } from "../../../shared/api/generated/model";
import {
  useGetCatalogLookups,
  useRecordPartnerBankAccount,
} from "../../../shared/api/generated/platform-bff";
import {
  accountProblem,
  compact,
  countryOf,
  mfoProblem,
  swiftProblem,
  type BankPlace,
} from "../../../shared/lib/bankAccount";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { companyToday } from "../../../shared/lib/dates";
import { HOME_CURRENCY } from "../../../shared/lib/money";
import { DateField } from "../../../shared/ui/DateField";
import { ErrorNote, FormField } from "../../../shared/ui/FormParts";
import { FormSheet } from "../../../shared/ui/FormSheet";
import { OnBehalfFields } from "../../../shared/ui/OnBehalf";

// x-free-text: person — the contact at the partner who told us; the partner has no Cabinet, so there is no record to pick (ЕД-6)

/**
 * «Новый счёт со слов партнёра» (ПАРТНЁР-ЗАМЕЧАНИЯ): партнёр без Кабинета сообщил новые реквизиты письмом, звонком или на
 * бумаге. Счёт не действует: он уходит бухгалтеру в очередь «Смена реквизитов» и вступает в силу после его решения.
 */
export function PartnerAccountSheet({
  companyId,
  party = "partner",
  onSaved,
  onCancel,
}: {
  companyId: string;
  /** КЛИЕНТ-ЗАМЕЧАНИЯ: чьи слова — партнёра (по умолчанию) или клиента; путь и проверка те же */
  party?: "partner" | "client";
  onSaved: () => void;
  onCancel: () => void;
}) {
  const { t: translate } = useTranslation("clients");
  // тексты, где названа сторона («партнёр» / «клиент»), берутся с суффиксом `_client`; остальные общие
  const t = (key: string, options: Record<string, unknown> = {}): string =>
    translate(key, { ...options, ...(party === "client" ? { context: "client" } : {}) });
  const notify = useNotify();
  const ids = { account: useId(), mfo: useId(), swift: useId(), bank: useId(), cur: useId() };
  const today = companyToday();
  const [place, setPlace] = useState<BankPlace>("uz");
  const [currency, setCurrency] = useState<string>(HOME_CURRENCY);
  const [account, setAccount] = useState("");
  const [mfo, setMfo] = useState("");
  const [swift, setSwift] = useState("");
  const [bankName, setBankName] = useState("");
  const [channel, setChannel] = useState<OnBehalfChannel | null>(null);
  const [person, setPerson] = useState("");
  const [occurredOn, setOccurredOn] = useState(today);
  const [comment, setComment] = useState("");
  const [touched, setTouched] = useState(false);
  const lookups = useGetCatalogLookups();
  const save = useRecordPartnerBankAccount({
    mutation: {
      onSuccess: () => {
        notify.success(t("counterparty.partnerAccount.saved"));
        onSaved();
      },
    },
  });
  const abroad = place === "abroad";
  const problems = {
    account: accountProblem(place, account, currency),
    mfo: mfoProblem(place, mfo),
    swift: swiftProblem(swift, abroad),
    unit: currency === "" ? "required" : null,
  };
  const attributionOk =
    channel !== null && person.trim() !== "" && occurredOn !== "" && occurredOn <= today;
  const valid = attributionOk && Object.values(problems).every((p) => p === null);
  const text = (reason: string | null) =>
    reason
      ? t(`counterparty.partnerAccount.errors.${reason}`, {
          defaultValue: t("counterparty.partnerAccount.errors.invalid"),
        })
      : undefined;
  const shown = (key: keyof typeof problems) => (touched ? text(problems[key]) : undefined);
  const conflict =
    save.error instanceof ApiError && save.error.status === 409
      ? save.error.details["reason"] === "company_archived"
        ? "archived"
        : "pending"
      : null;
  const error = save.error
    ? t(
        conflict
          ? `counterparty.partnerAccount.conflict.${conflict}`
          : "counterparty.partnerAccount.failed",
      )
    : null;
  return (
    <FormSheet
      title={t("counterparty.partnerAccount.title")}
      submitLabel={t("counterparty.partnerAccount.submit")}
      saving={save.isPending}
      dirty={account !== "" || mfo !== "" || swift !== "" || bankName !== "" || comment !== ""}
      layer="drawer"
      error={<ErrorNote message={error} />}
      onSubmit={() => {
        setTouched(true);
        if (!valid) return;
        const code = compact(swift);
        save.mutate({
          id: companyId,
          data: {
            source: channel,
            party,
            person: person.trim(),
            occurred_on: occurredOn,
            ...(comment.trim() ? { comment: comment.trim() } : {}),
            bank_country: countryOf(place, swift),
            currency,
            account: compact(account),
            ...(abroad ? {} : { mfo: compact(mfo) }),
            ...(code ? { swift: code } : {}),
            ...(bankName.trim() ? { bank_name: bankName.trim() } : {}),
          },
        });
      }}
      onCancel={onCancel}
    >
      <p className="pf-hint">{t("counterparty.partnerAccount.hint")}</p>
      <OnBehalfFields
        ids={{ channel: `${ids.account}-channel`, person: `${ids.account}-person` }}
        channel={channel}
        person={person}
        touched={touched}
        labels={{
          channel: t("counterparty.partnerAccount.channel"),
          channelRequired: t("counterparty.partnerAccount.channelRequired"),
          person: t("counterparty.partnerAccount.person"),
          personRequired: t("counterparty.partnerAccount.personRequired"),
        }}
        onChannel={setChannel}
        onPerson={setPerson}
      />
      <FormField id={`${ids.account}-date`} label={t("counterparty.partnerAccount.date")}>
        <DateField
          id={`${ids.account}-date`}
          value={occurredOn}
          max={today}
          onChange={setOccurredOn}
        />
      </FormField>
      <FormField id={`${ids.account}-place`} label={t("counterparty.partnerAccount.place")}>
        <Radio.Group
          id={`${ids.account}-place`}
          optionType="button"
          value={place}
          options={[
            { value: "uz", label: t("counterparty.partnerAccount.places.uz") },
            { value: "abroad", label: t("counterparty.partnerAccount.places.abroad") },
          ]}
          onChange={(event) => {
            setPlace(event.target.value as BankPlace);
          }}
        />
      </FormField>
      <FormField
        id={ids.cur}
        label={t("counterparty.partnerAccount.currency")}
        hint={shown("unit")}
      >
        <Select
          id={ids.cur}
          value={currency}
          loading={lookups.isPending}
          status={shown("unit") ? "error" : undefined}
          options={(lookups.data?.currencies ?? []).map((item) => ({
            value: item.code,
            label: item.code,
          }))}
          style={{ width: "100%" }}
          onChange={setCurrency}
        />
      </FormField>
      <FormField
        id={ids.account}
        label={t(
          abroad ? "counterparty.partnerAccount.iban" : "counterparty.partnerAccount.account",
        )}
        hint={shown("account")}
      >
        <Input
          id={ids.account}
          className="pf-num"
          value={account}
          maxLength={42}
          autoComplete="off"
          status={shown("account") ? "error" : undefined}
          onChange={(event) => {
            setAccount(event.target.value);
          }}
        />
      </FormField>
      {abroad ? null : (
        <FormField id={ids.mfo} label={t("counterparty.partnerAccount.mfo")} hint={shown("mfo")}>
          <Input
            id={ids.mfo}
            className="pf-num"
            value={mfo}
            maxLength={10}
            autoComplete="off"
            status={shown("mfo") ? "error" : undefined}
            onChange={(event) => {
              setMfo(event.target.value);
            }}
          />
        </FormField>
      )}
      <FormField
        id={ids.swift}
        label={t(
          abroad
            ? "counterparty.partnerAccount.swift"
            : "counterparty.partnerAccount.swiftOptional",
        )}
        hint={shown("swift")}
      >
        <Input
          id={ids.swift}
          className="pf-num"
          value={swift}
          maxLength={11}
          autoComplete="off"
          status={shown("swift") ? "error" : undefined}
          onChange={(event) => {
            setSwift(event.target.value);
          }}
        />
      </FormField>
      <FormField
        id={ids.bank}
        label={t("counterparty.partnerAccount.bankName")}
        hint={t("counterparty.partnerAccount.bankNameHint")}
      >
        <Input
          id={ids.bank}
          value={bankName}
          maxLength={255}
          autoComplete="off"
          onChange={(event) => {
            setBankName(event.target.value);
          }}
        />
      </FormField>
      <FormField id={`${ids.account}-comment`} label={t("counterparty.partnerAccount.comment")}>
        <Input.TextArea
          id={`${ids.account}-comment`}
          rows={2}
          maxLength={2000}
          value={comment}
          onChange={(event) => {
            setComment(event.target.value);
          }}
        />
      </FormField>
    </FormSheet>
  );
}
