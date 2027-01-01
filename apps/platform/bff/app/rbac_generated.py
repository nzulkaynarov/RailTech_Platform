"""Каталог возможностей Платформы. ГЕНЕРИРУЕТСЯ — не править руками (ADR-0012).

Источник: packages/contracts/platform-rbac.yaml (version 2).
Пересоздание: `make -C apps/platform rbac`; `tests/test_rbac_generated.py` и
`make check-platform` сверяют файл с контрактом. Логика доступа — `app/rbac.py`.
Роли — данные CRM: здесь только каталог, системные роли и шаблоны.
"""

from typing import Final, Literal, TypedDict

ModuleCode = Literal["dashboard", "crm", "eds", "erp", "chats", "admin"]
Level = Literal["full", "read"]
RestrictedField = Literal["cost_margin", "supplier_prices", "totals_only", "catalog_own_only"]


class CatalogRole(TypedDict):
    """Роль каталога: название (ru/uz/en), матрица и поля с ограничением."""

    name: dict[str, str]
    access: dict[str, Level]
    restricted_fields: tuple[RestrictedField, ...]


# Модули рейла в порядке показа.
MODULES: Final[tuple[ModuleCode, ...]] = (
    "dashboard",
    "crm",
    "eds",
    "erp",
    "chats",
    "admin",
)

# Раздел каталога -> модуль (порядок — как в контракте).
RESOURCE_MODULE: Final[dict[str, ModuleCode]] = {
    "dashboard.queue": "dashboard",
    "dashboard.summary": "dashboard",
    "crm.leads": "crm",
    "crm.leads.triage": "crm",
    "crm.leads.override": "crm",
    "crm.mail": "crm",
    "crm.clients": "crm",
    "eds.inbox": "eds",
    "eds.inbox.register": "eds",
    "eds.drafts": "eds",
    "eds.projects": "eds",
    "eds.payments": "eds",
    "eds.memo.create": "eds",
    "eds.memo.approve": "eds",
    "eds.signing.manage": "eds",
    "eds.visa.finance": "eds",
    "eds.visa.legal": "eds",
    "erp.calc": "erp",
    "erp.calc.goods": "erp",
    "erp.calc.services": "erp",
    "erp.stock": "erp",
    "chats.internal": "chats",
    "chats.external": "chats",
    "admin": "admin",
    "admin.system": "admin",
    "company.settings": "admin",
}

