"""Схемы ответов окна проверки импорта (ИМП-2А): только описание для контракта, значения собирает `ai.services.review`."""

from rest_framework import serializers

from crm.serializers.projects import RefusalPersonSerializer


class ProductRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    brand = serializers.CharField()
    mpn = serializers.CharField()


class RowMatchSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=["exists", "new"], help_text="exists — только точная пара «изготовитель + артикул»"
    )
    product = ProductRefSerializer(allow_null=True)
    similar = ProductRefSerializer(many=True, help_text="Похожие по названию: подсказка, не «уже есть»")


class RowUnitSerializer(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()


class ReviewRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    position = serializers.IntegerField()
    origin = serializers.ChoiceField(choices=["document", "proposed", "manual"])
    accepted = serializers.BooleanField()
    edited = serializers.ListField(child=serializers.CharField())
    values = serializers.DictField()
    problems = serializers.ListField(
        child=serializers.CharField(),
        help_text="Непройденные проверки кодом: name_missing, price_invalid, sum_mismatch, quantity_invalid, "
        "unit_unknown (у строки нет кода справочника)",
    )
    match = RowMatchSerializer(allow_null=True)
    unit = RowUnitSerializer(
        allow_null=True, help_text="Единица строки заявки по справочнику; null — единицы нет или её не узнали"
    )


class ReviewTypeSerializer(serializers.Serializer):
    code = serializers.CharField(allow_null=True)
    proposed = serializers.CharField(allow_null=True)
    confirmed = serializers.CharField(allow_null=True)
    options = serializers.ListField(
        child=serializers.CharField(), help_text="Типы, которые спросивший может назвать этому импорту (и текущий)"
    )
    who_can = RefusalPersonSerializer(
        many=True, help_text="Тип не назван и спросивший назвать его не может — кто может; иначе пусто"
    )


class ReviewHeaderSerializer(serializers.Serializer):
    supplier_company_id = serializers.IntegerField(allow_null=True, required=False)
    supplier_name = serializers.CharField(allow_null=True, required=False, help_text="Название выбранного поставщика")
    valid_from = serializers.DateField(allow_null=True, required=False)
    valid_until = serializers.DateField(allow_null=True, required=False)
    company_id = serializers.IntegerField(allow_null=True, required=False, help_text="Заявка: выбранная компания")
    company_name = serializers.CharField(allow_null=True, required=False, help_text="Заявка: название компании")
    contact_id = serializers.IntegerField(allow_null=True, required=False, help_text="Заявка: выбранный человек")
    needed_by = serializers.DateField(allow_null=True, required=False, help_text="Заявка: принятый срок «Нужно к»")
    dictionary_kind = serializers.CharField(
        allow_null=True, required=False, help_text="Справочник: вид, куда пишет импорт"
    )


class RequestCompanySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    inn = serializers.CharField()
    source = serializers.ChoiceField(
        choices=["chosen"], help_text="Компанию выбирает человек, сама она не подставляется"
    )


class RequestCandidateSerializer(serializers.Serializer):
    company_id = serializers.IntegerField()
    name = serializers.CharField()
    inn = serializers.CharField()
    reason = serializers.CharField(
        help_text="Почему кандидат: tax_id, email, name… — пусто, если сопоставитель не назвал"
    )


class RequestContactSerializer(serializers.Serializer):
    id = serializers.IntegerField(allow_null=True, help_text="null — человека ещё нет, он заведётся из подписи письма")
    name = serializers.CharField()
    position = serializers.CharField()
    phone = serializers.CharField()
    email = serializers.CharField()
    source = serializers.ChoiceField(
        required=False, choices=["chosen", "letter_match", "from_letter", "primary"], help_text="Откуда человек"
    )


class RequestLetterPersonSerializer(serializers.Serializer):
    name = serializers.CharField()
    position = serializers.CharField()
    phone = serializers.CharField()
    email = serializers.CharField()


class RequestTargetSerializer(serializers.Serializer):
    company = RequestCompanySerializer(allow_null=True)
    contact = RequestContactSerializer(allow_null=True)
    contact_hint = RequestContactSerializer(
        allow_null=True,
        help_text="Человек компании с тем же именем, что в подписи: подсказка, к заявке сам не привязывается",
    )
    contacts = RequestContactSerializer(many=True, help_text="Люди выбранной компании")
    candidates = RequestCandidateSerializer(
        many=True, help_text="Кандидаты сопоставителя, надёжное совпадение первым; выбор — действие человека"
    )
    units = RowUnitSerializer(many=True, help_text="Единицы справочника для выбора в строке")
    needed_by = serializers.DateField(allow_null=True, help_text="Принятый срок «Нужно к»; в заявку идёт только он")
    needed_by_proposed = serializers.DateField(
        allow_null=True, help_text="Срок, который предложил разбор и человек пока не принял"
    )
    request_date = serializers.DateField(allow_null=True, help_text="Дата документа; заявка датируется ею")
    historical = serializers.BooleanField(help_text="Документ прошлых дат: расчёт и стадия не запускаются")
    from_letter = RequestLetterPersonSerializer(allow_null=True)
    summary = serializers.CharField(help_text="Суть заявки: из письма, иначе наименования строк")


class ReviewCountsSerializer(serializers.Serializer):
    rows = serializers.IntegerField()
    proposed = serializers.IntegerField(help_text="Предложения модели, ещё не принятые")
    problems = serializers.IntegerField()
    exists = serializers.IntegerField()
    similar = serializers.IntegerField()
    accepted = serializers.IntegerField(help_text="Строки, которые попадут в базу: из документа, внесённые и принятые")
    units_missing = serializers.IntegerField(help_text="Заявка: принятые строки без единицы справочника")
    matched = serializers.IntegerField(
        help_text="Прайс: у скольких строк подбор «Похоже»/«уже есть» уже посчитан (фоном); меньше строк — ещё считается"
    )


class DictionaryNameSerializer(serializers.Serializer):
    ru = serializers.CharField()
    uz = serializers.CharField()
    en = serializers.CharField()


class DictionaryKindSerializer(serializers.Serializer):
    kind = serializers.CharField()
    name = DictionaryNameSerializer()


class DictionaryColumnSerializer(serializers.Serializer):
    key = serializers.CharField()
    name = DictionaryNameSerializer(allow_null=True, help_text="Название поля вида; null — общий столбец")


class ReviewDictionarySerializer(serializers.Serializer):
    kind = serializers.CharField(allow_null=True, help_text="Выбранный вид справочника; null — ещё не выбран")
    name = DictionaryNameSerializer(allow_null=True)
    columns = DictionaryColumnSerializer(many=True, help_text="Столбцы файла и окна — из описания вида (одно на вид)")
    kinds = DictionaryKindSerializer(many=True, help_text="Виды справочников ERP, которые загружаются файлом")


class ImportReviewSerializer(serializers.Serializer):
    import_id = serializers.UUIDField()
    number = serializers.CharField()
    state = serializers.ChoiceField(choices=["parsing", "awaiting_review", "unreadable", "applied", "cancelled"])
    reason = serializers.CharField(allow_null=True)
    file_name = serializers.CharField()
    type = ReviewTypeSerializer()
    header = ReviewHeaderSerializer()
    recognized_header = serializers.DictField(
        help_text="Шапка письма или заявки, как её прочитал разбор: кандидаты контрагента с причиной, лицо, номера, даты; "
        "у прайса пусто"
    )
    rows = ReviewRowSerializer(
        many=True, help_text="Страница строк: `offset`, `limit`; итоги по всем строкам — в counts"
    )
    offset = serializers.IntegerField(help_text="С какой строки начинается страница")
    revision = serializers.CharField(help_text="Меняется, когда меняются значения строк или их принятие")
    counts = ReviewCountsSerializer()
    editable = serializers.BooleanField(help_text="Только «Ждёт проверки»; завершённый и отменённый — для просмотра")
    can_apply = serializers.BooleanField()
    applied_at = serializers.DateTimeField(allow_null=True)
    request = RequestTargetSerializer(allow_null=True, help_text="Только у заявки: для кого и что будет создано")
    dictionary = ReviewDictionarySerializer(allow_null=True, help_text="Только у справочника: вид и столбцы")
    result = serializers.DictField(allow_null=True)


class CompareFieldSerializer(serializers.Serializer):
    field = serializers.CharField()
    row = serializers.CharField()
    card = serializers.CharField()
    differs = serializers.BooleanField()


class ImportCompareSerializer(serializers.Serializer):
    product = ProductRefSerializer()
    fields = CompareFieldSerializer(many=True)


class ImportAcceptedSerializer(serializers.Serializer):
    accepted = serializers.IntegerField()


class ImportAppliedSerializer(serializers.Serializer):
    state = serializers.CharField()
    result = serializers.DictField()


class ImportUsageSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["quote_line", "supplier_order_line", "published_card", "card_link"])
    price_id = serializers.IntegerField(required=False)
    model = serializers.CharField(
        required=False, help_text="`card_link`: таблица, где на карточку ссылаются (чужая цена, склад, заявка, …)"
    )
    product_id = serializers.IntegerField()
    count = serializers.IntegerField()


class ImportErrorSerializer(serializers.Serializer):
    detail = serializers.CharField(help_text="Код отказа; `import_in_use` — с перечнем мест в `used`")
    used = ImportUsageSerializer(many=True, required=False)


class FieldEntrySerializer(serializers.Serializer):
    value = serializers.JSONField(allow_null=True)
    previous_value = serializers.JSONField(allow_null=True)
    how = serializers.CharField()
    origin = serializers.DictField()
    author = serializers.DictField()
    approved_by = serializers.CharField(allow_null=True)
    approved_at = serializers.DateTimeField(allow_null=True)
    at = serializers.DateTimeField()


class FieldTrailSerializer(serializers.Serializer):
    field = serializers.CharField()
    current = FieldEntrySerializer()
    history = FieldEntrySerializer(many=True)


class RecordTrailSerializer(serializers.Serializer):
    record = serializers.DictField()
    beginning = serializers.DictField()
    fields = FieldTrailSerializer(many=True)


class PriceTrailSerializer(RecordTrailSerializer):
    supplier_id = serializers.IntegerField()


class ProductProvenanceSerializer(RecordTrailSerializer):
    prices = PriceTrailSerializer(many=True, allow_null=True, help_text="Только тому, кому открыты цены поставщиков")
