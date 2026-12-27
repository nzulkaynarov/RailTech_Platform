import { keepPreviousData, useMutation, useQuery, useQueryClient, type QueryKey } from '@tanstack/react-query';

import * as portal from './portal';

/**
 * React Query над портальным API — единственное хранилище данных экранов (CONVENTIONS.md §3).
 * Ключи — по эндпоинту; после действия (принять, подписать, вернуть…) мутация кладёт ответ ERP
 * в кэш и инвалидирует связанные списки: ERP — источник правды, Cabinet ничего не досчитывает.
 */
export const keys = {
  home: ['home'] as const,
  requests: ['requests'] as const,
  requestsList: (params: portal.RequestsQuery = {}) =>
    Object.keys(params).length > 0 ? (['requests', params] as const) : (['requests'] as const),
  request: (id: number) => ['requests', id] as const,
  quotes: ['quotes'] as const,
  quote: (id: number) => ['quotes', id] as const,
  contracts: ['contracts'] as const,
  invoices: ['invoices'] as const,
  acts: ['acts'] as const,
  deliveries: ['deliveries'] as const,
  documents: (params: portal.DocumentsQuery = {}) => ['documents', params] as const,
  letters: (params: portal.LettersQuery = {}) => ['letters', params] as const,
  catalog: (params: portal.CatalogQuery) => ['catalog', params] as const,
  catalogCategories: ['catalog', 'categories'] as const,
  catalogItem: (id: number) => ['catalog', 'item', id] as const,
  company: ['company'] as const,
  team: ['team'] as const,
  sessions: ['sessions'] as const,
  notificationSettings: ['notifications', 'settings'] as const,
  // Не под ['me']: выход стирает всё, кроме ['me'], — статус Telegram прошлого контакта не должен пережить выход.
  telegram: ['telegram'] as const,
  /** Лента чата кабинета: первая страница, дальше опрос дописывает в тот же кэш (`hooks/useMessagesFeed.ts`). */
  messages: ['messages'] as const,
  partnerProducts: ['partner', 'products'] as const,
  partnerProductList: (params: portal.PartnerProductsQuery) => ['partner', 'products', 'list', params] as const,
  partnerProduct: (id: number) => ['partner', 'products', 'item', id] as const,
  partnerProductDocuments: (productId: number) => ['partner', 'products', productId, 'documents'] as const,
  priceListTask: (taskId: string) => ['partner', 'price-list', taskId] as const,
  partnerOrders: ['partner', 'orders'] as const,
  partnerOrderList: (params: portal.PartnerOrdersQuery) => ['partner', 'orders', 'list', params] as const,
  partnerOrder: (id: number) => ['partner', 'orders', 'item', id] as const,
  partnerPriceRequests: ['partner', 'price-requests'] as const,
  partnerPriceRequestList: (params: portal.PartnerPriceRequestsQuery) =>
    ['partner', 'price-requests', 'list', params] as const,
  partnerPriceRequest: (id: number) => ['partner', 'price-requests', 'item', id] as const,
  partnerFinance: ['partner', 'finance'] as const,
  verify: (code: string) => ['verify', code] as const,
  partnerApplication: ['company', 'partner-application'] as const,
  securityLog: ['company', 'security-log'] as const,
  legal: ['legal'] as const,
  legalPolicy: ['legal', 'policy'] as const,
  docLink: (token: string) => ['doc-link', token] as const,
};

/** Список раздела грузится, только если у сессии есть его модуль (партнёру клиентские разделы закрыты, ADR-0022). */
interface ListOptions {
  enabled?: boolean;
}

export type UseRequestsOptions = ListOptions & portal.RequestsQuery;

export const useRequests = ({ enabled = true, ...params }: UseRequestsOptions = {}) =>
  useQuery({
    queryKey: keys.requestsList(params),
    queryFn: () => portal.listRequests(params),
    placeholderData: keepPreviousData,
    enabled,
  });
export const useRequest = (id: number) =>
  useQuery({ queryKey: keys.request(id), queryFn: () => portal.getRequest(id), enabled: Number.isFinite(id) });
export function useReorderRequest() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => portal.reorderRequest(id),
    onSuccess: (created) => {
      queryClient.setQueryData(keys.request(created.id), created);
      void queryClient.invalidateQueries({ queryKey: keys.requests });
    },
  });
}
export const useQuotes = ({ enabled = true }: ListOptions = {}) =>
  useQuery({ queryKey: keys.quotes, queryFn: portal.listQuotes, enabled });
