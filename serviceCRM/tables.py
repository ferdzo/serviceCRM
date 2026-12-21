import django_tables2 as tables
from django_tables2 import TemplateColumn

from .models import Insert


class InsertTable(tables.Table):
    ticket_id = TemplateColumn(
        template_code='''
        <a href="{% url 'nalog' ticket_id=record.ticket_id %}" class="font-mono text-indigo-600 hover:text-indigo-900 font-medium">
            #{{ record.id }} <span class="text-xs text-gray-500">({{ record.ticket_id }})</span>
        </a>
        ''',
        verbose_name="Налог",
        order_by=("id",),
    )

    name = TemplateColumn(
        template_code='''
        {% if record.phone %}
        <a href="{% url 'customer_history' phone=record.phone %}" class="text-gray-900 hover:text-indigo-600 font-medium" title="Историја на клиент">
            {{ record.name }}
        </a>
        {% else %}
        <span class="text-gray-900 font-medium">{{ record.name }}</span>
        {% endif %}
        ''',
        verbose_name="Име",
        order_by=("name",),
    )

    phone = TemplateColumn(
        template_code='''
        {% if record.phone %}
        <div class="flex items-center space-x-2">
            <a href="tel:{{ record.phone }}" class="text-blue-600 hover:text-blue-800 inline-flex items-center" title="Повикај">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 5a2 2 0 012-2h3.28a1 1 0 01.948.684l1.498 4.493a1 1 0 01-.502 1.21l-2.257 1.13a11.042 11.042 0 005.516 5.516l1.13-2.257a1 1 0 011.21-.502l4.493 1.498a1 1 0 01.684.949V19a2 2 0 01-2 2h-1C9.716 21 3 14.284 3 6V5z"/>
                </svg>
            </a>
            <a href="{% url 'customer_history' phone=record.phone %}" class="text-gray-900 hover:text-indigo-600" title="Види историја">
                {{ record.phone }}
            </a>
        </div>
        {% else %}
        <span class="text-gray-400">-</span>
        {% endif %}
        ''',
        verbose_name="Телефон",
        orderable=False,
    )

    device_info = TemplateColumn(
        template_code='''
        <div class="text-sm">
            <span class="inline-flex items-center px-2 py-0.5 rounded text-xs font-medium bg-gray-100 text-gray-800">
                {{ record.get_device_type_display }}
            </span>
            {% if record.brand %}
            <span class="text-gray-600 ml-1">{{ record.brand }}</span>
            {% endif %}
        </div>
        ''',
        orderable=False,
        verbose_name="Уред",
    )

    status = TemplateColumn(
        template_code='''
        <span class="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium
            {% if record.status == 'READY' %}bg-green-100 text-green-800
            {% elif record.status == 'COMPLETED' %}bg-emerald-100 text-emerald-800
            {% elif record.status == 'WAITING_PARTS' %}bg-orange-100 text-orange-800
            {% elif record.status == 'DIAGNOSING' %}bg-blue-100 text-blue-800
            {% else %}bg-yellow-100 text-yellow-800{% endif %}">
            {{ record.get_status_display }}
        </span>
        ''',
        verbose_name="Статус",
        order_by=("status",),
    )

    actions = TemplateColumn(
        template_code='''
        <div class="flex flex-wrap gap-2">
            <a class="text-indigo-600 hover:text-indigo-900 text-sm font-medium" href="{% url 'nalog' ticket_id=record.ticket_id %}">Види</a>
            <a class="text-gray-600 hover:text-gray-900 text-sm" href="{% url 'update' ticket_id=record.ticket_id %}">Уреди</a>
            {% if not record.done %}
            <a class="text-green-600 hover:text-green-900 font-medium text-sm" href="{% url 'close_ticket' ticket_id=record.ticket_id %}">Затвори</a>
            {% endif %}
        </div>
        ''',
        verbose_name="Акции",
        orderable=False,
    )

    class Meta:
        model = Insert
        fields = ("ticket_id", "name", "phone", "device_info", "description", "date", "status")
        per_page = 20
        empty_text = "Нема пронајдени налози."


class DoneInsertTable(InsertTable):
    plateno = TemplateColumn(
        template_code='''
        {% if record.plateno %}
            <span class="font-medium text-gray-900">{{ record.plateno }}</span>
        {% else %}
            <span class="text-gray-400">-</span>
        {% endif %}
        ''',
        verbose_name="Наплатено",
        order_by=("plateno",),
    )

    class Meta:
        model = Insert
        fields = ("ticket_id", "name", "phone", "device_info", "description", "date", "date_close", "plateno")
        per_page = 20
        empty_text = "Нема пронајдени завршени налози."
