"""Каталог возможностей Платформы (роли как данные). ГЕНЕРИРУЕТСЯ — не править руками (ADR-0012).

Источник: packages/contracts/platform-rbac.yaml (version 2). Пересоздание:
`make -C apps/crm platform-roles`; тест `tests/unit/domain/test_platform_roles.py` сверяет
файл с каталогом.
"""

from typing import Final

# Системные роли: неизменны, не удаляются (код в `platform_roles.code` как есть).
SYSTEM_ROLE_CODES: Final[tuple[str, ...]] = (
    "ADMIN",
    "DIRECTOR",
)

# Шаблоны: при первом запуске создаются обычными ролями с кодом `tpl:<код>`.
TEMPLATE_ROLE_CODES: Final[tuple[str, ...]] = (
    "MANAGER",
    "SUPPLY",
    "ENGINEER",
    "ACCOUNTANT",
    "REGISTRAR",
    "MANAGER_ALL",
    "LAWYER",
)

# Разделы каталога в порядке файла.
RESOURCE_KEYS: Final[tuple[str, ...]] = (
    "dashboard.queue",
    "dashboard.summary",
    "crm.leads",
    "crm.leads.triage",
    "crm.leads.override",
    "crm.mail",
    "crm.clients",
    "eds.inbox",
    "eds.inbox.register",
    "eds.drafts",
    "eds.projects",
    "eds.payments",
    "eds.memo.create",
    "eds.memo.approve",
    "eds.signing.manage",
    "eds.visa.finance",
    "eds.visa.legal",
    "erp.calc",
    "erp.calc.goods",
    "erp.calc.services",
    "erp.stock",
    "chats.internal",
    "chats.external",
    "admin",
    "admin.system",
    "company.settings",
)

# Допустимые уровни доступа раздела.
RESOURCE_LEVELS: Final[dict[str, tuple[str, ...]]] = {
    "dashboard.queue": (
        "read",
        "full",
    ),
    "dashboard.summary": (
        "read",
        "full",
    ),
    "crm.leads": (
        "read",
        "full",
    ),
    "crm.leads.triage": ("full",),
    "crm.leads.override": ("full",),
    "crm.mail": ("read",),
    "crm.clients": (
        "read",
        "full",
    ),
    "eds.inbox": (
        "read",
        "full",
    ),
    "eds.inbox.register": ("full",),
    "eds.drafts": (
        "read",
        "full",
    ),
    "eds.projects": (
        "read",
        "full",
    ),
    "eds.payments": (
        "read",
        "full",
    ),
    "eds.memo.create": (
        "read",
        "full",
    ),
    "eds.memo.approve": (
        "read",
        "full",
    ),
    "eds.signing.manage": ("full",),
    "eds.visa.finance": ("full",),
    "eds.visa.legal": ("full",),
    "erp.calc": (
        "read",
        "full",
    ),
    "erp.calc.goods": ("full",),
    "erp.calc.services": ("full",),
    "erp.stock": (
        "read",
        "full",
    ),
    "chats.internal": (
        "read",
        "full",
    ),
    "chats.external": (
        "read",
        "full",
    ),
    "admin": (
        "read",
        "full",
    ),
    "admin.system": ("full",),
    "company.settings": (
        "read",
        "full",
    ),
}