export const useQuote = (id: number) =>
  useQuery({ queryKey: keys.quote(id), queryFn: () => portal.getQuote(id), enabled: Number.isFinite(id) });
export const useContracts = ({ enabled = true }: ListOptions = {}) =>
  useQuery({ queryKey: keys.contracts, queryFn: portal.listContracts, enabled });
export const useInvoices = ({ enabled = true }: ListOptions = {}) =>
  useQuery({ queryKey: keys.invoices, queryFn: portal.listInvoices, enabled });
export const useActs = ({ enabled = true }: ListOptions = {}) =>
  useQuery({ queryKey: keys.acts, queryFn: portal.listActs, enabled });
export const useDeliveries = ({ enabled = true }: ListOptions = {}) =>
  useQuery({ queryKey: keys.deliveries, queryFn: portal.listDeliveries, enabled });
export const useDocuments = (params: portal.DocumentsQuery = {}) =>
  useQuery({ queryKey: keys.documents(params), queryFn: () => portal.listDocuments(params) });
/** Главная: действия, дела в работе, ответственный. Каждый заход на «/» перечитывает ответ — решение могло быть принято на другом экране. */
export const useHome = () =>
  useQuery({ queryKey: keys.home, queryFn: portal.getHome, refetchOnMount: 'always' });
export const useLetters = (params: portal.LettersQuery = {}) =>
  useQuery({ queryKey: keys.letters(params), queryFn: () => portal.listLetters(params) });
export const useCatalogCategories = () =>
  useQuery({ queryKey: keys.catalogCategories, queryFn: portal.listCatalogCategories });
export const useCatalog = (params: portal.CatalogQuery, enabled = true) =>
  useQuery({
    queryKey: keys.catalog(params),
    queryFn: () => portal.listCatalog(params),
    placeholderData: keepPreviousData,
    enabled,
  });
export const useCatalogItem = (id: number) =>
  useQuery({ queryKey: keys.catalogItem(id), queryFn: () => portal.getCatalogItem(id), enabled: Number.isFinite(id) });
export const useCompany = ({ enabled = true }: { enabled?: boolean } = {}) =>
  useQuery({ queryKey: keys.company, queryFn: portal.getCompany, enabled });
export const useCompanySecurityLog = ({ enabled = true }: { enabled?: boolean } = {}) =>
  useQuery({ queryKey: keys.securityLog, queryFn: portal.getCompanySecurityLog, enabled });
export const useTeam = ({ enabled = true }: { enabled?: boolean } = {}) =>
  useQuery({ queryKey: keys.team, queryFn: portal.listTeam, enabled });
export const useSessions = ({ enabled = true }: { enabled?: boolean } = {}) =>
  useQuery({ queryKey: keys.sessions, queryFn: portal.listSessions, enabled });

/** Шаг опроса статуса Telegram; в тестах короткий, чтобы не ждать секунды реального времени. */
export const TELEGRAM_POLL_MS = import.meta.env.MODE === 'test' ? 50 : 3000;

/**
 * Статус Telegram контакта. `poll` — опрашивать, пока экран ждёт привязки или отключения (ADR-0023 п. 3: статус меняет
 * проекция CRM, обычно за секунды); без опроса — обычный запрос с кэшем.
 */
export const useTelegramStatus = ({ enabled = true, poll = false }: { enabled?: boolean; poll?: boolean } = {}) =>
  useQuery({
    queryKey: keys.telegram,
    queryFn: portal.getTelegramStatus,
    enabled,
    refetchInterval: poll ? TELEGRAM_POLL_MS : false,
  });
export const useCreateTelegramLink = () => useMutation({ mutationFn: portal.createTelegramLink });
/** Проверочное сообщение в Telegram; 409 `TELEGRAM_NOT_LINKED` — статус перечитывается (вызывающий решает по ошибке). */
export const useSendTelegramTest = () => useMutation({ mutationFn: portal.sendTelegramTest });
export const useUnlinkTelegram = () =>
  useInvalidatingMutation(portal.unlinkTelegram, [], (status, client) => client.setQueryData(keys.telegram, status));
export const usePartnerProducts = (
  params: portal.PartnerProductsQuery,
  options: { enabled?: boolean } = {},
) =>
  useQuery({
    queryKey: keys.partnerProductList(params),
    queryFn: () => portal.listPartnerProducts(params),
    placeholderData: keepPreviousData,
    enabled: options.enabled ?? true,
  });
