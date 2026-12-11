import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import type { TelegramLink } from "../../shared/api/generated/model";
import {
  getGetNotificationSettingsQueryKey,
  getGetProfileQueryKey,
  useCreateTelegramLink,
  useGetProfile,
} from "../../shared/api/generated/platform-bff";

const POLL_MS = 3000;

/**
 * Привязка Telegram сотрудником: одноразовая ссылка-билет (`t.me/<бот>?start=…`, 10 минут), опрос профиля, пока бот
 * не подтвердит привязку, и срок билета. Одна на профиль («Telegram для уведомлений») и шаг первого входа.
 * `onLinked` вызывается один раз, когда привязка подтвердилась уже после выпуска билета.
 */
export function useTelegramBinding({
  linked,
  onLinked,
}: {
  linked: boolean;
  onLinked?: () => void;
}) {
  const queryClient = useQueryClient();
  const [ticket, setTicket] = useState<TelegramLink | null>(null);
  const [expired, setExpired] = useState(false);
  const watching = ticket !== null && !expired;
  // Тот же запрос профиля, что у страницы; пока билет жив — опрос.
  useGetProfile({ query: { refetchInterval: watching ? POLL_MS : false } });
  const wasLinked = useRef(linked);

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: getGetProfileQueryKey() });
    void queryClient.invalidateQueries({ queryKey: getGetNotificationSettingsQueryKey() });
  };
  const create = useCreateTelegramLink({
    mutation: {
      onSuccess: (next) => {
        setExpired(false);
        setTicket(next);
      },
    },
  });

  // Бот подтвердил привязку.
  useEffect(() => {
    if (linked && !wasLinked.current && ticket) {
      setTicket(null);
      refresh();
      onLinked?.();
    }
    wasLinked.current = linked;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- реагируем только на смену признака привязки
  }, [linked]);

  // Срок ссылки вышел — «получите новую».
  useEffect(() => {
    if (!ticket) return;
    const left = new Date(ticket.expires_at).getTime() - Date.now();
    const timer = window.setTimeout(
      () => {
        setExpired(true);
      },
      Math.max(0, left),
    );
    return () => {
      window.clearTimeout(timer);
    };
  }, [ticket]);

  return {
    ticket,
    expired,
    watching,
    create,
    refresh,
    /** Выпустить новую ссылку. */
    issue: () => {
      create.mutate();
    },
    /** Закрыть билет (окно профиля). */
    drop: () => {
      setTicket(null);
    },
  };
}
