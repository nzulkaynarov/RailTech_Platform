import { Button, Flex, Form } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { holderNames, whoSentence } from "../../../features/capabilities/holders";
import { useReasonOf } from "../../../shared/api/actionError";
import type { CalcSheet, CalcZoneState } from "../../../shared/api/generated/model";
import {
  useListCalcZoneCandidates,
  useSetCalcZoneExecutor,
} from "../../../shared/api/generated/platform-bff";
import { useNotify } from "../../../shared/notify/NotifyProvider";
import { EmployeePicker } from "../../../shared/ui/EmployeePicker";
import { ActionRow, ErrorNote } from "../../../shared/ui/FormParts";
import { calcRef, freeZones, takeFirstZone, useApplySheet, useRefreshCalc } from "./api";

export type Zone = CalcZoneState["zone"];

/**
 * «Взять расчёт» и «Назначить исполнителя»: ответ сервера кладётся в расчёт; после отказа расчёт перечитывается, чтобы
 * экран показал, как есть.
 */
function useNameExecutor(done: () => void) {
  const apply = useApplySheet();
  const refresh = useRefreshCalc();
  const errorText = useReasonOf("calc");
  const notify = useNotify();
  return useSetCalcZoneExecutor({
    mutation: {
      onSuccess: (next) => {
        apply(next);
        done();
      },
      onError: (error) => {
        notify.error(errorText(error));
        refresh();
        done();
      },
    },
  });
}

/** Фраза с именами; людей больше трёх — «Показать ещё N» раскрывает всех. */
export function PeopleSentence({
  people,
  sentence,
}: {
  people: readonly { name: string }[];
  sentence: (names: string) => string;
}) {
  const { t } = useTranslation("calc");
  const [open, setOpen] = useState(false);
  const rest = people.length - 3;
  return (
    <>
      {sentence(holderNames(t, people, open ? "all" : "shown"))}
      {rest > 0 && !open ? " " : null}
      {rest > 0 && !open ? (
        <Button
          type="link"
          size="small"
          className="pf-inline-more"
          onClick={() => {
            setOpen(true);
          }}
        >
          {t("sheet.zoneMore", { count: rest })}
        </Button>
      ) : null}
    </>
  );
}

/** Строка свободной зоны: кто может взять и то действие, что доступно сотруднику. */
function FreeZone({
  sheet,
  state,
  primary,
  onAssign,
}: {
  sheet: CalcSheet;
  state: CalcZoneState;
  primary: boolean;
  onAssign: (zone: Zone) => void;
}) {
  const { t } = useTranslation("calc");
  const notify = useNotify();
  const zone = t(`zoneExecutor.zone.${state.zone}`);
  const take = useNameExecutor(() => undefined);
  return (
    <Flex vertical gap="small">
      <div>
        {t("zoneExecutor.free", { zone })}{" "}
        {state.who_can.length === 0 ? (
          t("capabilities:denied.nobodyHolds")
        ) : state.who_can.every((p) => p.assign === true) ? (
          whoSentence(t, state.who_can)
        ) : (
          <PeopleSentence
            people={state.who_can}
            sentence={(names) => t("zoneExecutor.takers", { names })}
          />
        )}
      </div>
      {state.can_take || state.can_assign ? (
        <ActionRow>
          {state.can_take ? (
            <Button
              type={primary ? "primary" : "default"}
              aria-label={t("zoneExecutor.takeZone", { zone })}
              loading={take.isPending}
              onClick={() => {
                take.mutate(
                  { number: calcRef(sheet.number), zone: state.zone, data: {} },
                  {
                    onSuccess: () => {
                      notify.success(t("zoneExecutor.taken", { zone }));
                    },
                  },
                );
              }}
            >
              {t("zoneExecutor.take")}
            </Button>
          ) : null}
          {state.can_assign ? (
            <Button
              aria-label={t("zoneExecutor.assignZone", { zone })}
              onClick={() => {
                onAssign(state.zone);
              }}
            >
              {t("zoneExecutor.assign")}
            </Button>
          ) : null}
        </ActionRow>
      ) : null}
    </Flex>
  );
}