export const usePartnerProduct = (id: number | null) =>
  useQuery({
    queryKey: keys.partnerProduct(id ?? 0),
    queryFn: () => portal.getPartnerProduct(id as number),
    enabled: id !== null,
  });

/** Состояние загрузки прайса: опрашивается, пока ERP обрабатывает файл (`pending` / `running`). */
export const PRICE_TASK_POLL_MS = 1500;
export const usePriceListTask = (taskId: string | null) =>
  useQuery({
    queryKey: keys.priceListTask(taskId ?? ''),
    queryFn: () => portal.getPriceListTask(taskId as string),
    enabled: taskId !== null,
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === 'completed' || status === 'failed' ? false : PRICE_TASK_POLL_MS;
    },
    gcTime: 0,
  });

/** Мутация, после которой связанные списки перечитываются у ERP. */
function useInvalidatingMutation<TVars, TData>(
  mutationFn: (vars: TVars) => Promise<TData>,
  invalidate: QueryKey[],
  onData?: (data: TData, client: ReturnType<typeof useQueryClient>) => void,
) {
  const client = useQueryClient();
  return useMutation({
    mutationFn,
    onSuccess: (data) => {
      onData?.(data, client);
      for (const queryKey of invalidate) void client.invalidateQueries({ queryKey });
    },
  });
}

export const useCreateRequest = () => useInvalidatingMutation(portal.createRequest, [keys.requests]);
export const useUploadFile = () => useMutation({ mutationFn: portal.uploadFile });

/** После акцепта ERP сам создаёт договор (BUSINESS §4, шаг 6) — перечитываем договоры и документы. */
export const useAcceptQuote = (id: number) =>
  useInvalidatingMutation(
    (code: string) => portal.acceptQuote(id, code),
    [keys.quotes, keys.contracts, keys.requests, ['documents']],
    (quote, client) => client.setQueryData(keys.quote(id), quote),
  );
/** Запрос кода акцепта: ERP отправляет код контакту; кэш не меняется. */
export const useRequestQuoteCode = (id: number) => useMutation({ mutationFn: () => portal.requestQuoteCode(id) });
/** Опрос итога письма с кодом: раз в 2 с, пока письмо в очереди, не дольше минуты (0.10, FR-12). */
const CODE_POLL_MS = 2000;
const CODE_POLL_LIMIT_MS = 60_000;
export const useQuoteCodeDelivery = (id: number, delivery: string | null, since: number) =>
  useQuery({
    queryKey: ['quote-code-delivery', id, delivery, since],
    queryFn: () => portal.getQuoteCodeDelivery(id, delivery ?? ''),
    enabled: delivery !== null,
    refetchInterval: (query) =>
      query.state.data?.state === 'queued' && Date.now() - since < CODE_POLL_LIMIT_MS ? CODE_POLL_MS : false,
  });
export const useRejectQuote = (id: number) =>
  useInvalidatingMutation(
    (reason: string) => portal.rejectQuote(id, reason),
    [keys.quotes, keys.requests],
    (quote, client) => client.setQueryData(keys.quote(id), quote),
  );

/** Комментарий к КП: карточка КП перечитывается у ERP (лента `comments`). */
export const useAddQuoteComment = (id: number) =>
  useInvalidatingMutation((text: string) => portal.addQuoteComment(id, text), [keys.quote(id)]);

export const useSignContract = () => useInvalidatingMutation(portal.signContract, [keys.contracts, ['documents']]);
/** «Есть замечания»: сначала своя редакция в `POST /uploads` (если приложена), затем `POST /contracts/{id}/remarks`. */
export const useSubmitContractRemarks = () =>
  useInvalidatingMutation(
    async ({ id, comment, file }: { id: number; comment: string; file: File | null }) => {
      const upload_id = file ? (await portal.uploadFile(file)).upload_id : undefined;
      return portal.submitContractRemarks(id, { comment, ...(upload_id ? { upload_id } : {}) });
    },
    [keys.contracts],
  );
export const useDeclineContractRenewal = () => useInvalidatingMutation(portal.declineContractRenewal, [keys.contracts]);
export const useRestoreContractRenewal = () => useInvalidatingMutation(portal.restoreContractRenewal, [keys.contracts]);
/**
 * Приёмка акта: если приложен скан — сначала `POST /uploads`, затем `POST /acts/{id}/accept {upload_id}`;
 * без скана — приёмка без тела. Ошибка любого шага — ошибка мутации (диалог показывает её текстом).
 */
