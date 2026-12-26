import i18n from "i18next";
import { initReactI18next } from "react-i18next";

import { keepUnits } from "../lib/units";

import enArticles from "./en/articles.json";
import enLegal from "./en/legal.json";
import enAudit from "./en/audit.json";
import enCalc from "./en/calc.json";
import enBus from "./en/bus.json";
import enCatalog from "./en/catalog.json";
import enBot from "./en/bot.json";
import enCommon from "./en/common.json";
import enCompany from "./en/company.json";
import enDictionary from "./en/dictionary.json";
import enDocuments from "./en/documents.json";
import enHelp from "./en/help.json";
import enIntegrations from "./en/integrations.json";
import enKb from "./en/kb.json";
import enLetters from "./en/letters.json";
import enClients from "./en/clients.json";
import enLeads from "./en/leads.json";
import enMessages from "./en/messages.json";
import enRequest from "./en/request.json";
import enQuotes from "./en/quotes.json";
import enProjects from "./en/projects.json";
import enApprovals from "./en/approvals.json";
import enPayments from "./en/payments.json";
import enModules from "./en/modules.json";
import enProfile from "./en/profile.json";
import enShell from "./en/shell.json";
import enSigning from "./en/signing.json";
import enImports from "./en/imports.json";
import enZones from "./en/zones.json";
import enCapabilities from "./en/capabilities.json";
import enStock from "./en/stock.json";
import enUi from "./en/ui.json";
import ruArticles from "./ru/articles.json";
import ruLegal from "./ru/legal.json";
import ruAudit from "./ru/audit.json";
import ruCalc from "./ru/calc.json";
import ruBus from "./ru/bus.json";
import ruCatalog from "./ru/catalog.json";
import ruBot from "./ru/bot.json";
import ruCommon from "./ru/common.json";
import ruCompany from "./ru/company.json";
import ruDictionary from "./ru/dictionary.json";
import ruDocuments from "./ru/documents.json";
import ruHelp from "./ru/help.json";
import ruIntegrations from "./ru/integrations.json";
import ruKb from "./ru/kb.json";
import ruLetters from "./ru/letters.json";
import ruClients from "./ru/clients.json";
import ruLeads from "./ru/leads.json";
import ruMessages from "./ru/messages.json";
import ruRequest from "./ru/request.json";
import ruQuotes from "./ru/quotes.json";
import ruProjects from "./ru/projects.json";
import ruApprovals from "./ru/approvals.json";
import ruPayments from "./ru/payments.json";
import ruModules from "./ru/modules.json";
import ruProfile from "./ru/profile.json";
import ruShell from "./ru/shell.json";
import ruSigning from "./ru/signing.json";
import ruImports from "./ru/imports.json";
import ruZones from "./ru/zones.json";
import ruCapabilities from "./ru/capabilities.json";
import ruStock from "./ru/stock.json";
import ruUi from "./ru/ui.json";
import uzArticles from "./uz/articles.json";
import uzLegal from "./uz/legal.json";
import uzAudit from "./uz/audit.json";
import uzCalc from "./uz/calc.json";
import uzBus from "./uz/bus.json";
import uzCatalog from "./uz/catalog.json";
import uzBot from "./uz/bot.json";
import uzCommon from "./uz/common.json";
import uzCompany from "./uz/company.json";
import uzDictionary from "./uz/dictionary.json";
import uzDocuments from "./uz/documents.json";
import uzHelp from "./uz/help.json";
import uzIntegrations from "./uz/integrations.json";
import uzKb from "./uz/kb.json";
import uzLetters from "./uz/letters.json";
import uzClients from "./uz/clients.json";
import uzLeads from "./uz/leads.json";
import uzMessages from "./uz/messages.json";
import uzRequest from "./uz/request.json";
import uzQuotes from "./uz/quotes.json";
import uzProjects from "./uz/projects.json";
import uzApprovals from "./uz/approvals.json";
import uzPayments from "./uz/payments.json";
import uzModules from "./uz/modules.json";
import uzProfile from "./uz/profile.json";
import uzShell from "./uz/shell.json";
import uzSigning from "./uz/signing.json";
import uzImports from "./uz/imports.json";
import uzZones from "./uz/zones.json";
import uzCapabilities from "./uz/capabilities.json";
import uzStock from "./uz/stock.json";
import uzUi from "./uz/ui.json";

export const LANGUAGES = ["ru", "uz", "en"] as const;
export type Language = (typeof LANGUAGES)[number];

