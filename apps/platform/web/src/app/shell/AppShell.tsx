import { Button, Drawer, Layout } from "antd";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";
import { Link, Outlet, useLocation } from "react-router";

import { MODULES, matchSection } from "../../modules/registry";
import { recordRouteKey } from "../../modules/recordRouteKey";
import { findNavItem, visibleItems, type NavItem } from "../../modules/navigation";
import { MODULE_SETTINGS } from "../../modules/admin/moduleSettings";
import { SETTINGS_HOME } from "../../modules/admin/module";
import { SETTINGS, entryAt, settingsInMenuOrder } from "../../modules/admin/settingsRegistry";
import type { SectionConfig } from "../../modules/types";
import { useImportCounter } from "../../modules/eds/imports/useImportCounter";
import { SetupBanner } from "../../features/first-run/SetupBanner";
import { MaintenanceBanner } from "../../features/maintenance/MaintenanceBanner";
import { ThrottleNotice } from "../../features/maintenance/ThrottleNotice";
import { WIZARD_PATH } from "../../entities/setup/steps";
import { useSetupBanner } from "../../features/first-run/useSetupBanner";
import { NoticeReportContext, NoticeSlotContext, useNoticeGate } from "./noticeSlot";
import { useHeldBack } from "../../shared/lib/useLateArrival";
import { GlobalSearch } from "../../features/global-search/GlobalSearch";
import { HelpDrawer } from "../../features/help/HelpDrawer";
import { WhatsNewNotice } from "../../features/help/WhatsNewNotice";
import { useWhatsNew } from "../../features/help/whatsNew";
import { Onboarding } from "../../features/onboarding/Onboarding";
import { NotificationArrivals } from "../../features/notifications/NotificationArrivals";
import { NotificationCenter } from "../../features/notifications/NotificationCenter";
import {
  useNotifications,
  useReadNotifications,
} from "../../features/notifications/useNotifications";
import { useGetMenuCounters } from "../../shared/api/generated/platform-bff";
import { usePollQuery } from "../../shared/api/polling";
import { useEventStream } from "../../shared/api/useEventStream";
import {
  ContextPanel,
  ContextPanelDrawer,
  ContextPanelSheet,
  PANEL_DEFAULT,
  PANEL_WIDE,
} from "../../shared/ui/ContextPanel";
import { PageTabsSlotContext } from "../../shared/ui/pageTabsSlot";
import { ModuleMenu, ModuleMenuContent, type MenuItem } from "../../shared/ui/ModuleMenu";
import { useTaskCountTitle } from "../../shared/lib/useTaskCountTitle";
import { ModuleRail, type RailModule } from "../../shared/ui/ModuleRail";
import { useCrumbTitleValue } from "../../shared/lib/crumbTitle";
import { TopBar, type Crumb } from "../../shared/ui/TopBar";
import { useKeyboardInset } from "../../shared/ui/useKeyboardInset";
import "../../shared/ui/shell.css";
import { canList, canSee, moduleEntryPath, railModulesOf } from "../access";
import { useAuth } from "../auth/useAuth";
import { AvatarMenu } from "./AvatarMenu";
import { CreateMenu } from "./CreateMenu";
import { PanelContent } from "./PanelContent";
import {
  FORM_TAB,
  effectivePanelTab,
  mobilePanelShown,
  panelAvailable,
  panelHasContent,
  hasBuiltInTab,
  usePanelClaims,
  useOwnSheets,
  usePanelForced,
  usePanelSlotHost,
  visiblePanelTabs,
} from "./panelSlotContext";
import { usePanels } from "./usePanels";
import { useDockFits, useViewport } from "./useViewport";
import { HELD_ATTRIBUTE, isPhone } from "../../shared/notify/phoneToasts";
import { useOperatorLogo, useProductName } from "../../shared/lib/useProductName";

const PANEL_ID = "pf-context-panel";

/**
 * Место под всплывающие уведомления (`styles/toast.css`): отступ справа — ширина открытой правой панели; снизу — место, которое окна занимают
 * (`--pf-toast-reserve`): каркас сжимается на него, поэтому окно никогда не лежит на кнопках строк, а не только пропускает нажатия.
 * На телефоне каркас не сжимается — место добавляется в конце прокрутки (`--pf-toast-scroll`, shared/notify/phoneToasts).
 */
