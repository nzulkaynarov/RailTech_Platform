# Эталонные экраны Платформы и Cabinet

Статус: действует · владелец: лид · обновлено: 2026-12-26 (UI-REF-1, программа UI-STANDARD)

Снимки главных экранов, с которыми сверяют изменённый экран: в задаче называют эталон того же образца, ревьюер кладёт
новый экран рядом с ним. Стандарт — [ui-standard.md](ui-standard.md) §4 и §11. Ширины — 1512, 1920 (широкий экран,
замечание владельца 2026-12-24) и 390; снимается видимая часть окна, а не вся страница: то, что под сгибом, и есть
предмет проверки. Данные — только демонстрационные (MSW), часы остановлены.

## Эталоны

Ни одного нарушения геометрии, включая известные списком, — это проверяет спек.

| Экран | Адрес | Кто открывает | Эталон чего | Что видно | Снимки |
|---|---|---|---|---|---|
| Счета клиентов | `/eds/payments` | директор | реестр: фильтры-отрезки, поиск, таблица, суммы вправо; на 390 — карточки | Чисто на трёх ширинах; на 390 отрезки фильтра стоят в три ряда, все видны. | [1512](../screens/reference/platform/invoices-1512.png) · [1920](../screens/reference/platform/invoices-1920.png) · [390](../screens/reference/platform/invoices-390.png) |
| Заявка в боковой панели | `/erp/requests?request=ЗВ-2026-120&panel=open&tab=task` | директор | боковая панель у реестра: «подпись — значение», блок «Сейчас ждём», действие внизу | Панель ровная; на 390 — лист на весь экран, одна колонка. | [1512](../screens/reference/platform/request-panel-1512.png) · [1920](../screens/reference/platform/request-panel-1920.png) · [390](../screens/reference/platform/request-panel-390.png) |
| Заказ партнёру | `/erp/stock/ЗП-2026-028` | директор | карточка объекта: действия в шапке, одна главная, состав таблицей, сведения в панели | Действия видны без прокрутки; на 390 кнопки столбиком одной ширины. | [1512](../screens/reference/platform/supply-order-1512.png) · [1920](../screens/reference/platform/supply-order-1920.png) · [390](../screens/reference/platform/supply-order-390.png) |
| Служебная записка на согласовании | `/eds/approvals/СЗ-2026%2F014` | директор | карточка решения: текст, вложения, комментарий, решение под ним | Всё нужное для решения на первом экране; неактивные кнопки объяснены одной строкой. | [1512](../screens/reference/platform/approval-card-1512.png) · [1920](../screens/reference/platform/approval-card-1920.png) · [390](../screens/reference/platform/approval-card-390.png) |
| Карточка сотрудника | `/admin/org/u-demo-accountant` | директор | карточка в две колонки: сводка, основное слева, боковые блоки справа | Одинаковые промежутки, на 1920 колонки не растянуты в пустоту. | [1512](../screens/reference/platform/employee-card-1512.png) · [1920](../screens/reference/platform/employee-card-1920.png) · [390](../screens/reference/platform/employee-card-390.png) |
| Новый внутренний документ | `/eds/new?type=memo` | директор | форма колонками по шагам: ширина поля по содержимому | Поля по содержимому; на 1920 справа в блоке остаётся место — это норма §4, а не растянутое поле. | [1512](../screens/reference/platform/new-memo-1512.png) · [1920](../screens/reference/platform/new-memo-1920.png) · [390](../screens/reference/platform/new-memo-390.png) |
| Окно «Отправка» | `/eds/drafts/КП-2026%2F115` → «Одобрить КП» | директор | окно отправки: кому, как, от кого, язык, файл; две кнопки | Ровное окно; на 390 кнопки во всю ширину. | [1512](../screens/reference/platform/send-window-1512.png) · [1920](../screens/reference/platform/send-window-1920.png) · [390](../screens/reference/platform/send-window-390.png) |
| Окно подписи договора | `/dashboard/queue?signing=<id>` | директор | широкая панель решения с просмотрщиком документа и кнопками внизу | Кнопки закреплены внизу, документ виден на всех ширинах. | [1512](../screens/reference/platform/signing-window-1512.png) · [1920](../screens/reference/platform/signing-window-1920.png) · [390](../screens/reference/platform/signing-window-390.png) |
| Настройки «Время и сроки» | `/admin/timing` | администратор | страница настроек колонками | Три колонки, поля по содержимому, на 390 — одна колонка. | [1512](../screens/reference/platform/settings-timing-1512.png) · [1920](../screens/reference/platform/settings-timing-1920.png) · [390](../screens/reference/platform/settings-timing-390.png) |
| Настройки «Зоны ответственности» | `/admin/zones` | директор | таблица внутри настроек; на 390 — список без таблицы | Чисто; «Столбцы» стоят отдельной строкой над таблицей. | [1512](../screens/reference/platform/settings-zones-1512.png) · [1920](../screens/reference/platform/settings-zones-1920.png) · [390](../screens/reference/platform/settings-zones-390.png) |
| Cabinet · главная | `/` | клиент | список дел клиента с главной кнопкой и боковым блоком | Кнопки одной ширины; на 1920 страница по центру, ничего не растянуто. | [1512](../screens/reference/cabinet/home-1512.png) · [1920](../screens/reference/cabinet/home-1920.png) · [390](../screens/reference/cabinet/home-390.png) |
| Cabinet · заявка | `/requests/501` | клиент | карточка объекта клиента: статус, сведения в две колонки, связанные документы | Чисто на трёх ширинах. | [1512](../screens/reference/cabinet/request-1512.png) · [1920](../screens/reference/cabinet/request-1920.png) · [390](../screens/reference/cabinet/request-390.png) |
| Cabinet · поставки | `/deliveries` | клиент | группы по проекту со строками и действиями клиента | На широком экране статус и даты далеко от названия, но колонка одна и ровная. | [1512](../screens/reference/cabinet/deliveries-1512.png) · [1920](../screens/reference/cabinet/deliveries-1920.png) · [390](../screens/reference/cabinet/deliveries-390.png) |
| Cabinet · все документы | `/documents` | клиент | реестр клиента с фильтрами; список на телефоне | Фильтры в одну строку, на 390 — карточки «подпись — значение». | [1512](../screens/reference/cabinet/documents-1512.png) · [1920](../screens/reference/cabinet/documents-1920.png) · [390](../screens/reference/cabinet/documents-390.png) |