export const resources = {
  ru: {
    common: ruCommon,
    articles: ruArticles,
    legal: ruLegal,
    audit: ruAudit,
    calc: ruCalc,
    shell: ruShell,
    signing: ruSigning,
    imports: ruImports,
    zones: ruZones,
    capabilities: ruCapabilities,
    stock: ruStock,
    modules: ruModules,
    dictionary: ruDictionary,
    documents: ruDocuments,
    integrations: ruIntegrations,
    bus: ruBus,
    kb: ruKb,
    letters: ruLetters,
    messages: ruMessages,
    leads: ruLeads,
    clients: ruClients,
    request: ruRequest,
    profile: ruProfile,
    quotes: ruQuotes,
    projects: ruProjects,
    approvals: ruApprovals,
    payments: ruPayments,
    bot: ruBot,
    ui: ruUi,
    company: ruCompany,
    catalog: ruCatalog,
    help: ruHelp,
  },
  uz: {
    common: uzCommon,
    articles: uzArticles,
    legal: uzLegal,
    audit: uzAudit,
    calc: uzCalc,
    shell: uzShell,
    signing: uzSigning,
    imports: uzImports,
    zones: uzZones,
    capabilities: uzCapabilities,
    stock: uzStock,
    modules: uzModules,
    dictionary: uzDictionary,
    documents: uzDocuments,
    integrations: uzIntegrations,
    bus: uzBus,
    kb: uzKb,
    letters: uzLetters,
    messages: uzMessages,
    leads: uzLeads,
    clients: uzClients,
    request: uzRequest,
    profile: uzProfile,
    quotes: uzQuotes,
    projects: uzProjects,
    approvals: uzApprovals,
    payments: uzPayments,
    bot: uzBot,
    ui: uzUi,
    company: uzCompany,
    catalog: uzCatalog,
    help: uzHelp,
  },
  en: {
    common: enCommon,
    articles: enArticles,
    legal: enLegal,
    audit: enAudit,
    calc: enCalc,
    shell: enShell,
    signing: enSigning,
    imports: enImports,
    zones: enZones,
    capabilities: enCapabilities,
    stock: enStock,
    modules: enModules,
    dictionary: enDictionary,
    documents: enDocuments,
    integrations: enIntegrations,
    bus: enBus,
    kb: enKb,
    letters: enLetters,
    messages: enMessages,
    leads: enLeads,
    clients: enClients,
    request: enRequest,
    profile: enProfile,
    quotes: enQuotes,
    projects: enProjects,
    approvals: enApprovals,
    payments: enPayments,
    bot: enBot,
    ui: enUi,
    company: enCompany,
    catalog: enCatalog,
    help: enHelp,
  },
} as const;

export const LANGUAGE_STORAGE_KEY = "rt-pf-lang";

function storedLanguage(): Language {
  try {
    const value = window.localStorage.getItem(LANGUAGE_STORAGE_KEY);
    if (value && (LANGUAGES as readonly string[]).includes(value)) return value as Language;
  } catch {
    // Хранилище недоступно — берём язык по умолчанию.
  }
  return "ru";
}

/** Запоминает язык для экрана входа (до того, как профиль сотрудника известен); язык профиля приходит из `Me.language`. */
export function rememberLanguage(language: Language): void {
  try {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  } catch {
    // Не критично: без хранилища экран входа откроется на русском.
  }
}

/** ru — язык по умолчанию (SPEC-v3 §8); uz — латиница. Пространства имён: common, shell (каркас и вход), modules (меню и пустые состояния), dictionary (словарь SPEC-v3 §2: стадии и статусы), ui (тексты общих компонентов), integrations (Admin · Внешние интеграции), company (Admin · Компания), kb (CRM · База знаний), bot (Admin · Настройки бота), bus (Admin · Журнал интеграций), documents (EDS · Создать документ и «Мои документы»), letters (EDS · Входящие письма и резолюция), messages (Клиенты · Ждут ответа, D1-1), leads, clients и request (Клиенты · Лиды, Клиенты и «Создать заявку», D1-2b), calc (Расчёт по заявке, D2-1), catalog (Расчёт · Номенклатура и поставщики, Техдокументация, D2-3), profile (страница /me, «Забыли пароль?»), quotes (EDS · КП на одобрение), projects (EDS · Проекты: договор, акт, сканы, D2-5), approvals (EDS · На согласовании), payments (EDS · Счета и оплаты бухгалтера, D2-4), help (помощь, первый вход и обращения к администратору, W15-H7), articles (Admin · Статьи компании и раздел «Как у нас принято» в Помощи, W18A-P5), signing (Admin · Права подписи, SIGN-2), imports (EDS · Импорт документов: окно и архив, ИМП-1г), zones (Admin · Зоны ответственности, ЕВ-З), capabilities (Admin · «Кто что может», карточка возможностей, «Мои возможности», ДОСТ-1). */
const UNITS_PROCESSOR = {
  type: "postProcessor" as const,
  name: "units",
  process: (value: string) => (typeof value === "string" ? keepUnits(value) : value),
};

void i18n
  .use(initReactI18next)
  .use(UNITS_PROCESSOR)
  .init({
    postProcess: ["units"],
    resources,
    lng: storedLanguage(),
    fallbackLng: "ru",
    defaultNS: "common",
    ns: [
      "common",
      "shell",
      "modules",
      "dictionary",
      "documents",
      "ui",
      "integrations",
      "company",
      "bus",
      "kb",
      "bot",
      "letters",
      "messages",
      "leads",
      "clients",
      "request",
      "calc",
      "profile",
      "quotes",
      "projects",
      "approvals",
      "catalog",
      "payments",
      "help",
      "articles",
      "legal",
      "signing",
      "zones",
      "capabilities",
    ],
    interpolation: { escapeValue: false },
  });

i18n.on("languageChanged", (lng) => {
  document.documentElement.lang = lng;
});

export default i18n;
