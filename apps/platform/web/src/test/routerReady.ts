/**
 * Разделы приложения грузятся лениво (`app/router`): первый `findBy…` после рендера или перехода оплачивал преобразование и
 * импорт всего раздела из своих 5 с и краснел на нагруженной машине. Здесь это ожидание вынесено за срок проверки: всякий
 * роутер тестов запоминается (подмена `createMemoryRouter` и `createBrowserRouter` в `setup.ts`), а `findBy…`, `waitFor` и
 * `waitForElementToBeRemoved` сначала дожидаются, пока он загрузит маршрут, и только потом отсчитывают срок. Отдельному тесту
 * делать для этого ничего не нужно.
 */
interface RouterLike {
  state: { initialized: boolean; navigation: { state: string } };
  subscribe(listener: (state: RouterLike["state"]) => void): () => void;
}

const live = new Set<RouterLike>();

const ready = (state: RouterLike["state"]) =>
  state.initialized && state.navigation.state === "idle";

export function trackRouter<R extends RouterLike>(router: R): R {
  live.add(router);
  return router;
}

export function forgetRouters(): void {
  live.clear();
}

export async function routersReady(): Promise<void> {
  const waiting = [...live]
    .filter((router) => !ready(router.state))
    .map(
      (router) =>
        new Promise<void>((resolve) => {
          const stop = router.subscribe((state) => {
            if (!ready(state)) return;
            stop();
            resolve();
          });
        }),
    );
  await Promise.all(waiting);
}