export const useAcceptAct = () =>
  useInvalidatingMutation(
    async ({ id, scan }: { id: number; scan?: File | null }) => {
      const uploadId = scan ? (await portal.uploadFile(scan)).upload_id : undefined;
      return portal.acceptAct(id, uploadId);
    },
    [keys.acts, ['documents']],
  );
/**
 * «Я оплатил»: сначала файл в `POST /uploads`, затем `POST /invoices/{id}/proofs {upload_id, …}`. Ошибка любого шага —
 * ошибка мутации; после успеха счета перечитываются (платёжка появится в `proofs` со статусом «на проверке»).
 */
export const useSubmitPaymentProof = () =>
  useInvalidatingMutation(
    async ({ id, file, ...rest }: { id: number; file: File } & Omit<portal.PaymentProofCreate, 'upload_id'>) => {
      const { upload_id } = await portal.uploadFile(file);
      return portal.submitPaymentProof(id, { upload_id, ...rest });
    },
    [keys.invoices],
  );
export const useReturnAct = () =>
  useInvalidatingMutation(
    ({ id, reason }: { id: number; reason: string }) => portal.returnAct(id, reason),
    [keys.acts],
  );

/** Поставка принята или оспорена клиентом — строка заменяется ответом ERP, список перечитывается. */
function replaceDeliveryLine(line: portal.DeliveryLine, client: ReturnType<typeof useQueryClient>) {
  client.setQueryData<portal.DeliveryLine[]>(keys.deliveries, (lines) =>
    lines?.map((item) => (item.id === line.id ? line : item)),
  );
}
export const useAcceptDelivery = () =>
  useInvalidatingMutation(portal.acceptDelivery, [keys.deliveries], replaceDeliveryLine);
export const useDisputeDelivery = () =>
  useInvalidatingMutation(
    ({ id, reason }: { id: number; reason: string }) => portal.disputeDelivery(id, reason),
    [keys.deliveries],
    replaceDeliveryLine,
  );

export const useUpdateCompany = () =>
  useInvalidatingMutation(portal.updateCompany, [['me']], (company, client) =>
    client.setQueryData(keys.company, company),
  );
export const useUploadCompanyLogo = () =>
  useInvalidatingMutation(portal.uploadCompanyLogo, [['me']], (company, client) => client.setQueryData(keys.company, company));
export const useDeleteCompanyLogo = () =>
  useInvalidatingMutation(portal.deleteCompanyLogo, [['me']], (company, client) => client.setQueryData(keys.company, company));
export const useInviteTeamMember = () => useInvalidatingMutation(portal.inviteTeamMember, [keys.team]);
export const useUpdateTeamMember = () =>
  useInvalidatingMutation(
    ({ id, body }: { id: number; body: portal.TeamMemberUpdate }) => portal.updateTeamMember(id, body),
    [keys.team, ['me']],
  );
export const useDeactivateTeamMember = () =>
  useInvalidatingMutation((id: number) => portal.deactivateTeamMember(id), [keys.team]);
export const useRevokeOtherSessions = () => useInvalidatingMutation(portal.revokeOtherSessions, [keys.sessions]);
export const useEndSecurityEventSession = () => useInvalidatingMutation(portal.endSecurityEventSession, [keys.securityLog]);

// --- «Мои товары» партнёра (PART-2) -------------------------------------------------------------

export const useUploadPriceList = () => useMutation({ mutationFn: portal.uploadPriceList });
/** Реальная загрузка меняет карточки и цены; предпросмотр — нет, список перечитывает мастер после записи. */
export const useSubmitPartnerProducts = () =>
  useInvalidatingMutation(portal.submitPartnerProducts, [keys.partnerProducts]);
export const useConfirmPartnerOffers = () =>
  useInvalidatingMutation(portal.confirmPartnerOffers, [keys.partnerProducts]);

// --- публичная проверка официальных документов (ADR-0024 §6, SIGN-VERIFY-1) -----------------------

export const useVerifyDocument = (code: string, enabled = true) =>
  useQuery({
    queryKey: keys.verify(code),
    queryFn: () => portal.verifyDocument(code),
    enabled: Boolean(code) && enabled,
    retry: false,
  });

