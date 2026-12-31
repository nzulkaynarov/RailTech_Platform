"""Words of the price template per language, and names for directory rows that have none in uz / en."""

SHEETS = {"ru": "Товары", "uz": "Tovarlar", "en": "Products"}
REFERENCE_SHEETS = {"ru": "Справочники (коды)", "uz": "Maʼlumotnomalar (kodlar)", "en": "Reference (codes)"}
REFERENCE_HEADERS = {"ru": ("Тип", "Код", "Название"), "uz": ("Turi", "Kod", "Nomi"), "en": ("Type", "Code", "Name")}
KINDS = {
    "ru": {
        "currency": "Валюта",
        "stock": "Наличие",
        "uom": "Ед. изм.",
        "domain": "Направление",
        "category": "Категория",
    },
    "uz": {
        "currency": "Valyuta",
        "stock": "Mavjudligi",
        "uom": "Ölçov birligi",
        "domain": "Yönaliş",
        "category": "Turkum",
    },
    "en": {
        "currency": "Currency",
        "stock": "Availability",
        "uom": "Unit",
        "domain": "Direction",
        "category": "Category",
    },
}

DOMAIN_NAMES = {
    "uz": {"GENERAL_GOODS": "Umumiy tovarlar", "SERVICES": "Xizmatlar"},
    "en": {"GENERAL_GOODS": "General goods", "SERVICES": "Services"},
}
STOCK_NAMES = {
    "uz": {
        "IN_STOCK": "Omborda bor",
        "ON_ORDER": "Buyurtma asosida",
        "EXPECTED": "Kutilmoqda",
        "OUT_OF_STOCK": "Mavjud emas",
    },
    "en": {"IN_STOCK": "In stock", "ON_ORDER": "On order", "EXPECTED": "Expected", "OUT_OF_STOCK": "Out of stock"},
}
_UNIT_CODES = "H87 SET PR MTR KMT CMT MMT MTK MTQ KGM GRM TNE LTR MLT XPK HUR DAY".split()
UNIT_NAMES = {
    "uz": dict(zip(_UNIT_CODES, "dona tüplam juft m km sm mm m² m³ kg g t l ml qadoq soat sutka".split())),
    "en": dict(zip(_UNIT_CODES, "pcs set pair m km cm mm m² m³ kg g t l ml pack hour day".split())),
}

EXAMPLES = {
    # name, supplier's description, unit, lead time
    "ru": ("Шаровой кран DN50", "Стальной шаровой кран, фланцевый", "шт", "14-21 дн."),
    "uz": ("Şarli kran DN50", "Pölat şarli kran, flanesli", "dona", "14-21 kun"),
    "en": ("Ball valve DN50", "Steel ball valve, flanged", "pcs", "14-21 days"),
}


def directory_name(row, language: str, fallback: dict | None = None) -> str:
    """The row's name in the language; else the built-in translation by code; else the Russian name."""
    if language == "ru":
        return row.name
    own = getattr(row, f"name_{language}", "")
    return own or (fallback or {}).get(language, {}).get(getattr(row, "code", "")) or row.name
