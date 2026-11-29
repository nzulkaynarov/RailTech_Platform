import { Input, Select } from "antd";
import { useId } from "react";
import { useTranslation } from "react-i18next";

import type { PriceRequestAnswerChannel } from "../../../shared/api/generated/model";
import { companyToday } from "../../../shared/lib/dates";
import { DateField } from "../../../shared/ui/DateField";
import { FormField } from "../../../shared/ui/FormParts";
import { SOURCE_CHANNELS, type SourceValue, sourceProblems } from "./partnerSource";

/** Три поля «как, от кого, когда» — общая часть «Внести ответ партнёра» и «Подтвердить актуальность». */
export function SourceFields({
  value,
  touched,
  onChange,
}: {
  value: SourceValue;
  touched: boolean;
  onChange: (value: SourceValue) => void;
}) {
  const { t } = useTranslation("stock");
  const ids = { channel: useId(), from: useId(), date: useId() };
  const bad = sourceProblems(value);
  return (
    <fieldset className="pf-calc-proposal">
      <legend>{t("partnerSource.title")}</legend>
      <div className="pf-calc-stack">
        <FormField
          id={ids.channel}
          label={t("partnerSource.channel")}
          hint={touched && bad.channel ? t("partnerSource.channelRequired") : undefined}
        >
          <Select
            id={ids.channel}
            status={touched && bad.channel ? "error" : undefined}
            placeholder={t("partnerSource.channelPlaceholder")}
            value={value.channel}
            onChange={(channel: PriceRequestAnswerChannel) => {
              onChange({ ...value, channel });
            }}
            options={SOURCE_CHANNELS.map((channel) => ({
              value: channel,
              label: t(`partnerSource.channels.${channel}`),
            }))}
            style={{ width: "100%" }}
          />
        </FormField>
        <FormField
          id={ids.from}
          label={t("partnerSource.from")}
          hint={touched && bad.from ? t("partnerSource.fromRequired") : undefined}
        >
          <Input
            id={ids.from}
            aria-required
            maxLength={200}
            status={touched && bad.from ? "error" : undefined}
            value={value.from}
            onChange={(event) => {
              onChange({ ...value, from: event.target.value });
            }}
          />
        </FormField>
        <FormField
          id={ids.date}
          label={t("partnerSource.date")}
          hint={touched && bad.date ? t("partnerSource.dateRequired") : undefined}
        >
          <DateField
            id={ids.date}
            aria-required
            allowClear={false}
            max={companyToday()}
            status={touched && bad.date ? "error" : undefined}
            value={value.date}
            onChange={(date) => {
              onChange({ ...value, date });
            }}
          />
        </FormField>
      </div>
    </fieldset>
  );
}
