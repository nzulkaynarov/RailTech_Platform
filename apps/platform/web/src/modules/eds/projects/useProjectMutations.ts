import { useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";

import type { QueryClient } from "@tanstack/react-query";
import type { ProjectCard } from "../../../shared/api/generated/model";
import { getGetEdsProjectQueryKey } from "../../../shared/api/generated/platform-bff";
import { projectRef } from "./api";

/** WAY-OUT-3: a send mints a new client link — the link blocks of the project are read again. */
export function refreshClientLinks(client: QueryClient, objectId: string): void {
  const prefix = `/api/v1/eds/projects/${projectRef(objectId)}/documents/`;
  void client.invalidateQueries({
    predicate: (query) => {
      const head = query.queryKey[0];
      return typeof head === "string" && head.startsWith(prefix) && head.endsWith("/client-links");
    },
  });
}

/** Отказ «состояние уже другое» (409): карточка и реестры перечитываются. */
export function useRefreshCard(objectId: string): () => void {
  const client = useQueryClient();
  return useCallback(() => {
    void client.invalidateQueries({ queryKey: getGetEdsProjectQueryKey(projectRef(objectId)) });
    void client.invalidateQueries({
      predicate: (query) => query.queryKey[0] === "/api/v1/eds/projects",
    });
  }, [client, objectId]);
}

/**
 * После действия по договору или акту BFF отдаёт обновлённую карточку проекта: она кладётся в кэш (экран и обе вкладки
 * видят новый статус сразу), списки проектов и реестр «Все документы» перезапрашиваются — статус там меняется тоже.
 */
export function useApplyCard(objectId: string): (card: ProjectCard) => void {
  const client = useQueryClient();
  return useCallback(
    (card: ProjectCard) => {
      client.setQueryData(getGetEdsProjectQueryKey(projectRef(objectId)), card);
      refreshClientLinks(client, objectId);
      void client.invalidateQueries({
        predicate: (query) => {
          const head = query.queryKey[0];
          return head === "/api/v1/eds/projects" || head === "/api/v1/eds/documents";
        },
      });
    },
    [client, objectId],
  );
}
