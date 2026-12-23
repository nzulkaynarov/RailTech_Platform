import { useReasonOf } from "../../../shared/api/actionError";
import { Button, Flex } from "antd";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  useGetCalcRequestCard,
  useListCalcExecutors,
  useSetCalcRequestExecutor,
} from "../../../shared/api/generated/platform-bff";
import { EmployeePicker } from "../../../shared/ui/EmployeePicker";
import { ErrorNote } from "../../../shared/ui/FormParts";
import { calcRef, useRefreshCalc } from "./api";

/** Выбор коллеги: список готовит ERP (активные сотрудники с правом вести заявки); выбор сразу передаёт заявку. */
function HandOverPicker({
  number,
  current,
  onDone,
}: {
  number: string;
  current?: number;
  onDone: () => void;
}) {
  const { t } = useTranslation("calc");
  const refresh = useRefreshCalc();
  const errorText = useReasonOf("calc");
  const [error, setError] = useState<string | null>(null);
  // Выбор закрывает список сам: до ответа ERP поле не убираем, иначе итог передачи потеряется
  const sent = useRef(false);
  const options = useListCalcExecutors(calcRef(number));
  const hand = useSetCalcRequestExecutor({
    mutation: {
      onSuccess: () => {
        refresh();
        onDone();
      },
      onError: (e) => {
        sent.current = false;
        setError(errorText(e));
      },
    },
  });
  const rows = (options.data?.items ?? [])
    .filter((row) => row.id !== current)
    .map((row) => ({ id: String(row.id), name: row.name, position: row.position }));
  return (
    <Flex vertical flex="1 1 15rem">
      <EmployeePicker
        id={`executor-${number}`}
        value={undefined}
        options={rows}
        loading={options.isLoading || hand.isPending}
        aria-label={t("executor.label")}
        placeholder={t("executor.placeholder")}
        emptyText={t("executor.empty")}
        allowClear={false}
        defaultOpen
        onOpenChange={(open) => {
          if (!open && !sent.current) onDone();
        }}
        onChange={(id) => {
          if (!id) return;
          setError(null);
          sent.current = true;
          hand.mutate({ number: calcRef(number), data: { executor: Number(id) } });
        }}
      />
      <ErrorNote message={error} />
    </Flex>
  );
}

/**
 * «Исполнитель» заявки — наш человек, чьи имя, телефон и почта стоят в КП; «Передать коллеге» открывает выбор коллеги.
 * Читает карточку заявки (она есть и у заявок с расчётом): кнопка видна, когда `can_hand_over`.
 */
export function Executor({ number, labelled = false }: { number: string; labelled?: boolean }) {
  const { t } = useTranslation("calc");
  const query = useGetCalcRequestCard(calcRef(number));
  const [picking, setPicking] = useState(false);
  const card = query.data;
  if (!card) return null;
  return (
    <Flex wrap gap="small" align="center" className="pf-head-note" data-testid="request-executor">
      {labelled ? <span className="pf-hint">{t("executor.label")}:</span> : null}
      <span className="pf-calc-executor-name">{card.executor?.name ?? t("executor.none")}</span>
      {card.can_hand_over === true ? (
        picking ? (
          <HandOverPicker
            number={number}
            current={card.executor?.id}
            onDone={() => {
              setPicking(false);
            }}
          />
        ) : (
          <Button
            size="small"
            onClick={() => {
              setPicking(true);
            }}
          >
            {t("executor.handOver")}
          </Button>
        )
      ) : null}
    </Flex>
  );
}