/** Свободные зоны расчёта; главная кнопка на экране одна — у первой зоны, которую можно взять. */
export function FreeZones({
  sheet,
  onAssign,
}: {
  sheet: CalcSheet;
  onAssign: (zone: Zone) => void;
}) {
  const first = takeFirstZone(sheet);
  const zones = freeZones(sheet);
  if (!zones.length) return null;
  // Между зонами больше, чем внутри зоны: кнопки одной не должны читаться вместе с фразой другой
  return (
    <Flex vertical gap="middle">
      {zones.map((state) => (
        <FreeZone
          key={state.zone}
          sheet={sheet}
          state={state}
          primary={state.zone === first}
          onAssign={onAssign}
        />
      ))}
    </Flex>
  );
}

/**
 * Свободные зоны в окне «Задание» заявки (туда ведёт строка колокольчика «нужен исполнитель»): те же строки и действия,
 * выбор исполнителя — здесь же, вместо них.
 */
export function ZonesToName({ sheet }: { sheet: CalcSheet }) {
  const { t } = useTranslation("calc");
  const titleId = useId();
  const [zone, setZone] = useState<Zone | null>(null);
  const free = freeZones(sheet);
  if (!free.length) return null;
  // Зону уже кто-то взял — выбирать некого: форма закрывается вместе с действием
  if (zone && free.some((z) => z.zone === zone && z.can_assign)) {
    return (
      <AssignExecutorForm
        key={zone}
        sheet={sheet}
        zone={zone}
        onClose={() => {
          setZone(null);
        }}
      />
    );
  }
  return (
    <section aria-labelledby={titleId}>
      <h3 id={titleId} className="pf-calc-task-title">
        {t("zoneExecutor.title")}
      </h3>
      <FreeZones sheet={sheet} onAssign={setZone} />
    </section>
  );
}

/** Выбор исполнителя из тех, кого называет сервер (действующие держатели права зоны), — в боковом окне расчёта. */
export function AssignExecutorForm({
  sheet,
  zone,
  onClose,
}: {
  sheet: CalcSheet;
  zone: Zone;
  onClose: () => void;
}) {
  const { t } = useTranslation("calc");
  const titleId = useId();
  const fieldId = useId();
  const errorText = useReasonOf("calc");
  const notify = useNotify();
  const [form] = Form.useForm<{ executor: string }>();
  const candidates = useListCalcZoneCandidates(calcRef(sheet.number), zone);
  const assign = useNameExecutor(onClose);
  const options = (candidates.data?.items ?? []).map((row) => ({
    id: String(row.id),
    name: row.name,
  }));
  return (
    <section className="pf-calc-panel-form" aria-labelledby={titleId}>
      <h3 className="pf-fp-title" id={titleId}>
        {t("zoneExecutor.formTitle", { zone: t(`zoneExecutor.zone.${zone}`) })}
      </h3>
      <Form<{ executor: string }>
        form={form}
        layout="vertical"
        onFinish={({ executor }) => {
          const name = options.find((o) => o.id === executor)?.name ?? "";
          assign.mutate(
            { number: calcRef(sheet.number), zone, data: { executor: Number(executor) } },
            {
              onSuccess: () => {
                notify.success(t("zoneExecutor.assigned", { name }));
              },
            },
          );
        }}
      >
        <Form.Item
          name="executor"
          label={t("zoneExecutor.person")}
          htmlFor={fieldId}
          rules={[{ required: true, message: t("zoneExecutor.personRequired") }]}
        >
          <PickerField
            id={fieldId}
            options={options}
            loading={candidates.isLoading}
            placeholder={t("zoneExecutor.placeholder")}
            emptyText={t("zoneExecutor.empty")}
            disabled={candidates.isError}
          />
        </Form.Item>
        <Flex vertical gap="small">
          <ErrorNote message={candidates.error ? errorText(candidates.error) : null} />
          <ActionRow>
            <Button
              type="primary"
              htmlType="submit"
              loading={assign.isPending}
              disabled={candidates.isError}
            >
              {t("zoneExecutor.submit")}
            </Button>
            <Button onClick={onClose}>{t("add.cancel")}</Button>
          </ActionRow>
        </Flex>
      </Form>
    </section>
  );
}

/** `EmployeePicker` полем формы: значение и изменение даёт `Form.Item`. */
function PickerField({
  value,
  onChange,
  ...props
}: Omit<Parameters<typeof EmployeePicker>[0], "value" | "onChange"> & {
  value?: string;
  onChange?: (id: string | undefined) => void;
}) {
  return (
    <EmployeePicker
      {...props}
      value={value}
      onChange={(id) => {
        onChange?.(id);
      }}
    />
  );
}
