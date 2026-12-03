"""Схемы ответов окна проверки импорта (ИМП-2А): только описание для контракта, значения собирает `ai.services.review`."""

from rest_framework import serializers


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


class ReviewRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    position = serializers.IntegerField()
    origin = serializers.ChoiceField(choices=["document", "proposed", "manual"])
    accepted = serializers.BooleanField()
    edited = serializers.ListField(child=serializers.CharField())
    values = serializers.DictField()
    problems = serializers.ListField(
        child=serializers.CharField(),
        help_text="Непройденные проверки кодом: name_missing, price_invalid, sum_mismatch, quantity_invalid",
    )
    match = RowMatchSerializer(allow_null=True)


class ReviewTypeSerializer(serializers.Serializer):
    code = serializers.CharField(allow_null=True)
    proposed = serializers.CharField(allow_null=True)
    confirmed = serializers.CharField(allow_null=True)
    options = serializers.ListField(child=serializers.CharField())


class ReviewHeaderSerializer(serializers.Serializer):
    supplier_company_id = serializers.IntegerField(allow_null=True, required=False)
    supplier_name = serializers.CharField(allow_null=True, required=False, help_text="Название выбранного поставщика")
    valid_from = serializers.DateField(allow_null=True, required=False)
    valid_until = serializers.DateField(allow_null=True, required=False)


class ReviewCountsSerializer(serializers.Serializer):
    rows = serializers.IntegerField()
    proposed = serializers.IntegerField(help_text="Предложения модели, ещё не принятые")
    problems = serializers.IntegerField()
    exists = serializers.IntegerField()
    similar = serializers.IntegerField()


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
    rows = ReviewRowSerializer(many=True)
    counts = ReviewCountsSerializer()
    editable = serializers.BooleanField(help_text="Только «Ждёт проверки»; завершённый и отменённый — для просмотра")
    can_apply = serializers.BooleanField()
    applied_at = serializers.DateTimeField(allow_null=True)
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