## Ждут перестановки

Показывать как образец нельзя. Снимки — «до»; после исправления экран переезжает в первую таблицу (в спеке —
`reference: true`).

| Экран | Адрес | Почему не образец | Снимки «до» |
|---|---|---|---|
| Задачи | `/dashboard/queue` | на 390 четыре плитки занимают экран, первое действие — под сгибом | [1512](../screens/reference/platform/tasks-1512.png) · [1920](../screens/reference/platform/tasks-1920.png) · [390](../screens/reference/platform/tasks-390.png) |
| Лиды | `/crm/leads` | имя в «Ведёт» обрезано («Демо Менедж…») при свободном месте в соседних колонках | [1512](../screens/reference/platform/leads-1512.png) · [1920](../screens/reference/platform/leads-1920.png) · [390](../screens/reference/platform/leads-390.png) |
| Карточка лида с перепиской | `/crm/leads?lead=L-2081&panel=open&tab=dialog` | пояснительный абзац над кнопками; на 1512 кнопки в два ряда, «Закрыть» одна во втором | [1512](../screens/reference/platform/lead-conversation-1512.png) · [1920](../screens/reference/platform/lead-conversation-1920.png) · [390](../screens/reference/platform/lead-conversation-390.png) |
| Карточка контрагента | `/crm/clients?partner=2&panel=open&tab=card` | кнопки переносятся рядами 3 + 1 и 2 + 2 | [1512](../screens/reference/platform/counterparty-card-1512.png) · [1920](../screens/reference/platform/counterparty-card-1920.png) · [390](../screens/reference/platform/counterparty-card-390.png) |
| Заявки | `/erp/requests` | ответственный обрезан («Демо Менедж…»); на 390 в карточке пустые «—» без подписи | [1512](../screens/reference/platform/requests-1512.png) · [1920](../screens/reference/platform/requests-1920.png) · [390](../screens/reference/platform/requests-390.png) |
| Расчёт по заявке | `/erp/calc/ЗВ-2026-097` | известные нарушения `left-edge` в списке геометрии; обрезаны «Зарезервироват…», партнёр и единица «ко…» | [1512](../screens/reference/platform/calculation-1512.png) · [1920](../screens/reference/platform/calculation-1920.png) · [390](../screens/reference/platform/calculation-390.png) |
| Карточка КП | `/eds/drafts/КП-2026%2F115` | ждёт перестановки по замечанию владельца (макет готовится) | [1512](../screens/reference/platform/quote-card-1512.png) · [1920](../screens/reference/platform/quote-card-1920.png) · [390](../screens/reference/platform/quote-card-390.png) |
| Проекты | `/eds/projects` | на 1920 колонка «Клиент» почти пустая, а «Для клиента» в три строки и ответственный обрезан | [1512](../screens/reference/platform/projects-1512.png) · [1920](../screens/reference/platform/projects-1920.png) · [390](../screens/reference/platform/projects-390.png) |
| Карточка проекта | `/eds/projects/ПР-2026-104` | ждёт перестановки по замечанию владельца; кнопка «Выставить счёт…» отдельной строкой | [1512](../screens/reference/platform/project-card-1512.png) · [1920](../screens/reference/platform/project-card-1920.png) · [390](../screens/reference/platform/project-card-390.png) |
| Карточка счёта (бухгалтер) | `/eds/payments/142` | подтверждение оплаты — главное действие — под сгибом на всех ширинах | [1512](../screens/reference/platform/invoice-card-1512.png) · [1920](../screens/reference/platform/invoice-card-1920.png) · [390](../screens/reference/platform/invoice-card-390.png) |
| Склад | `/erp/stock` | «Столбцы» отдельной строкой между фильтром и шапкой таблицы; два ряда вкладок | [1512](../screens/reference/platform/stock-1512.png) · [1920](../screens/reference/platform/stock-1920.png) · [390](../screens/reference/platform/stock-390.png) |
| Товары | `/erp/catalog` | на 390 над каждой карточкой одинокий флажок, фильтры занимают пол-экрана | [1512](../screens/reference/platform/catalog-1512.png) · [1920](../screens/reference/platform/catalog-1920.png) · [390](../screens/reference/platform/catalog-390.png) |
| Все документы | `/eds/documents?scope=all` | ответственный обрезан («Демо Ме…») на 1920, «Открыть письмо» в две строки | [1512](../screens/reference/platform/documents-1512.png) · [1920](../screens/reference/platform/documents-1920.png) · [390](../screens/reference/platform/documents-390.png) |
| Входящее письмо | `/eds/inbox/ВХ-104%2F26` | резолюция — главное действие — под сгибом: сверху блок с неактивной кнопкой и шаги | [1512](../screens/reference/platform/incoming-letter-1512.png) · [1920](../screens/reference/platform/incoming-letter-1920.png) · [390](../screens/reference/platform/incoming-letter-390.png) |
| Входящие | `/eds/inbox` | **дефект на 390:** четвёртый отрезок фильтра «Все» не виден (обрезан краем экрана) | [1512](../screens/reference/platform/inbox-1512.png) · [1920](../screens/reference/platform/inbox-1920.png) · [390](../screens/reference/platform/inbox-390.png) |
| Сотрудники | `/admin/org?view=list` | должность обрезана на 1920, колонка «Доступ» пустая, «Столбцы» отдельной строкой | [1512](../screens/reference/platform/employees-1512.png) · [1920](../screens/reference/platform/employees-1920.png) · [390](../screens/reference/platform/employees-390.png) |
| Настройки «Продажи» | `/admin/sales` | ждёт перестановки по замечанию владельца: колонки разной высоты, форма уходит за экран | [1512](../screens/reference/platform/settings-sales-1512.png) · [1920](../screens/reference/platform/settings-sales-1920.png) · [390](../screens/reference/platform/settings-sales-390.png) |
| Настройки «Реквизиты и бланк» | `/admin/company` | шаги внутри карточки внутри колонки, сохранение средней колонки под сгибом | [1512](../screens/reference/platform/settings-company-1512.png) · [1920](../screens/reference/platform/settings-company-1920.png) · [390](../screens/reference/platform/settings-company-390.png) |
| Настройки «Уведомления» | `/admin/notifications` | у двух колонок заголовок над карточкой, у третьей — внутри; значение выбора обрезано | [1512](../screens/reference/platform/settings-notifications-1512.png) · [1920](../screens/reference/platform/settings-notifications-1920.png) · [390](../screens/reference/platform/settings-notifications-390.png) |
| Cabinet · предложение | `/quotes/301` | на 390 номер КП разорван по дефису («KP-» / «2026-0042») | [1512](../screens/reference/cabinet/quote-1512.png) · [1920](../screens/reference/cabinet/quote-1920.png) · [390](../screens/reference/cabinet/quote-390.png) |

## Образцы, для которых эталона пока нет

Переписка в карточке, карточка контрагента, карточка сделки (проект, КП, расчёт), реестр с колонкой человека
(кроме счетов и Cabinet). Четыре реестра Платформы (лиды, заявки, проекты, документы) держит одна причина — обрезанное имя
в колонке человека.

## Как переснять

```bash
make reference-screens                      # оба приложения
cd apps/platform/web && pnpm reference-screens   # только Платформа
cd apps/cabinet && npm run reference-screens     # только Cabinet
```

Списки экранов — в `apps/platform/web/e2e/reference-screens.spec.ts` и `apps/cabinet/e2e/reference-screens.spec.ts`
(Cabinet идёт в конфиге `playwright.layout.config.ts`). В обычном прогоне e2e и CI оба спека только проверяют геометрию
(у Cabinet — и axe): пиксели не сравниваются, файлы пишутся лишь при переснятии. Один экран — тот же запуск с
`-g "<имя> at"`. Изменил эталонный экран — пересними его и проверь глазами в том же PR. Повторное переснятие меняет
сглаживание в части файлов — в коммит бери только снимки изменённых экранов.