# Раздел -> уровень -> права CRM `ресурс:действие` (уровень full включает read).
CRM_BACKEND: Final[dict[str, dict[str, tuple[str, ...]]]] = {
    "dashboard.queue": {},
    "dashboard.summary": {
        "read": (
            "dashboard:read",
            "spend:read",
        ),
    },
    "crm.leads": {
        "read": (
            "leads:read",
            "stream:read",
            "dashboard:read",
            "kb:read",
        ),
        "full": (
            "leads:read",
            "leads:take",
            "leads:work",
            "leads:reply",
            "leads:note",
            "leads:assist",
            "leads:create",
            "stream:read",
            "dashboard:read",
            "kb:read",
            "reply_templates:read",
        ),
    },
    "crm.leads.triage": {
        "full": (
            "leads:read",
            "leads:triage",
            "stream:read",
            "dashboard:read",
            "kb:read",
            "mail_inbox:read",
            "mail_inbox:work",
        ),
    },
    "crm.leads.override": {
        "full": (
            "leads:read",
            "leads:take",
            "leads:work",
            "leads:reply",
            "leads:note",
            "leads:assist",
            "leads:override",
            "stream:read",
            "dashboard:read",
            "kb:read",
        ),
    },
    "crm.mail": {
        "read": ("mail_inbox:read",),
    },
    "crm.clients": {
        "read": (
            "clients:read",
            "deals:read",
            "documents:read",
        ),
        "full": (
            "clients:read",
            "clients:write",
            "deals:read",
            "deals:write",
            "documents:read",
            "documents:write",
        ),
    },
    "eds.inbox": {},
    "eds.inbox.register": {},
    "eds.drafts": {},
    "eds.projects": {},
    "eds.payments": {
        "full": ("chats:invoiced",),
    },
    "eds.memo.create": {},
    "eds.memo.approve": {},
    "eds.signing.manage": {},
    "eds.visa.finance": {},
    "eds.visa.legal": {},
    "erp.calc": {},
    "erp.calc.goods": {},
    "erp.calc.services": {},
    "erp.stock": {},
    "chats.internal": {},
    "chats.external": {
        "read": ("chats:read",),
        "full": (
            "chats:read",
            "chats:reply",
            "chats:note",
            "chats:assist",
        ),
    },
    "admin": {
        "read": (
            "users:read",
            "integrations:read",
            "models:read",
            "system:read",
            "external_services:read",
            "backups:read",
            "audit:read",
            "settings:read",
            "reply_templates:read",
            "kb:read",
            "tickets:read",
            "company_articles:read",
        ),
        "full": (
            "users:read",
            "users:write",
            "settings:read",
            "settings:write",
            "integrations:read",
            "integrations:write",
            "models:read",
            "models:test",
            "models:write",
            "system:read",
            "external_services:read",
            "external_services:write",
            "backups:read",
            "backups:write",
            "audit:read",
            "spend:read",
            "kb:read",
            "kb:write",
            "reply_templates:read",
            "reply_templates:write",
            "sandbox:use",
            "export:read",
            "tickets:read",
            "tickets:write",
            "company_articles:read",
            "company_articles:write",
        ),
    },
    "admin.system": {},
    "company.settings": {
        "full": (
            "ticket_label:read",
            "ticket_label:write",
        ),
    },
}

# Раздел -> уровень -> права ERP (`Permission`; уровень full включает read).
ERP_BACKEND: Final[dict[str, dict[str, tuple[str, ...]]]] = {
    "dashboard.queue": {},
    "dashboard.summary": {
        "read": ("deal.read",),
        "full": (
            "deal.read",
            "data.export",
        ),
    },
    "crm.leads": {
        "read": ("people.read",),
        "full": ("people.read",),
    },
    "crm.leads.triage": {
        "full": ("people.read",),
    },
    "crm.leads.override": {
        "full": ("people.read",),
    },
    "crm.mail": {},
    "crm.clients": {
        "read": ("deal.read",),
        "full": (
            "deal.read",
            "deal.manage",
            "quote.send",
        ),
    },
    "eds.inbox": {
        "read": ("deal.read",),
        "full": (
            "deal.read",
            "deal.assign",
        ),
    },
    "eds.inbox.register": {
        "full": (
            "deal.read",
            "catalog.read",
        ),
    },
    "eds.drafts": {
        "read": ("deal.read",),
        "full": (
            "deal.read",
            "quote.review",
        ),
    },
    "eds.projects": {
        "read": ("deal.read",),
        "full": (
            "deal.read",
            "contract.manage",
            "contract.sign",
            "fulfillment.act",
        ),
    },
    "eds.payments": {
        "read": (
            "finance.view",
            "deal.read",
        ),
        "full": (
            "finance.view",
            "deal.read",
            "finance.invoice",
            "finance.payment",
            "finance.rates",
            "data.export",
        ),
    },
    "eds.memo.create": {},
    "eds.memo.approve": {},
    "eds.signing.manage": {},
    "eds.visa.finance": {
        "full": ("deal.read",),
    },
    "eds.visa.legal": {
        "full": (
            "deal.read",
            "contract.approve_template",
        ),
    },
    "erp.calc": {
        "read": (
            "deal.read",
            "catalog.read",
        ),
        "full": (
            "deal.read",
            "catalog.read",
            "deal.manage",
            "quote.build",
            "quote.edit_pricing",
        ),
    },
    "erp.calc.goods": {
        "full": (
            "deal.read",
            "catalog.read",
            "quote.build",
            "quote.edit_pricing",
            "quote.visa_goods",
        ),
    },
    "erp.calc.services": {
        "full": (
            "deal.read",
            "catalog.read",
            "quote.build",
            "quote.visa_services",
        ),
    },
    "erp.stock": {
        "read": (
            "deal.read",
            "catalog.read",
        ),
        "full": (
            "deal.read",
            "catalog.read",
            "catalog.manage",
            "catalog.publish",
            "supply.manage",
            "fulfillment.manage",
        ),
    },
    "chats.internal": {},
    "chats.external": {},
    "admin": {
        "full": ("team.manage",),
    },
    "admin.system": {},
    "company.settings": {
        "read": ("deal.read",),
        "full": (
            "deal.read",
            "settings.edit",
            "settings.charge_templates",
        ),
    },
}

