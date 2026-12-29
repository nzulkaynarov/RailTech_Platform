import { useQueryClient } from "@tanstack/react-query";
import { Alert, App, Button } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { useAuth } from "../../app/auth/useAuth";
import type { Profile } from "../../shared/api/generated/model";
import {
  getGetProfileQueryKey,
  useClearDeputy,
  useListDeputyCandidates,
  useSetDeputy,
} from "../../shared/api/generated/platform-bff";
import { useFormat } from "../../shared/lib/useFormat";
import { ActionRow } from "../../shared/ui/FormParts";
import { ContextualSaveBar } from "../../shared/ui/ContextualSaveBar";
import { ReplacementGapNote } from "../signing-block/ReplacementGapNote";
import { DEPUTY_ISO as ISO, DeputyFields } from "./DeputyFields";
import { profileErrorText } from "./errors";
import { Section } from "./Section";

/**
 * «Замещение»: «На время отсутствия мои задачи видит {сотрудник} с {дата} по {дата}». Данные — в CRM; заместитель видит
 * очередь строками «за {имя}», права на объекты у него свои. Ниже — те, за кого замещает сам сотрудник.
 */
export function DeputySection({ profile }: { profile: Profile }) {
  const { t } = useTranslation("profile");
  const { message } = App.useApp();
  const format = useFormat();
  const queryClient = useQueryClient();
  const base = useId();
  const { me } = useAuth();
  const candidates = useListDeputyCandidates();
  const deputy = profile.deputy;
  const [who, setWho] = useState<string | undefined>(deputy?.user_id);
  const [from, setFrom] = useState<Dayjs | null>(deputy ? dayjs(deputy.date_from) : null);
  const [to, setTo] = useState<Dayjs | null>(deputy ? dayjs(deputy.date_to) : null);
  const [incomplete, setIncomplete] = useState(false);

  const done = (next: Profile, text: string) => {
    queryClient.setQueryData(getGetProfileQueryKey(), next);
    void message.success(text);
  };
  const set = useSetDeputy({
    mutation: {
      onSuccess: (next) => {
        done(next, t("deputy.saved"));
      },
    },
  });
  const clear = useClearDeputy({
    mutation: {
      onSuccess: (next) => {
        setWho(undefined);
        setFrom(null);
        setTo(null);
        done(next, t("deputy.cleared"));
      },
    },
  });

  const submit = () => {
    if (!who || !from || !to) {
      setIncomplete(true);
      return;
    }
    setIncomplete(false);
    set.mutate({
      data: { deputy_id: who, date_from: from.format(ISO), date_to: to.format(ISO) },
    });
  };
  const isDirty =
    who !== deputy?.user_id ||
    (from ? from.format(ISO) : null) !== (deputy?.date_from ?? null) ||
    (to ? to.format(ISO) : null) !== (deputy?.date_to ?? null);
  const error = set.isError
    ? profileErrorText(t, "deputy", set.error)
    : clear.isError
      ? profileErrorText(t, "deputy", clear.error)
      : incomplete
        ? t("deputy.required")
        : null;

  return (
    <Section title={t("deputy.title")} lead={t("deputy.lead")} testId="profile-deputy">
      <p data-testid="deputy-sentence">
        {deputy
          ? t("deputy.sentence", {
              name: deputy.name,
              from: format.date(deputy.date_from, "date"),
              to: format.date(deputy.date_to, "date"),
            })
          : t("deputy.none")}
      </p>
      {error ? <Alert type="error" showIcon role="alert" message={error} /> : null}
      <DeputyFields
        base={base}
        who={who}
        from={from}
        to={to}
        options={candidates.data ?? []}
        loading={candidates.isPending}
        onWho={setWho}
        onFrom={setFrom}
        onTo={setTo}
      />
      <ReplacementGapNote
        key={me.id}
        holder={{ id: me.id, name: me.name }}
        deputy={candidates.data?.find((c) => c.id === who)}
        from={from}
        to={to}
      />
      <ContextualSaveBar
        className="pf-profile-save-dock"
        visible={isDirty}
        saveLabel={deputy ? t("deputy.change") : t("deputy.set")}
        loading={set.isPending}
        onSave={submit}
        onDiscard={() => {
          setWho(deputy?.user_id);
          setFrom(deputy ? dayjs(deputy.date_from) : null);
          setTo(deputy ? dayjs(deputy.date_to) : null);
          setIncomplete(false);
          set.reset();
        }}
      />
      {deputy ? (
        <ActionRow>
          <Button
            danger
            loading={clear.isPending}
            onClick={() => {
              clear.mutate();
            }}
          >
            {t("deputy.clear")}
          </Button>
        </ActionRow>
      ) : null}
      {profile.covering.length > 0 ? (
        <ul className="pf-profile-covering" data-testid="covering-list">
          {profile.covering.map((c) => (
            <li key={c.user_id}>
              {t("deputy.covering", {
                name: c.name,
                from: format.date(c.date_from, "date"),
                to: format.date(c.date_to, "date"),
              })}
            </li>
          ))}
        </ul>
      ) : null}
    </Section>
  );
}
