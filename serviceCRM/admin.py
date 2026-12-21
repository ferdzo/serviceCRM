from django.contrib import admin

from .models import Insert, StatusDuration, TicketAttachment, TicketLog, Todo


@admin.register(Insert)
class InsertAdmin(admin.ModelAdmin):
    list_display = ('id', 'ticket_id', 'name', 'phone', 'device_type', 'brand', 'status', 'done', 'date', 'date_close', 'plateno')
    list_filter = ('done', 'status', 'device_type', 'date')
    search_fields = ('ticket_id', 'name', 'phone', 'brand', 'description', 'repair', 'note')
    readonly_fields = ('ticket_id',)
    ordering = ('-date', '-id')


@admin.register(Todo)
class TodoAdmin(admin.ModelAdmin):
    list_display = ('title', 'name', 'phone', 'scheduled_date', 'scheduled_time', 'is_completed', 'created_at')
    list_filter = ('is_completed', 'scheduled_date')
    search_fields = ('title', 'name', 'phone')


@admin.register(TicketLog)
class TicketLogAdmin(admin.ModelAdmin):
    list_display = ('ticket', 'action', 'details', 'timestamp')
    list_filter = ('action', 'timestamp')
    search_fields = ('ticket__ticket_id', 'ticket__name', 'action', 'details')
    readonly_fields = ('timestamp',)


@admin.register(StatusDuration)
class StatusDurationAdmin(admin.ModelAdmin):
    list_display = ('ticket', 'status', 'entered_at', 'exited_at', 'duration_days')
    list_filter = ('status', 'entered_at')
    search_fields = ('ticket__ticket_id', 'ticket__name')
    readonly_fields = ('entered_at',)


@admin.register(TicketAttachment)
class TicketAttachmentAdmin(admin.ModelAdmin):
    list_display = ('ticket', 'caption', 'uploaded_by', 'uploaded_at')
    list_filter = ('uploaded_at',)
    search_fields = ('ticket__ticket_id', 'ticket__name', 'caption')
    readonly_fields = ('uploaded_at',)
