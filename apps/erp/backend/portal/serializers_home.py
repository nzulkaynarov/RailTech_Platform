"""Сериализаторы главной кабинета (`Home` в `erp-portal.yaml`, CAB-HOME-1)."""

from rest_framework import serializers


class HomeActionSerializer(serializers.Serializer):
    kind = serializers.CharField()
    id = serializers.IntegerField(allow_null=True)
    number = serializers.CharField(allow_null=True)
    subject = serializers.CharField(allow_null=True)
    lines_count = serializers.IntegerField(allow_null=True)
    amount = serializers.DictField(allow_null=True)
    quantity = serializers.CharField(allow_null=True)
    unit = serializers.CharField(allow_null=True)
    due_date = serializers.DateField(allow_null=True)
    deal_id = serializers.IntegerField(allow_null=True)
    count = serializers.IntegerField(allow_null=True)


class HomeWorkSerializer(serializers.Serializer):
    kind = serializers.CharField()
    id = serializers.IntegerField()
    number = serializers.CharField()
    subject = serializers.CharField(allow_null=True)
    step = serializers.CharField()
    next_date = serializers.DateField(allow_null=True)


class HomeContactSerializer(serializers.Serializer):
    name = serializers.CharField()
    phone = serializers.CharField(allow_null=True)


class HomeSerializer(serializers.Serializer):
    can_act = serializers.BooleanField()
    actions = HomeActionSerializer(many=True)
    in_progress = HomeWorkSerializer(many=True)
    contact = HomeContactSerializer(allow_null=True)
