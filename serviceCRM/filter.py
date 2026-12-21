import django_filters as filters
from django import forms
from django.db.models import Q
from django_filters import FilterSet

from .models import Insert
from .utils import normalize_phone


def _apply_ticket_search(queryset, value):
    value = (value or '').strip()
    if not value:
        return queryset

    clean_value = value.lstrip('#').strip()
    query = (
        Q(name__icontains=value) |
        Q(phone__icontains=value) |
        Q(brand__icontains=value) |
        Q(description__icontains=value) |
        Q(note__icontains=value) |
        Q(repair__icontains=value) |
        Q(plateno__icontains=value) |
        Q(ticket_id__icontains=clean_value)
    )
    if clean_value.isdigit():
        query |= Q(id=int(clean_value))

    digits = normalize_phone(value)
    if len(digits) >= 3:
        matching_phones = [
            phone for phone in queryset.values_list('phone', flat=True).distinct()
            if digits in normalize_phone(phone)
        ]
        if matching_phones:
            query |= Q(phone__in=matching_phones)

    return queryset.filter(query)


class InsertFilter(FilterSet):
    start_date = filters.DateFilter(
        field_name="date",
        lookup_expr='gte',
        label='Од датум',
        widget=forms.DateInput(attrs={'type': 'date'}),
    )
    end_date = filters.DateFilter(
        field_name="date",
        lookup_expr='lte',
        label='До датум',
        widget=forms.DateInput(attrs={'type': 'date'}),
    )
    status = filters.ChoiceFilter(
        field_name='status',
        choices=Insert.STATUS_CHOICES,
        label='Статус',
        empty_label='Сите статуси',
    )
    device_type = filters.ChoiceFilter(
        field_name='device_type',
        choices=Insert.DEVICE_TYPES,
        label='Тип уред',
        empty_label='Сите уреди',
    )
    search = filters.CharFilter(
        method='filter_search',
        label='Пребарај (ID, Име, Тел, Бренд, Опис)',
    )

    class Meta:
        model = Insert
        fields = ['search', 'status', 'device_type', 'done']

    def filter_search(self, queryset, name, value):
        return _apply_ticket_search(queryset, value)


class DoneFilter(FilterSet):
    start_date = filters.DateFilter(
        field_name="date_close",
        lookup_expr='gte',
        label='Од датум (Затворено)',
        widget=forms.DateInput(attrs={'type': 'date'}),
    )
    end_date = filters.DateFilter(
        field_name="date_close",
        lookup_expr='lte',
        label='До датум (Затворено)',
        widget=forms.DateInput(attrs={'type': 'date'}),
    )
    device_type = filters.ChoiceFilter(
        field_name='device_type',
        choices=Insert.DEVICE_TYPES,
        label='Тип уред',
        empty_label='Сите уреди',
    )
    search = filters.CharFilter(
        method='filter_search',
        label='Пребарај (ID, Име, Тел, Бренд, Опис)',
    )

    class Meta:
        model = Insert
        fields = ['search', 'device_type']

    def filter_search(self, queryset, name, value):
        return _apply_ticket_search(queryset, value)
