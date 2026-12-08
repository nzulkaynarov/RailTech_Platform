import { useGetProfile } from "../api/generated/platform-bff";

/**
 * Тестовые компании скрыты из рабочих списков: переключатель «Показывать тестовые» известен и выключен
 * (пока профиль не загрузился — не скрыты, подсказку не показываем).
 */
export function useTestHidden(): boolean {
  const profile = useGetProfile({ query: { staleTime: 60_000 } });
  return profile.data?.show_test === false;
}