function ToastInset({ px }: { px: number }) {
  useEffect(() => {
    document.documentElement.style.setProperty("--pf-toast-inset", `${String(px)}px`);
    return () => {
      document.documentElement.style.removeProperty("--pf-toast-inset");
    };
  }, [px]);
  useEffect(() => {
    const root = document.documentElement;
    // контейнер окон нулевого размера (окна внутри него вынесены), поэтому меряем сами окна
    const measure = () => {
      let top = window.innerHeight;
      for (const el of document.querySelectorAll(
        ".ant-notification-bottomRight .ant-notification-notice",
      )) {
        const rect = el.getBoundingClientRect();
        if (rect.height > 0) top = Math.min(top, rect.top);
      }
      const reserve = window.innerHeight - top;
      const phone = isPhone();
      // A phone keeps its working area: the list only gets room at the end of its scroll to lift the last row above the toast
      const room = phone && !root.hasAttribute(HELD_ATTRIBUTE) ? reserve - MOBILE_BAR_HEIGHT : 0;
      if (!phone && reserve > 0)
        root.style.setProperty("--pf-toast-reserve", `${String(Math.round(reserve + 8))}px`);
      else root.style.removeProperty("--pf-toast-reserve");
      if (room > 0)
        root.style.setProperty("--pf-toast-scroll", `${String(Math.round(room + 8))}px`);
      else root.style.removeProperty("--pf-toast-scroll");
    };
    const mutations = new MutationObserver(measure);
    mutations.observe(document.body, { childList: true, subtree: true });
    mutations.observe(root, { attributes: true, attributeFilter: [HELD_ATTRIBUTE] });
    window.addEventListener("resize", measure);
    // положение окна устанавливается по окончании появления и исчезновения
    document.addEventListener("animationend", measure, true);
    document.addEventListener("transitionend", measure, true);
    measure();
    return () => {
      mutations.disconnect();
      window.removeEventListener("resize", measure);
      document.removeEventListener("animationend", measure, true);
      document.removeEventListener("transitionend", measure, true);
      root.style.removeProperty("--pf-toast-reserve");
      root.style.removeProperty("--pf-toast-scroll");
    };
  }, []);
  return null;
}
/** Module code of Настройки: not in the phone bottom bar */
const SETTINGS_MODULE = "admin";
const MOBILE_BAR_HEIGHT = 60;
const HEADER_HEIGHT = 56;
// Insets of a notched phone (viewport-fit=cover): the top bar and the bottom bar grow by them, the content keeps clear.
const SAFE_TOP = "env(safe-area-inset-top, 0px)";
const SAFE_BOTTOM = "env(safe-area-inset-bottom, 0px)";

function isMac(): boolean {
  return typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.userAgent);
}

/**
 * Каркас Платформы (docs/architecture/platform-frontend.md §4): рейл 56 · подменю 208 · шапка 56 · основное окно · боковое окно 480/640 (Slide-over).
 * Модули и разделы — из `Me.modules` и `Me.resources`; подменю, режим и ширина окна запоминаются по пользователю, вкладка — по разделу.
 * < 1440 px подменю свёрнуто, пока пользователь его не откроет (хоткей ⌘\); < 768 px рейл — нижняя панель, подменю — Drawer; раздел с `sheetOnMobile` на телефоне
 * показывает боковое окно листом на весь экран (B-020).
 */