// --- заявки кандидатов в партнёры (ADR-0022, DECISIONS 2026-11-05, PART-ONBOARD-1) --------------

export const useCompanyPartnerApplication = (options: { enabled?: boolean } = {}) =>
  useQuery({
    queryKey: keys.partnerApplication,
    queryFn: portal.getCompanyPartnerApplication,
    enabled: options.enabled ?? true,
  });

export const useSubmitCompanyPartnerApplication = () =>
  useInvalidatingMutation(portal.submitCompanyPartnerApplication, [keys.partnerApplication]);

export const useAgreeCompanyPartnerContract = () =>
  useInvalidatingMutation(portal.agreeCompanyPartnerContract, [keys.partnerApplication]);

export const useReturnCompanyPartnerContract = () =>
  useInvalidatingMutation(portal.returnCompanyPartnerContract, [keys.partnerApplication]);

export const useUploadCompanyPartnerSignedScan = () =>
  useInvalidatingMutation(portal.uploadCompanyPartnerSignedScan, [keys.partnerApplication]);

export const useSubmitPartnerApplication = () =>
  useMutation({ mutationFn: portal.submitPartnerApplication });

// --- настройки каналов уведомлений (Wave J3, ADR-0023) -------------------------------------------

export const useNotificationSettings = () =>
  useQuery({ queryKey: keys.notificationSettings, queryFn: portal.getNotificationSettings });

export const useUpdateNotificationSettings = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: portal.updateNotificationSettings,
    onSuccess: (data) => {
      qc.setQueryData(keys.notificationSettings, data);
    },
  });
};

// --- заказы партнёра и запросы цен (K2-orders) ----------------------------------------------------

export const usePartnerOrders = (params: portal.PartnerOrdersQuery = {}, options: ListOptions = {}) =>
  useQuery({
    queryKey: keys.partnerOrderList(params),
    queryFn: () => portal.listPartnerOrders(params),
    enabled: options.enabled ?? true,
  });

export const usePartnerOrderDetail = (id: number | null, options: ListOptions = {}) =>
  useQuery({
    queryKey: keys.partnerOrder(id ?? 0),
    queryFn: () => portal.getPartnerOrder(id!),
    enabled: (options.enabled ?? true) && typeof id === 'number' && id > 0,
  });

export const useConfirmPartnerOrder = () =>
  useInvalidatingMutation(
    ({ id, body }: { id: number; body: portal.PartnerOrderConfirmRequest }) =>
      portal.confirmPartnerOrder(id, body),
    [keys.partnerOrders, keys.partnerFinance],
  );

export const useRequestPartnerOrderDateChange = () =>
  useInvalidatingMutation(
    ({ id, body }: { id: number; body: portal.PartnerOrderDateChangeRequest }) =>
      portal.requestPartnerOrderDateChange(id, body),
    [keys.partnerOrders],
  );

export const useShipPartnerOrder = () =>
  useInvalidatingMutation(
    ({ id, body }: { id: number; body: portal.PartnerShipmentNoticeRequest }) =>
      portal.shipPartnerOrder(id, body),
    [keys.partnerOrders, keys.partnerFinance],
  );

export const usePartnerPriceRequests = (params: portal.PartnerPriceRequestsQuery = {}, options: ListOptions = {}) =>
  useQuery({
    queryKey: keys.partnerPriceRequestList(params),
    queryFn: () => portal.listPartnerPriceRequests(params),
    enabled: options.enabled ?? true,
  });

export const usePartnerPriceRequestDetail = (id: number | null, options: ListOptions = {}) =>
  useQuery({
    queryKey: keys.partnerPriceRequest(id ?? 0),
    queryFn: () => portal.getPartnerPriceRequest(id!),
    enabled: (options.enabled ?? true) && typeof id === 'number' && id > 0,
  });

export const useRespondPartnerPriceRequest = () =>
  useInvalidatingMutation(
    ({ id, body }: { id: number; body: portal.PartnerPriceRequestResponse }) =>
      portal.respondPartnerPriceRequest(id, body),
    [keys.partnerPriceRequests, keys.partnerFinance],
  );

export const usePartnerFinance = (params: portal.PartnerFinanceQuery = {}, options: ListOptions = {}) =>
  useQuery({
    queryKey: [...keys.partnerFinance, params],
    queryFn: () => portal.getPartnerFinanceSummary(params),
    enabled: options.enabled ?? true,
  });

