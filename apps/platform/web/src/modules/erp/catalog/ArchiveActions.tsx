import { Alert, App, Button } from "antd";
import { useQueryClient } from "@tanstack/react-query";
import type { TFunction } from "i18next";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../../shared/api/errors";
import {
  getGetCatalogItemQueryKey,
  getListCatalogItemsQueryKey,
  useArchiveCatalogItem,
  useBulkArchiveCatalogItems,
  useBulkRestoreCatalogItems,
  useDeleteCatalogItem,
  useRestoreCatalogItem,
} from "../../../shared/api/generated/platform-bff";
import type {
  CatalogItemBulkResult,
  CatalogItemDetail,
  CatalogItemUsage,
} from "../../../shared/api/generated/model";
import { Dialog } from "../../../shared/ui/Dialog";
import { SelectionBar } from "../../../shared/ui/SelectionBar";
import { catalogErrorText } from "./errors";

/** «КП: КП-0071, КП-0072 и ещё 3», «Склад: 3 зап.»: где используется карточка, словами и с номерами. */
function usageText(t: TFunction, usage: readonly CatalogItemUsage[]): string {
  return usage
    .map((u) => {
      const label = t(`catalog:archive.usage.${u.kind}`);
      if (u.refs.length === 0)
        return `${label}: ${t("catalog:archive.usage.records", { count: u.count })}`;
      const numbers = u.refs.map((r) => r.number).join(", ");
      const more = u.count - u.refs.length;
      return `${label}: ${numbers}${more > 0 ? ` ${t("catalog:archive.usage.more", { count: more })}` : ""}`;
    })
    .join("; ");
}

/** Сводка пакета: что пропущено и почему (названы все причины). */
function skippedText(t: TFunction, result: CatalogItemBulkResult): string {
  const reasons = [
    ...new Set(result.skipped.map((s) => t(`catalog:archive.skip.${s.error}`))),
  ].join("; ");
  return t("catalog:archive.skipped", { count: result.skipped.length, reasons });
}

function useRefresh() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: getListCatalogItemsQueryKey() });
}

/** Тост «В архиве: N · Вернуть»: без вопроса, возврат — в одно нажатие. */
function useArchivedToast(onUndo: (ids: string[]) => void) {
  const { message } = App.useApp();
  const { t } = useTranslation("catalog");
  return (ids: string[]) => {
    const key = `archived-${ids.join("-")}`;
    message.open({
      key,
      type: "success",
      duration: 8,
      content: (
        <span>
          {t("archive.done", { count: ids.length })} ·{" "}
          <Button
            type="link"
            size="small"
            onClick={() => {
              message.destroy(key);
              onUndo(ids);
            }}
          >
            {t("archive.undo")}
          </Button>
        </span>
      ),
    });
  };
}

/**
 * Кнопки карточки: «В архив» (без вопроса) или «Вернуть из архива», «Удалить» (с подтверждением, только если карточку нигде
 * не используют). Используется — вместо «Удалить» названо, где, и остаётся «В архив». Обе кнопки защищены от двойного нажатия.
 */