export function AppShell() {
  const { me } = useAuth();
  const { t } = useTranslation(["shell", "modules"]);
  const product = useProductName();
  const operatorLogo = useOperatorLogo();
  const location = useLocation();
  const viewport = useViewport();
  useKeyboardInset();
  const [menuDrawer, setMenuDrawer] = useState(false);
  const [bellOpen, setBellOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  // Вкладки раздела — под заголовком страницы (`PageHeader` объявляет место), без заголовка — над страницей
  const [tabsSlot, setTabsSlot] = useState<HTMLElement | null>(null);
  const tabsSlotValue = useMemo(() => ({ target: tabsSlot, register: setTabsSlot }), [tabsSlot]);
  const { fresh: helpFresh } = useWhatsNew();
  const searchRef = useRef<HTMLInputElement>(null);

  const match = matchSection(location.pathname, location.search);
  // В списках и таблицах боковое окно закрыто по умолчанию (открывается по ?panel=open);
  // на карточке конкретного объекта (:id) открыто на широком экране, если не закрыто явно.
  const crumbTitle = useCrumbTitleValue();
  // Лид в адресе (`/crm/leads?lead=…`, ЛИД-3) — карточка объекта: окно справа открыто само, как на карточке `:id`.
  const query = new URLSearchParams(location.search);
  const dialogOpen =
    match?.module.code === "crm" && match.section.key === "leads" && query.get("lead") !== null;
  const ownPanels = usePanels(
    me.id,
    match?.section,
    Boolean(match?.objectId) || dialogOpen,
    dialogOpen,
  );
  // Форма в окне (`FormSheet`) открывает его сама и на «Карточке», не меняя адрес и выбор пользователя.
  const panelForced = usePanelForced();
  const ownSheets = useOwnSheets();
  const forcedPanels = panelForced ? { ...ownPanels, panelOpen: true, tab: FORM_TAB } : ownPanels;
  // ЕД-7: вкладки, которые никто не наполняет, не показываются; пропавшая вкладка уступает место первой видимой.
  const claimedTabs = usePanelClaims();
  const builtIn = (tab: string) => hasBuiltInTab(match?.module.code, match?.section.key, tab);
  const visibleTabs = visiblePanelTabs(forcedPanels.tabs, claimedTabs, builtIn, panelForced);
  // Окно само (по умолчанию на карточке) не открывается, пока экран ничего в него не положил (форма создания, загрузка, ошибка):
  // пустое окно с заглушкой нарушило бы ЕД-7. Явное открытие (`?panel=open`, кнопка) остаётся за пользователем.
  const explicitOpen = new URLSearchParams(location.search).get("panel") === "open";
  const hasContent = panelHasContent(forcedPanels.tabs, claimedTabs, builtIn);
  const autoOpenBlocked = !panelForced && !explicitOpen && forcedPanels.panelOpen && !hasContent;
  const panelOpen = forcedPanels.panelOpen && !autoOpenBlocked;
  const panels = {
    ...forcedPanels,
    panelOpen,
    togglePanel: () => {
      forcedPanels.setPanelOpen(!panelOpen);
    },
    tabs: visibleTabs,
    tab: effectivePanelTab(forcedPanels.tab, visibleTabs),
  };
  const setupBanner = useSetupBanner();
  const setupKnown = setupBanner.known;
  const setupBannerHeld = useHeldBack(setupKnown, setupBanner.view === null);
  // На мастере и на индексе Настроек (там свой чек-лист «Первый запуск», SET-IA) баннер не нужен.
  const setupView =
    setupBannerHeld ||
    setupBanner.hidden ||
    [WIZARD_PATH, SETTINGS_HOME].includes(location.pathname)
      ? null
      : setupBanner.view;
  const [noticeSlot, setNoticeSlot] = useState<HTMLElement | null>(null);
  const { attach: attachPanelSlot, claimed: panelClaimed } = usePanelSlotHost(panels.tab);
  const panelWidthPx = panels.panelWidth === "wide" ? PANEL_WIDE : PANEL_DEFAULT;
  const dockFits = useDockFits(!viewport.mobile && panels.menuOpen, panelWidthPx);

  const sectionAllowed = (s: SectionConfig) => canList(me, s);
  const railModules = useMemo(() => railModulesOf(me), [me]);
  const itemsOf = (code: (typeof MODULES)[number]["code"]) => visibleItems(code, sectionAllowed);
  const nav = match ? findNavItem(match, location.pathname, location.search) : undefined;
  // Подменю — активного модуля; если адрес ведёт в модуль вне роли (403), показываем первый доступный, а не чужой.
  const matchedVisible = match && railModules.some((m) => m.code === match.module.code);
  const activeModule =
    railModules.find((m) => m.code === nav?.module) ??
    (matchedVisible ? match.module : undefined) ??
    railModules[0] ??
    MODULES[0];

  // Счётчики меню и уведомления открыты разделом «Моя очередь» (как в BFF): без него запросов нет.
  const hasQueue = canSee(me, { resource: "dashboard.queue" });
  const notices = useNoticeGate(hasQueue);
  const poll = usePollQuery();
  const counters = useGetMenuCounters({ query: { ...poll, enabled: hasQueue } });
  // Поток подсказок BFF (SSE): события шины обновляют колокольчик, бейджи и очередь без ожидания опроса.
  useEventStream(hasQueue);
  // «Ждут проверки» в пункте «Импорт» (ИМП-1г): отдельный счётчик EDS, в списке счётчиков меню он стоит рядом с остальными.
  const importCounter = useImportCounter();
  const counterItems = useMemo(
    () => [...(counters.data?.items ?? []), ...importCounter],
    [counters.data, importCounter],
  );
  const unread = useNotifications().query;
  const readNotes = useReadNotifications();

  const unreadCount = unread.data?.unread_count ?? 0;
  // «Задачи» из тех же счётчиков меню: число на значке «Главной» и в заголовке вкладки (ГЛ-2); 0 — без значка.
  const taskCount =
    counterItems.find((c) => c.module === "dashboard" && c.section === "queue")?.count ?? 0;
  useTaskCountTitle(taskCount);

  // ⌘K / Ctrl+K фокусирует поиск, но не перехватывает ввод в других полях (работает и в раскладке RU).
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (
        !(event.metaKey || event.ctrlKey) ||
        (event.key.toLowerCase() !== "k" && event.code !== "KeyK")
      ) {
        return;
      }
      const target = event.target;
      if (
        target instanceof HTMLElement &&
        target !== searchRef.current &&
        (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))
      ) {
        return;
      }
      event.preventDefault();
      searchRef.current?.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, []);

  // «?» открывает окно помощи, но не перехватывает ввод в полях (как ⌘K).
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "?" || event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target;
      if (
        target instanceof HTMLElement &&
        (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))
      ) {
        return;
      }
      event.preventDefault();
      setHelpOpen(true);
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, []);

  // ⌘\ / Ctrl+\ переключает подменю, не перехватывая ввод в полях (работает и в раскладке RU). `toggleMenu`
  // стабилен (useCallback): слушатель пересоздаётся только при смене раздела или состояния подменю.
  const { toggleMenu } = panels;
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!(event.metaKey || event.ctrlKey) || (event.key !== "\\" && event.code !== "Backslash")) {
        return;
      }
      const target = event.target;
      if (
        target instanceof HTMLElement &&
        (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))
      ) {
        return;
      }
      event.preventDefault();
      toggleMenu();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [toggleMenu]);

  if (!activeModule) return null;

  // Число пункта меню — строки вида, который пункт открывает (OWN-COUNTERS-1): один счётчик — первый из пункта, у которого
  // есть что показать, а не сумма; счётчик без вида (`view`) числом в меню не становится.
  const badgeOfItem = (refs: readonly string[]) => {
    for (const ref of refs) {
      const [module = "", key = ""] = ref.split(".");
      const counter = counterItems.find((c) => c.module === module && c.section === key);
      if (counter?.view && counter.count > 0) {
        return { count: counter.count, attention: counter.attention, view: counter.view };
      }
    }
    return undefined;
  };
  /** Пункт с числом ведёт в вид этого числа, без числа — по своему адресу. */
  const linkOf = (item: NavItem, to: string) => {
    const badge = badgeOfItem([...new Set(refsOf(item))]);
    if (!badge) return { to, badge: undefined };
    const { view, ...shown } = badge;
    return { to: view, badge: shown };
  };
  const refsOf = (item: NavItem) => [
    ...item.targets.map((x) => x.section),
    ...(item.also ?? []),
    ...(item.counters ?? []),
  ];
  const itemLabel = (code: string, item: NavItem) => t(`modules:${code}.nav.${item.key}`);
  const isActiveItem = (code: string, item: NavItem) =>
    nav?.module === code && nav.item.key === item.key;

  // Настройки (НАСТ-1, макет 54): одно меню — «Состояние», затем все страницы по группам, всегда раскрытые; открытая подсвечена,
  // по нажатию состав, порядок и ширина не меняются. Те же пункты — во всплывающем меню значка в рейке (на 768–1439 px).
  const settingsCurrent = entryAt(location.pathname);
  const stateItem = itemsOf(SETTINGS_MODULE).find(({ item }) => item.key === "state");
  const settingsLinks: MenuItem[] = [
    ...(stateItem
      ? [
          {
            key: `${SETTINGS_MODULE}.state`,
            ...linkOf(stateItem.item, stateItem.to),
            label: itemLabel(SETTINGS_MODULE, stateItem.item),
            active: isActiveItem(SETTINGS_MODULE, stateItem.item),
          },
        ]
      : []),
    ...settingsInMenuOrder(SETTINGS.filter((entry) => canList(me, entry))).map((entry) => ({
      key: `${SETTINGS_MODULE}.${entry.key}`,
      to: entry.path,
      label: t(`modules:admin.sections.${entry.key}`),
      active: settingsCurrent?.key === entry.key,
      group: t(`modules:admin.groups.${entry.group}`),
    })),
  ];

  // Одно правило для всех модулей (УВЕД-1): число на значке — сумма чисел «требует действия» тех же пунктов подменю;
  // нет таких — значка нет.
  const needsBadge = (code: (typeof MODULES)[number]["code"]) => {
    let count = 0;
    for (const { item } of itemsOf(code)) {
      const badge = badgeOfItem([...new Set(refsOf(item))]);
      if (badge?.attention) count += badge.count;
    }
    if (count <= 0) return {};
    return {
      badge: {
        count,
        label: t("rail.needs", { name: t(`modules:${code}.name`), count }),
      },
    };
  };

  const railItems: RailModule[] = railModules.map((module) => {
    const sections =
      module.code === SETTINGS_MODULE
        ? settingsLinks.map(({ key, to, label, active, badge, group }) => ({
            key,
            path: to,
            label,
            active,
            badge,
            group,
          }))
        : itemsOf(module.code).map(({ item, to }) => {
            const link = linkOf(item, to);
            return {
              key: `${module.code}.${item.key}`,
              path: link.to,
              label: itemLabel(module.code, item),
              active: isActiveItem(module.code, item),
              badge: link.badge,
            };
          });
    return {
      code: module.code,
      name: t(`modules:${module.code}.name`),
      title: t(`modules:${module.code}.title`),
      to: moduleEntryPath(me, module.code) ?? sections[0]?.path ?? `/${module.code}`,
      active: (nav !== undefined || matchedVisible === true) && module.code === activeModule.code,
      sections,
      ...needsBadge(module.code),
    };
  });

  const activeItems = itemsOf(activeModule.code);
  const moduleItems: MenuItem[] = activeItems.map(({ item, to }) => ({
    key: `${activeModule.code}.${item.key}`,
    ...linkOf(item, to),
    label: itemLabel(activeModule.code, item),
    active: isActiveItem(activeModule.code, item),
  }));
  const menuItems: MenuItem[] = activeModule.code === SETTINGS_MODULE ? settingsLinks : moduleItems;
  const activeResolved = nav
    ? activeItems.find(({ item }) => item.key === nav.item.key)
    : undefined;
  const shellTabs = activeResolved?.tabs ?? [];
  const activeItemLabel = nav ? itemLabel(nav.module, nav.item) : "";
  const sectionTabs =
    shellTabs.length > 1 ? (
      <nav className="pf-shell-tabs" aria-label={activeItemLabel}>
        {shellTabs.map((tab) => (
          <Link
            key={tab.key}
            to={tab.to}
            className="pf-shell-tab pf-focusable"
            aria-current={nav?.tab?.key === tab.key ? "page" : undefined}
          >
            {t(tab.label ?? `modules:${activeModule.code}.nav.${tab.key}`)}
          </Link>
        ))}
      </nav>
    ) : null;

  const action = viewport.mobile ? <CreateMenu block /> : undefined;

  // ⚙ в заголовке подменю модуля — его группа Настроек (SET-IA, HubSpot): только тем, кому Настройки видны.
  const settingsGroup = MODULE_SETTINGS[activeModule.code];
  // и только если в группе есть страница, открытая этому сотруднику (директор не видит «Каналы и подключения»)
  const settingsLink =
    settingsGroup &&
    canSee(me, { resource: "admin" }) &&
    SETTINGS.some((entry) => entry.group === settingsGroup && canList(me, entry))
      ? {
          to: `${SETTINGS_HOME}?group=${settingsGroup}`,
          label: t("menu.settings", { group: t(`modules:admin.groups.${settingsGroup}`) }),
        }
      : undefined;

  const menuProps = {
    // Полное имя модуля без номера (UX-оценка 2026-10-27 §6.1): «Клиенты и лиды», а не «2. CRM».
    title: t(`modules:${activeModule.code}.title`),
    ...(settingsLink ? { settings: settingsLink } : {}),
    items: menuItems,
    labels: {
      nav: t("menu.nav"),
      collapse: t("menu.collapse"),
      needsAction: t("menu.needsAction"),
    },
    action,
  };

  const crumbs: Crumb[] = [];
  if (match) {
    const code = nav?.module ?? match.module.code;
    crumbs.push({ label: t(`modules:${code}.name`), to: itemsOf(code)[0]?.to });
    const sectionLabel = t(`modules:${match.module.code}.sections.${match.section.key}`);
    if (nav) {
      const leaf = nav.tab
        ? t(nav.tab.label ?? `modules:${code}.nav.${nav.tab.key}`)
        : sectionLabel;
      const label = itemLabel(code, nav.item);
      const deeper = leaf !== label || match.objectId !== undefined;
      crumbs.push({ label, to: deeper ? activeResolved?.to : undefined });
      if (leaf !== label) {
        crumbs.push({ label: leaf, to: match.objectId ? match.section.path : undefined });
      }
    } else {
      crumbs.push({ label: sectionLabel, to: match.objectId ? match.section.path : undefined });
    }
    // «new» в адресе — не название: экран создания пишет своё, иначе общее слово
    if (match.objectId)
      crumbs.push({
        label: crumbTitle ?? (match.objectId === "new" ? t("topbar.newObject") : match.objectId),
      });
  }

  // Профиль — не раздел модуля, но путь показываем так же: одна крошка с названием страницы
  if (!match && location.pathname.startsWith("/me")) crumbs.push({ label: t("avatar.profile") });

  const openHelp = () => {
    setHelpOpen(true);
  };
  // On a phone Настройки leave the bottom bar (5 modules at most) and live in the profile menu (NAVIGATION.md, map of 2026-11-10).
  // Same condition as the module in the rail: any visible Настройки section (not only `admin`) keeps the entry
  const onProfile = !match && location.pathname.startsWith("/me");
  const settingsRail = railItems.find((m) => m.code === SETTINGS_MODULE);
  const profile = (
    <AvatarMenu
      me={me}
      placement={viewport.mobile ? "topRight" : "topLeft"}
      onHelp={openHelp}
      active={onProfile}
      settings={
        settingsRail && viewport.mobile
          ? { to: settingsRail.to, label: settingsRail.name }
          : undefined
      }
    />
  );
  // Ключ раздела для статьи «К этому разделу»: `crm.leads`; профиль — `me`; сам раздел помощи — `help`.
  const helpSection = match
    ? `${match.module.code}.${match.section.key}`
    : location.pathname.startsWith("/me")
      ? "me"
      : location.pathname.startsWith("/help")
        ? "help"
        : undefined;
  const tabItems = panels.tabs.map((key) => ({ key, label: t(`modules:tabs.${key}`) }));
  const panelProps = {
    id: PANEL_ID,
    label: t("panel.label"),
    tabs: tabItems,
    activeTab: panels.tab,
    onTabChange: panels.setTab,
    hideLabel: t("panel.hide"),
    onHide: () => {
      panels.setPanelOpen(false);
    },
    panelMode: panels.panelMode,
    onModeChange: panels.setPanelMode,
    panelWidth: panels.panelWidth,
    onWidthChange: panels.setPanelWidth,
    canDock: viewport.canDock,
    controlLabels: {
      wide: t("panel.wide"),
      narrow: t("panel.narrow"),
      dock: t("panel.dock"),
      undock: t("panel.undock"),
    },
    children: (
      <>
        <div ref={attachPanelSlot} />
        {panelClaimed ? null : (
          <PanelContent module={match?.module.code} section={match?.section.key} tab={panels.tab} />
        )}
      </>
    ),
  };

  // Кнопки и окна нет там, где экран ничего в окно не кладёт и у раздела нет карточек объектов (форма «Новое письмо»,
  // «Люди», списки настроек): строка таблицы окно не наполняет, пока экран сам не занял вкладку (`PanelPortal`).
  const hasPanel =
    match !== undefined &&
    sectionAllowed(match.section) &&
    panelAvailable(panelForced, hasContent, match.section.detail !== undefined);
  const mobileSheet = mobilePanelShown(viewport.mobile, hasPanel, ownSheets);
  const menuHidden = viewport.mobile ? true : !panels.menuOpen;
  // Рядом — только булавкой и если помещается (≥ 1280 px и рабочей области ≥ 736 px); иначе поверх, выбор помнится.
  const panelDocked = panels.panelMode === "docked" && viewport.canDock && dockFits;
  // Окно поверх закрывает правый край основного окна: страницы, которым нужен этот край (поле ответа в переписке),
  // берут отступ из `--pf-overlay-inset`. Ширина самого основного окна не меняется.
  const overlayInset =
    !viewport.mobile && hasPanel && panels.panelOpen && !panelDocked ? panelWidthPx : 0;

  // Всплывающие уведомления о событиях встают левее открытой правой панели (TOAST-CALM), а не поверх её кнопок.
  const toastInset = !viewport.mobile && hasPanel && panels.panelOpen ? panelWidthPx : 0;
  return (
    <Layout
      style={{
        height: "100dvh",
        overflow: "hidden",
        boxSizing: "border-box",
        paddingBottom: "var(--pf-toast-reserve, 0px)",
      }}
      hasSider
    >
      {hasQueue ? (
        <NotificationArrivals
          personId={me.id}
          centerOpen={bellOpen}
          onOpenCenter={() => {
            setBellOpen(true);
          }}
        />
      ) : null}
      <a href="#main-content" className="pf-skip-link">
        {t("skip")}
      </a>
      {viewport.mobile ? null : (
        <>
          <ModuleRail
            modules={railItems}
            label={t("rail.label")}
            logoLabel={t("rail.logo", { name: product.name, initials: product.initials })}
            logoText={product.initials}
            logoSrc={operatorLogo}
            logoTo="/"
            create={<CreateMenu />}
            profile={profile}
            menuOpen={panels.menuOpen}
          />
          <ModuleMenu open={panels.menuOpen} onCollapse={panels.toggleMenu} {...menuProps} />
        </>
      )}
      <Layout style={{ minWidth: 0 }}>
        <MaintenanceBanner />
        <ThrottleNotice />
        <TopBar
          crumbs={crumbs}
          labels={{
            crumbs: t("topbar.crumbs"),
            menu: t("menu.show"),
            bell:
              unreadCount > 0 ? t("topbar.bellUnread", { count: unreadCount }) : t("topbar.bell"),
            hidePanel: t("topbar.hidePanel"),
            showPanel: t("topbar.showPanel"),
          }}
          onShowMenu={
            menuHidden
              ? viewport.mobile
                ? () => {
                    setMenuDrawer(true);
                  }
                : panels.toggleMenu
              : undefined
          }
          search={
            <GlobalSearch
              inputRef={searchRef}
              shortcut={isMac() ? "⌘K" : "Ctrl K"}
              mobile={viewport.mobile}
            />
          }
          unread={unreadCount}
          bellTitle={t("notifications.title")}
          bellOpen={bellOpen}
          onBellOpenChange={setBellOpen}
          help={{
            label: helpFresh ? t("help:whatsNew.helpFresh") : t("topbar.help"),
            open: helpOpen,
            onClick: openHelp,
            fresh: helpFresh,
          }}
          bellExtra={
            <Button
              type="link"
              size="small"
              disabled={unreadCount === 0 || readNotes.markAllPending}
              onClick={() => {
                readNotes.markAll();
              }}
              style={{ padding: 0 }}
            >
              {t("notifications.markAll")}
            </Button>
          }
          bellContent={
            <NotificationCenter
              variant="drawer"
              onClose={() => {
                setBellOpen(false);
              }}
            />
          }
          hasPanel={hasPanel && !(viewport.mobile && ownSheets > 0)}
          panelOpen={panels.panelOpen}
          onTogglePanel={panels.togglePanel}
          panelId={PANEL_ID}
          mobile={viewport.mobile}
        />
        <Layout hasSider style={{ flex: 1, minHeight: 0 }}>
          <Layout.Content
            id="main-content"
            tabIndex={-1}
            className="pf-main"
            aria-busy={setupKnown ? undefined : true}
            style={{
              // Баннер настройки не вставляется над готовым экраном: пока о нём ничего не известно, область скрыта
              // и держит место, экран под ней уже грузится (UX-1c, S10; `useSetupBanner`).
              visibility: setupKnown ? undefined : "hidden",
              overflow: "auto",
              // Полоса прокрутки не съедает ширину при появлении (Windows, 15 px; аудит 2026-10-30, S15). На телефоне
              // полосы поверх контента, а 15 px резерва в узком окне браузера сжимали шапки карточек до нуля.
              scrollbarGutter: viewport.mobile ? undefined : "stable",
              display: "flex",
              flexDirection: "column",
              gap: 16,
              padding: viewport.mobile ? 16 : 24,
              paddingBottom: viewport.mobile
                ? `calc(${String(MOBILE_BAR_HEIGHT + 16)}px + ${SAFE_BOTTOM} + var(--pf-toast-scroll, 0px))`
                : 24,
              outline: "none",
              ["--pf-overlay-inset" as string]: `${String(overlayInset)}px`,
              // Бар несохранённого прилипает выше нижней панели модулей (< 768) или с отступом 16 px (UX-1b, S6)
              ["--pf-save-bar-offset" as string]: viewport.mobile
                ? `calc(${String(MOBILE_BAR_HEIGHT + 8)}px + ${SAFE_BOTTOM})`
                : "16px",
            }}
          >
            {/* Сообщения экрана — над баннером настройки (`ShellNotice`); пустое место не занимает высоты */}
            <div ref={setNoticeSlot} className="pf-shell-notices" />
            {setupView ? <SetupBanner view={setupView} held={notices.pending} /> : null}
            {sectionTabs && tabsSlot ? createPortal(sectionTabs, tabsSlot) : sectionTabs}
            <NoticeReportContext.Provider value={notices.report}>
              <NoticeSlotContext.Provider value={noticeSlot}>
                <PageTabsSlotContext.Provider value={tabsSlotValue}>
                  {/* другая запись по адресу — новый экран (`recordRouteKey`) */}
                  <Fragment key={recordRouteKey(location.pathname, location.search)}>
                    <Outlet />
                  </Fragment>
                </PageTabsSlotContext.Provider>
              </NoticeSlotContext.Provider>
            </NoticeReportContext.Provider>
          </Layout.Content>
          {!viewport.mobile && hasPanel ? (
            <ContextPanel open={panels.panelOpen} docked={panelDocked} {...panelProps} />
          ) : null}
        </Layout>
      </Layout>
      {mobileSheet && match?.section.sheetOnMobile ? (
        <ContextPanelSheet
          open={panels.panelOpen}
          onClose={() => {
            panels.setPanelOpen(false);
          }}
          title={t(`modules:tabs.${panels.tab}`)}
          closeLabel={t("panel.close")}
          {...panelProps}
        />
      ) : mobileSheet ? (
        <ContextPanelDrawer
          open={panels.panelOpen}
          onClose={() => {
            panels.setPanelOpen(false);
          }}
          offsetTop={`calc(${String(HEADER_HEIGHT)}px + ${SAFE_TOP})`}
          offsetBottom={`calc(${String(MOBILE_BAR_HEIGHT)}px + ${SAFE_BOTTOM})`}
          {...panelProps}
        />
      ) : null}
      {viewport.mobile ? (
        <>
          <ModuleRail
            variant="bottom"
            modules={railItems.filter((m) => m.code !== SETTINGS_MODULE)}
            label={t("rail.label")}
            logoLabel={t("rail.logo", { name: product.name, initials: product.initials })}
            logoText={product.initials}
            logoSrc={operatorLogo}
            logoTo="/"
            profile={profile}
          />
          <Drawer
            open={menuDrawer}
            placement="left"
            width={280}
            closable={false}
            onClose={() => {
              setMenuDrawer(false);
            }}
            styles={{ body: { padding: 0 } }}
            aria-label={t("menu.nav")}
          >
            <ModuleMenuContent
              {...menuProps}
              onCollapse={() => {
                setMenuDrawer(false);
              }}
              onNavigate={() => {
                setMenuDrawer(false);
              }}
            />
          </Drawer>
        </>
      ) : null}
      <HelpDrawer
        open={helpOpen}
        onClose={() => {
          setHelpOpen(false);
        }}
        {...(helpSection ? { sectionKey: helpSection } : {})}
      />
      <Onboarding />
      <ToastInset px={toastInset} />
      <WhatsNewNotice
        panelInset={!viewport.mobile && hasPanel && panels.panelOpen ? panelWidthPx : 0}
      />
    </Layout>
  );
}
