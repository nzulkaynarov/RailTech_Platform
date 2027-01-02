import { useListEdsImportTypes } from "../../../shared/api/generated/platform-bff";

/**
 * Дверь «Импорт»: показывать ли загрузку, спрашиваем у сервера тем же вопросом, что и само окно (`GET /eds/imports/types`),
 * а не гадаем по правам на клиенте. Отказ сервера — двери нет.
 */
export function useImportDoor() {
  const query = useListEdsImportTypes({ query: { retry: false } });
  const types = query.data?.types ?? [];
  return {
    settled: !query.isPending,
    /** Может ли грузить хоть что-то, а с `type` — именно этот тип */
    may: (type?: string) => (type ? types.includes(type) : types.length > 0),
  };
}