# Раздел -> уровень -> права EDS (`EdsPermission`; уровень full включает read).
EDS_BACKEND: Final[dict[str, dict[str, tuple[str, ...]]]] = {
    "dashboard.queue": {},
    "dashboard.summary": {},
    "crm.leads": {},
    "crm.leads.triage": {},
    "crm.leads.override": {},
    "crm.mail": {},
    "crm.clients": {
        "full": ("files.upload",),
    },
    "eds.inbox": {
        "read": (
            "letters.read",
            "registry.read",
        ),
        "full": (
            "letters.read",
            "registry.read",
            "letters.resolve",
        ),
    },
    "eds.inbox.register": {
        "full": (
            "letters.read",
            "registry.read",
            "letters.register",
            "imports.manage",
        ),
    },
    "eds.drafts": {
        "full": ("approvals.decide",),
    },
    "eds.projects": {
        "read": ("registry.read",),
        "full": (
            "registry.read",
            "registry.export",
        ),
    },
    "eds.payments": {
        "read": ("registry.read",),
        "full": (
            "registry.read",
            "payments.confirm",
        ),
    },
    "eds.memo.create": {
        "full": ("memos.create",),
    },
    "eds.memo.approve": {
        "full": ("memos.approve",),
    },
    "eds.signing.manage": {
        "full": ("signing.manage",),
    },
    "eds.visa.finance": {
        "full": ("approvals.visa_finance",),
    },
    "eds.visa.legal": {
        "full": ("approvals.visa_legal",),
    },
    "erp.calc": {},
    "erp.calc.goods": {},
    "erp.calc.services": {},
    "erp.stock": {},
    "chats.internal": {},
    "chats.external": {},
    "admin": {
        "full": ("bus.manage",),
    },
    "admin.system": {},
    "company.settings": {},
}

# Поле с ограничением -> права ERP, которые оно открывает.
FIELD_ERP_BACKEND: Final[dict[str, tuple[str, ...]]] = {
    "cost_margin": ("quote.view_cost_margin",),
    "supplier_prices": (),
    "totals_only": (),
    "catalog_own_only": ("catalog.own_only",),
}

# Названия системных ролей и шаблонов (ru, uz, en).
ROLE_NAMES: Final[dict[str, dict[str, str]]] = {
    "ADMIN": {
        "ru": "Администратор",
        "uz": "Administrator",
        "en": "Administrator",
    },
    "DIRECTOR": {
        "ru": "Директор",
        "uz": "Direktor",
        "en": "Director",
    },
    "MANAGER": {
        "ru": "Менеджер",
        "uz": "Menejer",
        "en": "Manager",
    },
    "SUPPLY": {
        "ru": "Снабженец",
        "uz": "Taʼminotçi",
        "en": "Supply specialist",
    },
    "ENGINEER": {
        "ru": "Гл. инженер",
        "uz": "Boş muhandis",
        "en": "Chief engineer",
    },
    "ACCOUNTANT": {
        "ru": "Бухгалтер",
        "uz": "Buxgalter",
        "en": "Accountant",
    },
    "REGISTRAR": {
        "ru": "Делопроизводитель",
        "uz": "Iş yurituvçi",
        "en": "Office clerk",
    },
    "MANAGER_ALL": {
        "ru": "Менеджер-универсал",
        "uz": "Universal menejer",
        "en": "All-round manager",
    },
    "LAWYER": {
        "ru": "Юрист",
        "uz": "Yurist",
        "en": "Lawyer",
    },
}