export function ArchiveControls({
  card,
  onGone,
}: {
  card: CatalogItemDetail;
  /** Карточка удалена: окно закрывается */
  onGone: () => void;
}) {
  const { t } = useTranslation("catalog");
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const refresh = useRefresh();
  const [confirm, setConfirm] = useState(false);
  const [refusedUsage, setRefusedUsage] = useState<readonly CatalogItemUsage[] | null>(null);
  const archived = card.status === "ARCHIVED";
  // Замок от двойного нажатия: `isPending` обновляется позже, чем приходит второй щелчок
  const inflight = useRef(false);
  const settle = () => {
    inflight.current = false;
  };
  const once = (run: () => void) => {
    if (inflight.current) return;
    inflight.current = true;
    run();
  };
  const usage = refusedUsage ?? card.used_in;
  const saved = (next: CatalogItemDetail) => {
    queryClient.setQueryData(getGetCatalogItemQueryKey(next.id), next);
    void refresh();
  };
  const fail = (error: unknown) => {
    void message.error(catalogErrorText(t, error));
  };
  const restore = useRestoreCatalogItem({
    mutation: { onSuccess: saved, onError: fail, onSettled: settle },
  });
  const undo = useBulkRestoreCatalogItems({
    mutation: { onSuccess: () => void refresh(), onError: fail },
  });
  const toast = useArchivedToast((ids) => {
    undo.mutate({ data: { ids } });
  });
  const archive = useArchiveCatalogItem({
    mutation: {
      onSuccess: (next) => {
        saved(next);
        toast([next.id]);
      },
      onError: fail,
      onSettled: settle,
    },
  });
  const remove = useDeleteCatalogItem({
    mutation: {
      onSuccess: () => {
        setConfirm(false);
        void message.success(t("archive.deleted"));
        void refresh();
        onGone();
      },
      onError: (error) => {
        setConfirm(false);
        // карточку успели использовать: отказ называет где, остаётся «В архив»
        if (error instanceof ApiError && Array.isArray(error.details["used_in"])) {
          setRefusedUsage(error.details["used_in"] as CatalogItemUsage[]);
          return;
        }
        fail(error);
      },
      onSettled: settle,
    },
  });
  const busy = archive.isPending || restore.isPending || remove.isPending;
  return (
    <>
      <div className="pf-cat-actions">
        {archived ? (
          <Button
            loading={restore.isPending}
            disabled={busy}
            onClick={() => {
              once(() => {
                restore.mutate({ id: card.id });
              });
            }}
          >
            {t("archive.restore")}
          </Button>
        ) : (
          <Button
            loading={archive.isPending}
            disabled={busy}
            onClick={() => {
              once(() => {
                archive.mutate({ id: card.id });
              });
            }}
          >
            {t("archive.toArchive")}
          </Button>
        )}
        {usage.length === 0 ? (
          <Button
            danger
            disabled={busy}
            onClick={() => {
              setConfirm(true);
            }}
          >
            {t("archive.delete")}
          </Button>
        ) : null}
      </div>
      {archived ? <p className="pf-cat-note">{t("archive.archivedNote")}</p> : null}
      {usage.length > 0 ? (
        <Alert
          type="info"
          showIcon
          role="status"
          message={t("archive.usage.title")}
          description={
            <>
              <div>{usageText(t, usage)}</div>
              {archived ? null : <div>{t("archive.usage.hint")}</div>}
            </>
          }
        />
      ) : null}
      <Dialog
        open={confirm}
        danger
        title={t("archive.confirm.title", { name: card.name })}
        okLabel={t("archive.confirm.ok")}
        cancelLabel={t("cancel")}
        loading={remove.isPending}
        onOk={() => {
          once(() => {
            remove.mutate({ id: card.id });
          });
        }}
        onCancel={() => {
          setConfirm(false);
        }}
      >
        <p>{t("archive.confirm.text")}</p>
      </Dialog>
    </>
  );
}

/** Панель «Выбрано N · В архив» (или «Вернуть из архива» в виде «В архиве»): без вопроса, итог — тостом. */
export function CatalogBulkBar({
  ids,
  archived,
  onClear,
}: {
  ids: readonly string[];
  /** Выбраны карточки из архива: действие — вернуть */
  archived: boolean;
  onClear: () => void;
}) {
  const { t } = useTranslation("catalog");
  const { message } = App.useApp();
  const refresh = useRefresh();
  const inflight = useRef(false);
  const fail = (error: unknown) => {
    inflight.current = false;
    void message.error(catalogErrorText(t, error));
  };
  const finish = (result: CatalogItemBulkResult, text: string) => {
    if (result.skipped.length > 0) void message.warning(`${text}. ${skippedText(t, result)}`, 6);
    onClear();
    void refresh();
  };
  const restore = useBulkRestoreCatalogItems({
    mutation: {
      onSuccess: (result) => {
        finish(result, t("archive.restored", { count: result.done.length }));
      },
      onError: fail,
    },
  });
  const toast = useArchivedToast((back) => {
    restore.mutate({ data: { ids: back } });
  });
  const archive = useBulkArchiveCatalogItems({
    mutation: {
      onSuccess: (result) => {
        if (result.done.length > 0) toast(result.done);
        if (result.skipped.length > 0) void message.warning(skippedText(t, result), 6);
        onClear();
        void refresh();
      },
      onError: fail,
    },
  });
  const pending = archive.isPending || restore.isPending;
  const run = () => {
    if (inflight.current) return;
    inflight.current = true;
    if (archived) restore.mutate({ data: { ids: [...ids] } });
    else archive.mutate({ data: { ids: [...ids] } });
  };
  return (
    <SelectionBar count={ids.length} label={t("archive.bar")} onClear={onClear}>
      <Button loading={pending} onClick={run}>
        {archived ? t("archive.restore") : t("archive.toArchive")}
      </Button>
    </SelectionBar>
  );
}
