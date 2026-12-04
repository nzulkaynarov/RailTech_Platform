"""Роли чтения для тестовых сотрудников: сотрудник без ролей область не читает (ACCESS-0)."""


def viewer_roles(company):
    """Системная роль «Наблюдатель» компании: чтение областей без права действовать."""
    from accounts.services.roles import ensure_default_company_roles

    return [ensure_default_company_roles(company)["VIEWER"]]