# Матрица системных ролей и шаблонов: раздел -> full|read (скрытые не хранятся).
ROLE_ACCESS: Final[dict[str, dict[str, str]]] = {
    "ADMIN": {
        "admin": "full",
        "admin.system": "full",
        "company.settings": "full",
        "dashboard.queue": "full",
        "chats.internal": "full",
        "eds.memo.create": "full",
        "eds.signing.manage": "full",
    },
    "DIRECTOR": {
        "dashboard.queue": "full",
        "dashboard.summary": "full",
        "crm.mail": "read",
        "crm.leads": "read",
        "crm.leads.override": "full",
        "crm.clients": "full",
        "eds.inbox": "full",
        "eds.inbox.register": "full",
        "eds.drafts": "full",
        "eds.projects": "full",
        "eds.payments": "read",
        "eds.memo.create": "full",
        "eds.memo.approve": "full",
        "erp.calc": "full",
        "erp.calc.goods": "full",
        "erp.calc.services": "full",
        "erp.stock": "full",
        "chats.internal": "full",
        "chats.external": "read",
        "company.settings": "full",
        "admin": "read",
    },
    "MANAGER": {
        "dashboard.queue": "full",
        "crm.leads": "full",
        "crm.clients": "full",
        "erp.calc": "full",
        "eds.inbox": "read",
        "eds.drafts": "read",
        "eds.projects": "full",
        "eds.payments": "read",
        "eds.memo.create": "full",
        "erp.stock": "read",
        "chats.internal": "full",
        "chats.external": "full",
    },
    "SUPPLY": {
        "dashboard.queue": "full",
        "eds.projects": "read",
        "eds.memo.create": "full",
        "erp.calc": "full",
        "erp.calc.goods": "full",
        "erp.stock": "full",
        "chats.internal": "full",
    },
    "ENGINEER": {
        "dashboard.queue": "full",
        "crm.clients": "read",
        "eds.projects": "read",
        "eds.memo.create": "full",
        "erp.calc": "full",
        "erp.calc.services": "full",
        "erp.stock": "full",
        "chats.internal": "full",
    },
    "ACCOUNTANT": {
        "dashboard.queue": "full",
        "dashboard.summary": "read",
        "crm.clients": "read",
        "eds.inbox": "read",
        "eds.projects": "full",
        "eds.payments": "full",
        "eds.visa.finance": "full",
        "eds.memo.create": "full",
        "erp.calc": "read",
        "erp.stock": "read",
        "chats.internal": "full",
        "chats.external": "full",
    },
    "REGISTRAR": {
        "dashboard.queue": "full",
        "crm.leads": "read",
        "crm.leads.triage": "full",
        "crm.clients": "read",
        "eds.inbox": "read",
        "eds.inbox.register": "full",
        "eds.projects": "read",
        "eds.memo.create": "full",
        "chats.internal": "full",
        "chats.external": "read",
    },
    "MANAGER_ALL": {
        "dashboard.queue": "full",
        "crm.leads": "full",
        "crm.clients": "full",
        "eds.inbox": "read",
        "eds.drafts": "read",
        "eds.projects": "full",
        "eds.payments": "full",
        "eds.visa.finance": "full",
        "eds.memo.create": "full",
        "erp.calc": "full",
        "erp.calc.goods": "full",
        "erp.calc.services": "full",
        "erp.stock": "full",
        "chats.internal": "full",
        "chats.external": "full",
    },
    "LAWYER": {
        "dashboard.queue": "full",
        "crm.clients": "read",
        "eds.inbox": "read",
        "eds.projects": "full",
        "eds.visa.legal": "full",
        "eds.memo.create": "full",
        "chats.internal": "full",
    },
}

# Поля с ограничением, которые видит системная роль или шаблон.
ROLE_RESTRICTED_FIELDS: Final[dict[str, tuple[str, ...]]] = {
    "ADMIN": (),
    "DIRECTOR": (
        "cost_margin",
        "supplier_prices",
    ),
    "MANAGER": (),
    "SUPPLY": (
        "cost_margin",
        "supplier_prices",
    ),
    "ENGINEER": (),
    "ACCOUNTANT": ("totals_only",),
    "REGISTRAR": (),
    "MANAGER_ALL": (
        "cost_margin",
        "supplier_prices",
    ),
    "LAWYER": ("totals_only",),
}

# Роли версии 1 (порядок — прежние шесть); признак базовой роли они не задают (D1-8).
CRM_BASE_ROLE_BY_CODE: Final[dict[str, str]] = {
    "MANAGER": "manager",
    "DIRECTOR": "viewer",
    "SUPPLY": "viewer",
    "ENGINEER": "viewer",
    "ACCOUNTANT": "manager",
    "ADMIN": "admin",
}

# Признак базовой роли CRM по матрице роли: одно условие `раздел:уровень` (D1-8).
CRM_BASE_ROLE_BY_ACCESS: Final[dict[str, tuple[str, ...]]] = {
    "admin": ("admin:full",),
    "manager": ("crm.leads:full",),
}