export const usePartnerProductDocuments = (productId: number | null, options: ListOptions = {}) =>
  useQuery({
    queryKey: keys.partnerProductDocuments(productId ?? 0),
    queryFn: () => portal.listPartnerProductDocuments(productId!),
    enabled: (options.enabled ?? true) && typeof productId === 'number' && productId > 0,
  });

export const useUploadPartnerProductDocument = () =>
  useInvalidatingMutation(
    ({
      productId,
      data,
    }: {
      productId: number;
      data: {
        file?: File;
        upload_id?: string;
        kind?: string;
        title: string;
        number?: string;
        issued_by?: string;
        issued_at?: string;
        valid_until?: string;
      };
    }) => portal.uploadPartnerProductDocument(productId, data),
    [keys.partnerProducts],
  );

export const useDeletePartnerProductDocument = () =>
  useInvalidatingMutation(
    ({ productId, docId }: { productId: number; docId: number }) =>
      portal.deletePartnerProductDocument(productId, docId),
    [keys.partnerProducts],
  );

// --- Оферта и политика Кабинета (ДВ-5) --------------------------------------------------------

/** Действующие редакции для экрана принятия; ключ не под `['me']`, но выход стирает и его. */
export const useLegal = ({ enabled = true }: { enabled?: boolean } = {}) =>
  useQuery({ queryKey: keys.legal, queryFn: portal.getLegal, enabled, staleTime: 0, retry: false });

/** Политика для ссылки на экране входа: не опубликована или запрос не удался — ссылки нет. */
export const useLegalPolicy = () =>
  useQuery({ queryKey: keys.legalPolicy, queryFn: portal.getLegalPolicy, staleTime: 10 * 60_000, retry: false });

/** Принять действующие редакции; после — `['me'].legal_pending` гаснет, и кабинет открывается. */
export function useAcceptLegal() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ editionIds, language }: { editionIds: number[]; language: portal.LegalLang }) =>
      portal.acceptLegal(editionIds, language),
    onSuccess: (result) => {
      queryClient.setQueryData(keys.legal, result);
      void queryClient.invalidateQueries({ queryKey: ['me'] });
    },
    // 409: за время чтения вышла новая редакция — экран перечитывает действующие
    onError: () => void queryClient.invalidateQueries({ queryKey: keys.legal }),
  });
}

// --- документ по ссылке из письма (ДК-1, ДК-2) -------------------------------------------------------------------

/** Документ по ссылке: открытие пишется в журнал ссылки, поэтому без повторов и без перезапроса при возврате на вкладку. */
export const useDocLink = (token: string) =>
  useQuery({
    queryKey: keys.docLink(token),
    queryFn: () => portal.openDocLink(token),
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });

/**
 * WAY-OUT-3: the link may be revoked, expired or superseded while the page is open — any 410 re-reads the document, and
 * the page shows that one state instead of the content with errors over it.
 */
function useLinkGone(token: string) {
  const queryClient = useQueryClient();
  return (error: unknown) => {
    if (portal.isPortalApiError(error, 410)) void queryClient.invalidateQueries({ queryKey: keys.docLink(token) });
  };
}

export function useRequestDocLinkCode(token: string) {
  return useMutation({ mutationFn: () => portal.requestDocLinkCode(token), onError: useLinkGone(token) });
}

export function useVerifyDocLinkCode(token: string) {
  return useMutation({ mutationFn: (code: string) => portal.verifyDocLinkCode(token, code), onError: useLinkGone(token) });
}

/** Действие по ссылке; ответ — документ после действия, он кладётся в кэш, прочие списки кабинета устаревают. */
export function useActOnDocLink(token: string) {
  const queryClient = useQueryClient();
  return useMutation({
    onError: useLinkGone(token),
    mutationFn: ({ action, text, extra }: { action: portal.DocLinkAction; text?: string; extra?: portal.DocLinkActExtra }) =>
      portal.actOnDocLink(token, action, text, extra),
    onSuccess: (view) => {
      queryClient.setQueryData(keys.docLink(token), view);
      void queryClient.invalidateQueries({ queryKey: keys.partnerOrders });
      void queryClient.invalidateQueries({ queryKey: keys.partnerPriceRequests });
      void queryClient.invalidateQueries({ queryKey: keys.quotes });
      void queryClient.invalidateQueries({ queryKey: keys.requests });
    },
  });
}