# Допустимые уровни раздела (скрыто — раздела нет в матрице роли).
RESOURCE_LEVELS: Final[dict[str, tuple[Level, ...]]] = {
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

# Бэкенды, права в которых даёт раздел (по `backend` каталога).
RESOURCE_BACKENDS: Final[dict[str, tuple[str, ...]]] = {
    "dashboard.queue": (),
    "dashboard.summary": (
        "crm",
        "erp",
    ),
    "crm.leads": (
        "crm",
        "erp",
    ),
    "crm.leads.triage": (
        "crm",
        "erp",
    ),
    "crm.leads.override": (
        "crm",
        "erp",
    ),
    "crm.mail": ("crm",),
    "crm.clients": (
        "crm",
        "erp",
    ),
    "eds.inbox": ("erp",),
    "eds.inbox.register": ("erp",),
    "eds.drafts": ("erp",),
    "eds.projects": ("erp",),
    "eds.payments": (
        "crm",
        "erp",
    ),
    "eds.memo.create": (),
    "eds.memo.approve": (),
    "eds.signing.manage": (),
    "eds.visa.finance": ("erp",),
    "eds.visa.legal": ("erp",),
    "erp.calc": ("erp",),
    "erp.calc.goods": ("erp",),
    "erp.calc.services": ("erp",),
    "erp.stock": ("erp",),
    "chats.internal": (),
    "chats.external": ("crm",),
    "admin": (
        "crm",
        "erp",
    ),
    "admin.system": (),
    "company.settings": (
        "crm",
        "erp",
    ),
}

# Меню: модуль -> пункт -> разделы; пункт виден, если виден любой из них.
MENU: Final[dict[ModuleCode, dict[str, tuple[str, ...]]]] = {
    "dashboard": {
        "queue": ("dashboard.queue",),
        "summary": ("dashboard.summary",),
    },
    "crm": {
        "leads": (
            "crm.leads",
            "crm.leads.triage",
        ),
        "clients": (
            "crm.clients",
            "erp.stock",
        ),
        "kb": ("crm.leads",),
    },
    "eds": {
        "documents": (
            "eds.inbox",
            "eds.inbox.register",
            "eds.drafts",
            "eds.projects",
            "eds.payments",
            "eds.memo.create",
            "eds.memo.approve",
        ),
        "inbox": (
            "eds.inbox",
            "eds.inbox.register",
        ),
        "mail": (
            "crm.leads.triage",
            "crm.leads",
            "crm.mail",
        ),
        "imports": (
            "eds.inbox",
            "eds.inbox.register",
            "erp.stock",
            "erp.calc",
            "company.settings",
        ),
        "projects": ("eds.projects",),
        "drafts": ("eds.drafts",),
        "approvals": (
            "eds.memo.approve",
            "eds.memo.create",
        ),
        "payments": ("eds.payments",),
    },
    "erp": {
        "requests": ("erp.calc",),
        "calc": ("erp.calc",),
        "stock": ("erp.stock",),
        "catalog": ("erp.stock",),
        "docs": ("erp.stock",),
    },
    "chats": {
        "all": (
            "chats.internal",
            "chats.external",
        ),
        "contacts": ("chats.internal",),
    },
    "admin": {
        "overview": ("admin",),
        "org": ("admin",),
        "roles": ("admin",),
        "zones": ("admin",),
        "signing": ("eds.signing.manage",),
        "company": ("company.settings",),
        "numbering": ("company.settings",),
        "taxes": ("company.settings",),
        "articles": ("admin",),
        "sales": ("company.settings",),
        "legal": ("company.settings",),
        "timing": ("admin",),
        "dictionaries": (
            "admin",
            "company.settings",
        ),
        "templates": (
            "company.settings",
            "eds.visa.legal",
        ),
        "notifications": ("admin",),
        "telegram": ("admin.system",),
        "mail": ("admin.system",),
        "forms": ("admin.system",),
        "integrations": ("admin.system",),
        "spend": ("admin.system",),
        "audit": ("admin",),
        "exports": ("admin.system",),
    },
}

# Поля с ограничением: роль перечисляет поля, которые она видит.
RESTRICTED_FIELDS: Final[tuple[RestrictedField, ...]] = (
    "cost_margin",
    "supplier_prices",
    "totals_only",
    "catalog_own_only",
)

# Вид работы «Моей очереди» -> (раздел, уровень не ниже).
QUEUE: Final[dict[str, tuple[str, Level]]] = {
    "answer_lead": (
        "crm.leads",
        "full",
    ),
    "take_lead": (
        "crm.leads",
        "full",
    ),
    "triage_lead": (
        "crm.leads.triage",
        "full",
    ),
    "create_request": (
        "crm.clients",
        "full",
    ),
    "service_request": (
        "crm.clients",
        "full",
    ),
    "resolve_letter": (
        "eds.inbox",
        "full",
    ),
    "approve_quote": (
        "eds.drafts",
        "full",
    ),
    "approve_memo": (
        "eds.memo.approve",
        "full",
    ),
    "approve_contract_template": (
        "eds.visa.legal",
        "full",
    ),
    "rework_document": (
        "eds.memo.create",
        "full",
    ),
    "problem_project": (
        "eds.projects",
        "read",
    ),
    "calc_task": (
        "erp.calc",
        "full",
    ),
    "supplier_overdue": (
        "erp.stock",
        "full",
    ),
    "send_supplier_order": (
        "erp.stock",
        "full",
    ),
    "partner_date_change": (
        "erp.stock",
        "full",
    ),
    "receive_goods": (
        "erp.stock",
        "full",
    ),
    "partner_application": (
        "erp.stock",
        "full",
    ),
    "order_shortage": (
        "erp.stock",
        "full",
    ),
    "ship_project": (
        "erp.stock",
        "full",
    ),
    "confirm_payment": (
        "eds.payments",
        "full",
    ),
    "issue_invoice": (
        "eds.payments",
        "full",
    ),
    "issue_contract": (
        "eds.projects",
        "full",
    ),
    "attach_scan": (
        "eds.projects",
        "full",
    ),
    "issue_act": (
        "eds.projects",
        "full",
    ),
    "pay_memo": (
        "eds.payments",
        "full",
    ),
    "overdue_invoice": (
        "eds.payments",
        "full",
    ),
    "ticket": (
        "admin",
        "full",
    ),
    "integration_issue": (
        "admin",
        "full",
    ),
    "instruction": (
        "dashboard.queue",
        "full",
    ),
    "instruction_extension": (
        "eds.inbox",
        "full",
    ),
    "acquaint": (
        "dashboard.queue",
        "full",
    ),
    "inbound_mail": (
        "crm.leads.triage",
        "full",
    ),
    "inbound_mail_mine": (
        "dashboard.queue",
        "full",
    ),
    "register_reply": (
        "eds.inbox.register",
        "full",
    ),
    "sign_document": (
        "dashboard.queue",
        "full",
    ),
}

# Системные роли (неизменны): название, матрица, поля с ограничением.
SYSTEM_ROLES: Final[dict[str, CatalogRole]] = {
    "ADMIN": {
        "name": {
            "ru": "Администратор",
            "uz": "Administrator",
            "en": "Administrator",
        },
        "access": {
            "dashboard.queue": "full",
            "eds.memo.create": "full",
            "eds.signing.manage": "full",
            "chats.internal": "full",
            "admin": "full",
            "admin.system": "full",
            "company.settings": "full",
        },
        "restricted_fields": (),
    },
    "DIRECTOR": {
        "name": {
            "ru": "Директор",
            "uz": "Direktor",
            "en": "Director",
        },
        "access": {
            "dashboard.queue": "full",
            "dashboard.summary": "full",
            "crm.leads": "read",
            "crm.leads.override": "full",
            "crm.mail": "read",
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
            "admin": "read",
            "company.settings": "full",
        },
        "restricted_fields": (
            "cost_margin",
            "supplier_prices",
        ),
    },
}

# Шаблоны ролей: при первом запуске CRM создаёт по ним обычные роли.
TEMPLATES: Final[dict[str, CatalogRole]] = {
    "MANAGER": {
        "name": {
            "ru": "Менеджер",
            "uz": "Menejer",
            "en": "Manager",
        },
        "access": {
            "dashboard.queue": "full",
            "crm.leads": "full",
            "crm.clients": "full",
            "eds.inbox": "read",
            "eds.drafts": "read",
            "eds.projects": "full",
            "eds.payments": "read",
            "eds.memo.create": "full",
            "erp.calc": "full",
            "erp.stock": "read",
            "chats.internal": "full",
            "chats.external": "full",
        },
        "restricted_fields": (),
    },
    "SUPPLY": {
        "name": {
            "ru": "Снабженец",
            "uz": "Taʼminotçi",
            "en": "Supply specialist",
        },
        "access": {
            "dashboard.queue": "full",
            "eds.projects": "read",
            "eds.memo.create": "full",
            "erp.calc": "full",
            "erp.calc.goods": "full",
            "erp.stock": "full",
            "chats.internal": "full",
        },
        "restricted_fields": (
            "cost_margin",
            "supplier_prices",
        ),
    },
    "ENGINEER": {
        "name": {
            "ru": "Гл. инженер",
            "uz": "Boş muhandis",
            "en": "Chief engineer",
        },
        "access": {
            "dashboard.queue": "full",
            "crm.clients": "read",
            "eds.projects": "read",
            "eds.memo.create": "full",
            "erp.calc": "full",
            "erp.calc.services": "full",
            "erp.stock": "full",
            "chats.internal": "full",
        },
        "restricted_fields": (),
    },
    "ACCOUNTANT": {
        "name": {
            "ru": "Бухгалтер",
            "uz": "Buxgalter",
            "en": "Accountant",
        },
        "access": {
            "dashboard.queue": "full",
            "dashboard.summary": "read",
            "crm.clients": "read",
            "eds.inbox": "read",
            "eds.projects": "full",
            "eds.payments": "full",
            "eds.memo.create": "full",
            "eds.visa.finance": "full",
            "erp.calc": "read",
            "erp.stock": "read",
            "chats.internal": "full",
            "chats.external": "full",
        },
        "restricted_fields": ("totals_only",),
    },
    "REGISTRAR": {
        "name": {
            "ru": "Делопроизводитель",
            "uz": "Iş yurituvçi",
            "en": "Office clerk",
        },
        "access": {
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
        "restricted_fields": (),
    },
    "MANAGER_ALL": {
        "name": {
            "ru": "Менеджер-универсал",
            "uz": "Universal menejer",
            "en": "All-round manager",
        },
        "access": {
            "dashboard.queue": "full",
            "crm.leads": "full",
            "crm.clients": "full",
            "eds.inbox": "read",
            "eds.drafts": "read",
            "eds.projects": "full",
            "eds.payments": "full",
            "eds.memo.create": "full",
            "eds.visa.finance": "full",
            "erp.calc": "full",
            "erp.calc.goods": "full",
            "erp.calc.services": "full",
            "erp.stock": "full",
            "chats.internal": "full",
            "chats.external": "full",
        },
        "restricted_fields": (
            "cost_margin",
            "supplier_prices",
        ),
    },
    "LAWYER": {
        "name": {
            "ru": "Юрист",
            "uz": "Yurist",
            "en": "Lawyer",
        },
        "access": {
            "dashboard.queue": "full",
            "crm.clients": "read",
            "eds.inbox": "read",
            "eds.projects": "full",
            "eds.memo.create": "full",
            "eds.visa.legal": "full",
            "chats.internal": "full",
        },
        "restricted_fields": ("totals_only",),
    },
}
