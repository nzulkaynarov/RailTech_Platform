import { useCallback, useEffect, useRef, useState } from "react";

import { useGetImportJob, useStartImportJob } from "../../../../shared/api/generated/platform-bff";
import type { ImportJob } from "../../../../shared/api/generated/model";

const POLL_MS = 1000;

type Kind = "check" | "apply";

export interface ImportJobState {
  /** запущена и ещё не дала итога (ответ на запуск или опрос идёт) */
  running: boolean;
  /** итог последнего запуска: проверка и создание различаются полем `checked` / `applied` */
  done: ImportJob | null;
  /** код причины отказа работы или сбоя запуска; ничего не записано наполовину */
  failed: string | null;
  /** причина отказа самого запуска (нет права, импорт закрыт) — как у обычного действия */
  startError: unknown;
  /** «обработано N из M», пока идёт; `null` — число ещё не пришло */
  progress: { done: number; total: number } | null;
  /** работа потерялась (обработчик перезапущен) и запущена снова: «Продолжаю…» */
  resuming: boolean;
  /** запись уже шла (её запустил другой сотрудник или это окно ранее): присоединились к ней */
  joined: boolean;
  /** запустить; живой считается только последний запуск — итог прежнего не показывается */
  run: (importId: string) => void;
}

/** Проверка или создание прайса фоном (ERP `ai/imports/{id}/jobs`): запуск отвечает сразу, состояние опрашивается раз в
 *  секунду, пока идёт. Повторное создание, пока идёт первое, ERP отдаёт то же — второй записи нет. */
export function useImportJob(kind: Kind, importId: string): ImportJobState {
  const start = useStartImportJob();
  const [job, setJob] = useState<string | null>(null);
  const [joined, setJoined] = useState(false);
  const status = useGetImportJob(importId, job ?? "", {
    query: {
      enabled: job !== null,
      refetchInterval: (query) => (query.state.data?.state === "running" ? POLL_MS : false),
    },
  });
  const data = job !== null && !status.isError ? status.data : undefined;
  const refetch = status.refetch;
  const current = useRef<string | null>(null);
  const startJob = start.mutate;
  const busy = useRef(false);
  const run = useCallback(
    (id: string) => {
      // создание не запускается повторно, пока идёт запуск или опрос первого: вторая запись исключена и на этом конце
      if (kind === "apply") {
        if (busy.current) return;
        busy.current = true; // до перерисовки: два нажатия подряд не дают двух запусков
      }
      startJob(
        { id, data: { kind } },
        {
          onSuccess: (started) => {
            // тот же идентификатор после отказа: прежний итог в кэше не показываем
            if (started.job_id === current.current) void refetch();
            current.current = started.job_id;
            setJoined(started.joined === true);
            setJob(started.job_id);
          },
        },
      );
    },
    [startJob, kind, refetch],
  );
  const running =
    start.isPending ||
    (job !== null && !status.isError && (data === undefined || data.state === "running"));
  useEffect(() => {
    busy.current = running;
  }, [running]);
  return {
    running,
    done: data?.state === "done" ? data : null,
    failed:
      data?.state === "failed"
        ? (data.error ?? "IMPORT_FAILED")
        : status.isError
          ? "IMPORT_FAILED"
          : null,
    startError: start.error,
    progress:
      running && data?.state === "running" && data.total != null && data.total > 0
        ? { done: data.done ?? 0, total: data.total }
        : null,
    resuming: running && data?.state === "running" && data.restarted === true,
    joined: running && joined,
    run,
  };
}
