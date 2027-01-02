/**
 * Сгенерировано scripts/gen-crm-form-types.mjs из packages/contracts/openapi/crm.yaml — не править руками.
 */

export interface paths {
    "/api/v1/leads/web": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Web Lead
         * @description Форма «Запрос» со страницы входа Cabinet → лид CRM с источником `web` (ARCHITECTURE §17).
         *
         *     Без аутентификации. Нужны телефон или e-mail и `consent: true` (согласие на обработку ПДн,
         *     Q-12). Ошибки: 422 `validation_failed` с `details.reason` (`consent_required` |
         *     `form_token_invalid` | `form_too_fast` | `form_token_expired` | `contact_required` |
         *     `email_required` (пустая почта при включённой «почте обязательна» или при `reply_to=email`) |
         *     `invalid_phone` | `invalid_email`; у несуществующего почтового домена ещё `domain_missing`,
         *     при сбое DNS заявка принимается), 429 `rate_limited` (окно по IP расходуют только запросы,
         *     прошедшие проверку контакта). Телефон Узбекистана — `+998` и 9 цифр.
         *     Повторный запрос известного контакта дополняет существующую карточку. Необязательные факты
         *     об источнике (`form`, `page`, `referrer`, `utm`, `landing_language`) сохраняются в лиде. Ответ
         *     для экрана «Что дальше»: `request_number` и `first_response_minutes`.
         *     `reply_to` (`email` | `telegram`) — куда прислать ответ; при `telegram` и новой заявке в ответе
         *     `telegram_url` — подписанная ссылка на бота (14 дней). Повтор известного контакта, контакт
         *     клиента и отброшенный запрос ссылки не получают.
         */
        post: operations["web_lead"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/leads/web/token": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Web Lead Token
         * @description Токен формы «Запрос»: получить при показе формы, отправить в `form_token`.
         *
         *     Без аутентификации. Отправка раньше `min_fill_seconds` или после `expires_at` отклоняется.
         */
        get: operations["web_lead_token"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
}
export type webhooks = Record<string, never>;
export interface components {
    schemas: {
        /**
         * ErrorDetails
         * @description Подробности ошибки; кроме описанных полей бывают контекстные (`assigned_user_name`, …).
         */
        ErrorDetails: {
            /**
             * Errors
             * @description ошибки валидации запроса по полям
             */
            errors?: {
                [key: string]: unknown;
            }[] | null;
            /**
             * Field
             * @description поле формы, к которому относится ошибка
             */
            field?: string | null;
            /** @description подкод конкретного случая */
            reason?: components["schemas"]["Reason"] | null;
        } & {
            [key: string]: unknown;
        };
        /** ErrorOut */
        ErrorOut: {
            /**
             * Code
             * @description класс ошибки: conflict, validation_failed, not_found, …
             */
            code: string;
            details: components["schemas"]["ErrorDetails"];
            /**
             * Message
             * @description для логов; пользователю — текст по code/details.reason
             */
            message: string;
        };
        /**
         * Reason
         * @description Подкоды `details.reason` — контракт с фронтом: значения не переименовывать.
         * @enum {string}
         */
        Reason: "email_taken" | "invalid_email" | "invalid_phone" | "telegram_taken" | "position_unknown" | "telegram_linked_elsewhere" | "telegram_unknown" | "telegram_not_linked" | "telegram_refused" | "bot_not_configured" | "wrong_password" | "same_password" | "weak_password" | "inactive_colleague" | "lead_taken" | "take_first" | "deal_not_closed" | "not_lead_owner" | "already_with_bot" | "no_open_handoff" | "snooze_range" | "service_request_closed" | "file_too_large" | "file_empty" | "file_type" | "kb_markdown_only" | "kb_format" | "document_indexing" | "setup_done" | "setup_code_invalid" | "setup_code_expired" | "setup_locked" | "invalid_bot_token" | "telegram_unavailable" | "requisites_owned_by_erp" | "secrets_key_missing" | "bot_not_running" | "channel_not_configured" | "channel_send_failed" | "assist_disabled" | "assist_budget" | "assist_unavailable" | "assist_empty" | "assist_no_history" | "deal_won_final" | "deal_owned_by_erp" | "no_consent" | "no_reply_channel" | "no_email_consent" | "email_undeliverable" | "no_bot_channel" | "reply_in_progress" | "delivery_unknown" | "delivery_unconfirmed" | "reply_channel_changed" | "litellm_unavailable" | "model_key_required" | "model_in_config" | "erp_not_configured" | "erp_invalid_url" | "erp_unauthorized" | "erp_unavailable" | "erp_bad_response" | "erp_rate_limited" | "client_not_in_erp" | "erp_inn_conflict" | "erp_partner_verification" | "erp_pairing_code_invalid" | "erp_pairing_code_expired" | "erp_pairing_code_used" | "erp_pairing_unsupported" | "erp_https_required" | "erp_bootstrap_rejected" | "erp_bootstrap_closed" | "erp_bootstrap_unavailable" | "smtp_not_configured" | "smtp_invalid_host" | "smtp_unavailable" | "smtp_auth_failed" | "smtp_tls_failed" | "smtp_rejected" | "mail_not_resendable" | "invite_in_progress" | "offsite_key_invalid" | "offsite_folder_invalid" | "offsite_not_configured" | "offsite_delivery_failed" | "offsite_login_invalid" | "offsite_app_password_invalid" | "lead_exists" | "client_exists" | "contact_required" | "email_required" | "form_token_invalid" | "form_too_fast" | "form_token_expired" | "rate_limited" | "consent_required" | "ai_spend_period" | "service_not_switchable" | "telegram_paused" | "sso_not_configured" | "platform_access_denied" | "eds_access_denied" | "user_not_provisioned" | "user_inactive" | "erp_email_conflict" | "won_decided_by_erp" | "handoff_no_consent" | "consent_via_bot" | "name_required" | "phone_invalid" | "timezone_unknown" | "signature_invalid" | "avatar_empty" | "avatar_too_large" | "avatar_unsupported_type" | "avatar_type_mismatch" | "deputy_is_self" | "deputy_period_reversed" | "deputy_period_past" | "deputy_period_too_long" | "deputy_not_colleague" | "not_a_deputy" | "reset_token_invalid" | "ticket_subject_unknown" | "ticket_text_empty" | "ticket_text_too_long" | "ticket_page_invalid" | "ticket_status_unknown" | "ticket_status_transition" | "ticket_reply_empty" | "ticket_reply_too_long" | "ticket_rate_limited" | "ticket_label_invalid" | "article_title_empty" | "article_title_too_long" | "article_body_empty" | "article_body_too_long" | "article_language_unknown" | "article_status_unknown" | "contact_channel_required" | "request_not_allowed" | "request_key_reused" | "erp_request_conflict" | "request_not_failed" | "request_not_retryable" | "mail_in_work_by_other" | "mail_handled" | "mail_not_returnable" | "mail_registering" | "mail_type_name_taken" | "mail_type_in_use" | "mail_rule_exists" | "mail_type_inactive" | "mail_no_handover_target" | "second_factor_code_invalid" | "second_factor_not_started" | "second_factor_already_enabled" | "second_factor_not_enabled";
        /**
         * WebFormToken
         * @description Токен формы «Запрос»: выдаётся вместе с формой, отправляется в `form_token`.
         */
        WebFormToken: {
            /**
             * Expires At
             * Format: date-time
             */
            expires_at: string;
            /** Min Fill Seconds */
            min_fill_seconds: number;
            /** Token */
            token: string;
        };
        /**
         * WebLeadAccepted
         * @description 202: запрос принят. `lead_id` пустой — запрос отброшен антиспамом (honeypot).
         *
         *     For the «What next» screen (LID-5): `request_number` is the number to show to the submitter
         *     (`L-0042`, same as in the staff card) and `first_response_minutes` is the first-response time
         *     from the «Website forms» settings. Both are null when the request was dropped.
         */
        WebLeadAccepted: {
            /** First Response Minutes */
            first_response_minutes?: number | null;
            /** Lead Id */
            lead_id: number | null;
            /** Request Number */
            request_number?: string | null;
            /**
             * Telegram Url
             * @description Signed bot link (`https://t.me/<bot>?start=lead_…`, 14 days) for the «open in Telegram» button. Only for a NEW lead of this very request with `reply_to=telegram`; null for repeat requests, known client contacts, dropped requests, `reply_to=email` and when the bot is not configured.
             */
            telegram_url?: string | null;
        };
        /**
         * WebLeadIn
         * @description Форма «Запрос» со страницы входа Cabinet: вложений в первой версии нет (Q-12).
         *
         *     `consent` — согласие на обработку персональных данных, обязательно `true` (Q-12): иначе
         *     422 `consent_required`. `website` — honeypot: человек поле не видит; заполнено — запрос
         *     принят, лид не создан.
         */
        WebLeadIn: {
            /** Company */
            company?: string | null;
            /**
             * Consent
             * @description Согласие на обработку персональных данных; обязательно true (иначе 422 consent_required).
             * @default false
             */
            consent: boolean;
            /** Email */
            email?: string | null;
            /**
             * Form
             * @description Form key, e.g. `request`, `site`, `site-customer`, `site-partner`.
             */
            form?: string | null;
            /** Form Token */
            form_token: string;
            /** Landing Language */
            landing_language?: string | null;
            /**
             * Language
             * @default ru
             * @enum {string}
             */
            language: "ru" | "uz" | "en";
            /** Name */
            name: string;
            /**
             * Page
             * @description Landing page path.
             */
            page?: string | null;
            /** Phone */
            phone?: string | null;
            /** Referrer */
            referrer?: string | null;
            /**
             * Reply To
             * @description Where to send the answer: `email` or `telegram` (KAN-1). `telegram` makes the 202 carry `telegram_url`; absent — the site did not ask.
             */
            reply_to?: ("email" | "telegram") | null;
            /** Text */
            text: string;
            utm?: components["schemas"]["WebLeadUtm"] | null;
            /** Website */
            website?: string | null;
        };
        /**
         * WebLeadUtm
         * @description UTM parameters of the landing URL, as the site saw them; all optional.
         */
        WebLeadUtm: {
            /** Utm Campaign */
            utm_campaign?: string | null;
            /** Utm Content */
            utm_content?: string | null;
            /** Utm Medium */
            utm_medium?: string | null;
            /** Utm Source */
            utm_source?: string | null;
            /** Utm Term */
            utm_term?: string | null;
        };
    };
    responses: never;
    parameters: never;
    requestBodies: never;
    headers: never;
    pathItems: never;
}
export type $defs = Record<string, never>;
export interface operations {
    web_lead: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["WebLeadIn"];
            };
        };
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WebLeadAccepted"];
                };
            };
            /** @description Ошибка валидации */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorOut"];
                };
            };
            /** @description Too many requests from this address (`details.reason=rate_limited`) */
            429: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorOut"];
                };
            };
        };
    };
    web_lead_token: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WebFormToken"];
                };
            };
            /** @description Ошибка валидации */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorOut"];
                };
            };
        };
    };
}
