"""Каталог версии 2 дословно — независимый от YAML эталон для тестов (не генерируется).

Колонки — роли каталога: две системные (ADMIN, DIRECTOR) и шаблоны (MANAGER, SUPPLY, ENGINEER,
ACCOUNTANT; с P8 — роли пилота REGISTRAR и MANAGER_ALL; с ADR-0025 — LAWYER); F — full, R — read,
H — скрыто. Менять вместе с `platform-rbac.yaml`: тесты падают, пока файл и эталон расходятся.
Роли в Платформе — данные; эти восемь — только предустановки (ADR-0012).
"""

from typing import Final

ROLES: Final = (
    "ADMIN",
    "DIRECTOR",
    "MANAGER",
    "SUPPLY",
    "ENGINEER",
    "ACCOUNTANT",
    "REGISTRAR",
    "MANAGER_ALL",
    "LAWYER",
)
SYSTEM: Final = ("ADMIN", "DIRECTOR")
LEVELS: Final = {"F": "full", "R": "read", "H": "hidden"}
RANK: Final = {"hidden": 0, "read": 1, "full": 2}

MATRIX: Final[dict[str, str]] = {
    "dashboard.queue": "FFFFFFFFF",
    "dashboard.summary": "HFHHHRHHH",
    # D17G-1: делопроизводитель — лиды только чтение + разбор и передача (`crm.leads.triage`).
    "crm.leads": "HRFHHHRFH",
    "crm.leads.triage": "HHHHHHFHH",
    # RESP-1: «Чужие лиды» — директор по умолчанию, остальным выдаёт администратор.
    "crm.leads.override": "HFHHHHHHH",
    # 0.3 (FR-10): вся очередь «Почты» без действий — директор.
    "crm.mail": "HRHHHHHHH",
    # 0.3 (FR-13): снабженец видит в «Контрагентах» только партнёров — `crm.clients` у него нет.
    "crm.clients": "HFFHRRRFR",
    "eds.inbox": "HFRHHRRRR",
    # P8: регистрация входящих отдельно от резолюции — директор (системная) и делопроизводитель.
    "eds.inbox.register": "HFHHHHFHH",
    "eds.drafts": "HFRHHHHRH",
    "eds.projects": "HFFRRFRFF",
    "eds.payments": "HRRHHFHFH",
    "eds.memo.create": "FFFFFFFFF",
    "eds.memo.approve": "HFHHHHHHH",
    # SIGN-2: реестр полномочий подписи ведёт администратор (ADR-0024 п. 1).
    "eds.signing.manage": "FHHHHHHHH",
    # ADR-0025: визы перед подписью — бухгалтер и менеджер-универсал (финансы), юрист (договор).
    "eds.visa.finance": "HHHHHFHFH",
    "eds.visa.legal": "HHHHHHHHF",
    # 0.3 (FR-7): менеджер ведёт расчёт и КП.
    "erp.calc": "HFFFFRHFH",
    "erp.calc.goods": "HFHFHHHFH",
    "erp.calc.services": "HFHHFHHFH",
    "erp.stock": "HFRFFRHFH",
    "chats.internal": "FFFFFFFFF",
    "chats.external": "HRFHHFRFH",
    "admin": "FRHHHHHHH",
    # ЕВ-2а: страницы фундамента Настроек (каналы, ИИ, выгрузки) — только администратор.
    "admin.system": "FHHHHHHHH",
    "company.settings": "FFHHHHHHH",
}

MODULE_OF: Final[dict[str, str]] = {
    key: "admin" if key == "company.settings" else key.split(".")[0] for key in MATRIX
}

# Поля с ограничением, которые видит роль.
FIELDS: Final[dict[str, tuple[str, ...]]] = {
    "ADMIN": (),
    "DIRECTOR": ("cost_margin", "supplier_prices"),
    "MANAGER": (),
    "SUPPLY": ("cost_margin", "supplier_prices"),
    "ENGINEER": (),
    "ACCOUNTANT": ("totals_only",),
    "REGISTRAR": (),
    "MANAGER_ALL": ("cost_margin", "supplier_prices"),
    "LAWYER": ("totals_only",),
}


def level(role: str, key: str) -> str:
    return LEVELS[MATRIX[key][ROLES.index(role)]]


def union(roles: list[str], key: str) -> str:
    best = "hidden"
    for role in roles:
        if RANK[level(role, key)] > RANK[best]:
            best = level(role, key)
    return best


def access_of(role: str) -> dict[str, str]:
    return {key: level(role, key) for key in MATRIX if level(role, key) != "hidden"}
