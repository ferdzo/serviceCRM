from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from PIL import Image, UnidentifiedImageError
from datatableview.views import DatatableView
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Count, F, Q
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import generic
from django.views.decorators.http import require_POST
from django_filters.views import FilterView
from django_tables2.views import SingleTableMixin

from .filter import DoneFilter, InsertFilter
from .forms import CloseForm, InputForm, TodoForm
from .models import Insert, StatusDuration, TicketAttachment, TicketLog, Todo
from .tables import DoneInsertTable, InsertTable
from .utils import normalize_phone, parse_payment_amount

ALLOWED_IMAGE_FORMATS = {'JPEG', 'PNG', 'GIF', 'WEBP'}
MAX_ATTACHMENT_SIZE = 10 * 1024 * 1024  # 10 MB


class InsertListView(LoginRequiredMixin, SingleTableMixin, FilterView):
    model = Insert
    table_class = InsertTable
    template_name = 'serviceCRM/list.html'
    filterset_class = InsertFilter

    def get_queryset(self):
        return Insert.objects.filter(done=False).order_by('-date', '-id')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        today = timezone.localdate()
        context['stats_active'] = Insert.objects.filter(done=False).count()
        context['stats_today_closed'] = Insert.objects.filter(done=True, date_close=today).count()
        context['stats_ready'] = Insert.objects.filter(status='READY', done=False).count()
        filter_params = ('start_date', 'end_date', 'status', 'device_type', 'search')
        context['has_filters'] = any(self.request.GET.get(p, '').strip() for p in filter_params)
        return context


class InsertNew(generic.View):
    model = Insert
    template_name = "serviceCRM/form.html"

    @login_required
    def insert(request):
        if request.method == 'POST':
            form = InputForm(request.POST)
            if form.is_valid():
                ticket = form.save()
                TicketLog.objects.create(ticket=ticket, action="Креирано", details="Налогот е креиран во системот.")
                StatusDuration.objects.create(ticket=ticket, status=ticket.status)
                messages.success(request, f'Налогот #{ticket.id} е успешно креиран.')
                return HttpResponseRedirect(reverse('nalog', kwargs={'ticket_id': ticket.ticket_id}))
        else:
            initial = {'date': timezone.localdate()}
            name = request.GET.get('name', '').strip()
            phone = request.GET.get('phone', '').strip()
            if name:
                initial['name'] = name
            if phone:
                initial['phone'] = phone
            form = InputForm(initial=initial)

        return render(request, InsertNew.template_name, {'form': form})


class Update(LoginRequiredMixin, generic.UpdateView):
    model = Insert
    template_name = "serviceCRM/edit.html"
    fields = ["status", "name", "phone", "device_type", "brand", "description", "note", "repair", "plateno", "done"]
    slug_field = 'ticket_id'
    slug_url_kwarg = 'ticket_id'

    def get_success_url(self):
        return reverse('nalog', kwargs={'ticket_id': self.object.ticket_id})

    def form_valid(self, form):
        old_status = form.initial.get('status')

        # Handle reopening cleanly whether the user unchecked `done` or changed `status`
        if 'done' in form.changed_data and not form.cleaned_data.get('done') and form.instance.status == 'COMPLETED':
            form.instance.status = 'READY'
            form.instance.date_close = None
        elif (
            'status' in form.changed_data
            and form.cleaned_data.get('status') != 'COMPLETED'
            and 'done' not in form.changed_data
        ):
            form.instance.done = False
            form.instance.date_close = None

        response = super().form_valid(form)
        new_status = self.object.status

        if new_status != old_status:
            now = timezone.now()
            StatusDuration.objects.filter(ticket=self.object, exited_at__isnull=True).update(exited_at=now)
            # Re-save closed durations so duration_days is populated
            for duration in StatusDuration.objects.filter(ticket=self.object, exited_at=now):
                duration.save()

            if new_status != 'COMPLETED':
                StatusDuration.objects.create(ticket=self.object, status=new_status)

            TicketLog.objects.create(
                ticket=self.object,
                action="Промена на статус",
                details=f"Статусот е променет во {self.object.get_status_display()}",
            )
        else:
            TicketLog.objects.create(
                ticket=self.object,
                action="Ажурирано",
                details="Деталите за налогот се ажурирани.",
            )

        messages.success(self.request, f'Налогот #{self.object.id} е успешно ажуриран.')
        return response


@login_required
@require_POST
def quick_update_status(request, ticket_id):
    ticket = get_object_or_404(Insert, ticket_id=ticket_id)
    new_status = request.POST.get('status', '').strip()
    valid_statuses = dict(Insert.STATUS_CHOICES)

    if new_status not in valid_statuses:
        messages.error(request, 'Невалиден статус.')
        return redirect('nalog', ticket_id=ticket.ticket_id)

    old_status = ticket.status
    if new_status != old_status:
        ticket.status = new_status
        if new_status == 'COMPLETED':
            ticket.done = True
            if not ticket.date_close:
                ticket.date_close = timezone.localdate()
        else:
            ticket.done = False
            ticket.date_close = None
        ticket.save()

        now = timezone.now()
        for prev in StatusDuration.objects.filter(ticket=ticket, exited_at__isnull=True):
            prev.exited_at = now
            prev.save()

        if new_status != 'COMPLETED':
            StatusDuration.objects.create(ticket=ticket, status=new_status)

        TicketLog.objects.create(
            ticket=ticket,
            action="Промена на статус",
            details=f"Статусот е променет во {ticket.get_status_display()}",
        )
        messages.success(request, f'Статусот е променет во „{ticket.get_status_display()}“.')

    next_url = request.POST.get('next', '')
    if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        return redirect(next_url)
    return redirect('nalog', ticket_id=ticket.ticket_id)


class CloseTicketView(LoginRequiredMixin, generic.UpdateView):
    model = Insert
    form_class = CloseForm
    template_name = "serviceCRM/close_ticket.html"
    slug_field = 'ticket_id'
    slug_url_kwarg = 'ticket_id'

    def get_success_url(self):
        return reverse('nalog', kwargs={'ticket_id': self.object.ticket_id})

    def form_valid(self, form):
        form.instance.done = True
        form.instance.status = 'COMPLETED'
        form.instance.date_close = timezone.localdate()
        response = super().form_valid(form)
        now = timezone.now()
        for current_duration in StatusDuration.objects.filter(ticket=self.object, exited_at__isnull=True):
            current_duration.exited_at = now
            current_duration.save()
        TicketLog.objects.create(ticket=self.object, action="Затворено", details="Налогот и поправката се завршени.")
        messages.success(self.request, f'Налогот #{self.object.id} е успешно затворен.')
        return response


@login_required
def print_label(request, ticket_id):
    ticket = get_object_or_404(Insert, ticket_id=ticket_id)
    return render(request, 'serviceCRM/print_label.html', {'ticket': ticket})


@login_required
def print_receipt(request, ticket_id):
    ticket = get_object_or_404(Insert, ticket_id=ticket_id)
    return render(request, 'serviceCRM/print_receipt.html', {'ticket': ticket})


def Nalog(request, ticket_id):
    data = get_object_or_404(Insert, ticket_id=ticket_id)
    if request.user.is_authenticated:
        context = {
            "data": data,
            "status_choices": Insert.STATUS_CHOICES,
        }
        return render(request, "serviceCRM/nalog.html", context)
    return render(request, 'serviceCRM/public_track_result.html', {'ticket': data})


class Done(LoginRequiredMixin, SingleTableMixin, FilterView):
    model = Insert
    table_class = DoneInsertTable
    template_name = 'serviceCRM/done.html'
    filterset_class = DoneFilter

    def get_queryset(self):
        return Insert.objects.filter(done=True).order_by('-date_close', '-id')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        filter_params = ('start_date', 'end_date', 'device_type', 'search')
        context['has_filters'] = any(self.request.GET.get(p, '').strip() for p in filter_params)
        return context

    @login_required
    def done_by_id(request, ticket_id):
        req = get_object_or_404(Insert, ticket_id=ticket_id)
        return HttpResponse(
            f"Report ID: {ticket_id} \nName: {req.name} \nPhone: {req.phone} \n"
            f"Description: {req.description} \n Note:{req.note} \nDate: {req.date} \n"
            f"Done: {req.done} \nRepair: {req.repair} \n Plateno: {req.plateno} \n"
        )


class Delete(generic.View):
    model = Insert

    @login_required
    @require_POST
    def delete(request, ticket_id):
        req = get_object_or_404(Insert, ticket_id=ticket_id)
        for attachment in req.attachments.all():
            if attachment.image:
                attachment.image.delete(save=False)
        internal_id = req.id
        req.delete()
        messages.success(request, f'Налогот #{internal_id} е избришан.')
        return redirect('dashboard')


class DatatableView(LoginRequiredMixin, DatatableView):
    model = Insert
    template_name = 'serviceCRM/Insert_list.html'


def track_ticket(request):
    if request.method == 'GET' and 'ticket_id' in request.GET:
        raw_id = request.GET.get('ticket_id', '').strip().lstrip('#').strip()
        if raw_id:
            ticket = Insert.objects.filter(ticket_id=raw_id).first()
            if not ticket:
                matches = list(Insert.objects.filter(ticket_id__iexact=raw_id)[:2])
                if len(matches) == 1:
                    ticket = matches[0]
            if ticket:
                return render(request, 'serviceCRM/public_track_result.html', {'ticket': ticket})
        return render(
            request,
            'serviceCRM/public_track_form.html',
            {'error': 'Налогот не е пронајден. Проверете го бројот на налогот.'},
        )

    return render(request, 'serviceCRM/public_track_form.html')


@require_POST
def logout_view(request):
    logout(request)
    return redirect('/')


def home(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    return track_ticket(request)


@login_required
def global_search(request):
    q = request.GET.get('q', '').strip()
    show_all = request.GET.get('all') == '1'

    if not q:
        return render(request, 'serviceCRM/search_results.html', {
            'q': '',
            'tickets': [],
            'customers': [],
        })

    clean_q = q.lstrip('#').strip()

    # Instant direct jump when searching an exact ticket ID or internal #ID
    if not show_all and clean_q:
        exact_matches = list(Insert.objects.filter(ticket_id__iexact=clean_q)[:2])
        if len(exact_matches) == 1:
            return redirect('nalog', ticket_id=exact_matches[0].ticket_id)

        if clean_q.isdigit():
            id_match = Insert.objects.filter(id=int(clean_q)).first()
            if id_match and (q.startswith('#') or not Insert.objects.filter(phone__icontains=clean_q).exists()):
                return redirect('nalog', ticket_id=id_match.ticket_id)

    query = (
        Q(ticket_id__icontains=clean_q) |
        Q(name__icontains=q) |
        Q(phone__icontains=q) |
        Q(brand__icontains=q) |
        Q(description__icontains=q) |
        Q(repair__icontains=q) |
        Q(note__icontains=q)
    )
    if clean_q.isdigit():
        query |= Q(id=int(clean_q))

    digits = normalize_phone(q)
    if len(digits) >= 3:
        matching_phones = [
            phone for phone in Insert.objects.values_list('phone', flat=True).distinct()
            if digits in normalize_phone(phone)
        ]
        if matching_phones:
            query |= Q(phone__in=matching_phones)

    tickets = list(Insert.objects.filter(query).order_by('done', '-date', '-id'))

    # Group matched customers by normalized phone
    grouped = {}
    for ticket in tickets:
        key = normalize_phone(ticket.phone) or ticket.phone.strip().lower() or ticket.name.strip().lower()
        if key not in grouped:
            grouped[key] = {
                'name': ticket.name,
                'phone': ticket.phone,
                'total_tickets': 0,
                'active_tickets': 0,
                'last_date': ticket.date,
                'latest_ticket_id': ticket.ticket_id,
                'latest_internal_id': ticket.id,
            }
        entry = grouped[key]
        entry['total_tickets'] += 1
        if not ticket.done:
            entry['active_tickets'] += 1
        if ticket.date > entry['last_date'] or (
            ticket.date == entry['last_date'] and ticket.id > entry['latest_internal_id']
        ):
            entry['last_date'] = ticket.date
            entry['name'] = ticket.name
            entry['phone'] = ticket.phone
            entry['latest_ticket_id'] = ticket.ticket_id
            entry['latest_internal_id'] = ticket.id

    customers = sorted(grouped.values(), key=lambda c: (c['last_date'], c['latest_internal_id']), reverse=True)

    return render(request, 'serviceCRM/search_results.html', {
        'q': q,
        'tickets': tickets,
        'customers': customers,
    })


@login_required
def customer_list(request):
    q = request.GET.get('q', '').strip()
    clean_q = q.lstrip('#').strip().lower()
    digits_q = normalize_phone(q)

    all_tickets = Insert.objects.all().order_by('-date', '-id')
    grouped = {}

    for ticket in all_tickets:
        key = normalize_phone(ticket.phone) or ticket.phone.strip().lower() or ticket.name.strip().lower()
        if key not in grouped:
            grouped[key] = {
                'name': ticket.name,
                'phone': ticket.phone,
                'normalized_phone': normalize_phone(ticket.phone),
                'total_tickets': 0,
                'active_tickets': 0,
                'completed_tickets': 0,
                'total_revenue': Decimal('0'),
                'last_date': ticket.date,
                'latest_id': ticket.id,
                'latest_ticket_id': ticket.ticket_id,
                'tickets': [],
            }
        entry = grouped[key]
        entry['total_tickets'] += 1
        if ticket.done:
            entry['completed_tickets'] += 1
            amount = parse_payment_amount(ticket.plateno)
            if amount is not None:
                entry['total_revenue'] += amount
        else:
            entry['active_tickets'] += 1
        entry['tickets'].append(ticket)

    customers = []
    for entry in grouped.values():
        if q:
            q_lower = q.lower()
            customer_matches = (
                q_lower in (entry['name'] or '').lower()
                or q_lower in (entry['phone'] or '').lower()
                or (len(digits_q) >= 3 and digits_q in entry['normalized_phone'])
            )
            matched_tickets = [
                t for t in entry['tickets']
                if (
                    clean_q in (t.ticket_id or '').lower()
                    or (clean_q.isdigit() and str(t.id) == clean_q)
                    or q_lower in (t.brand or '').lower()
                    or q_lower in (t.description or '').lower()
                    or q_lower in (t.repair or '').lower()
                )
            ]
            if not customer_matches and not matched_tickets:
                continue
            entry['matched_tickets'] = matched_tickets[:3]
        else:
            entry['matched_tickets'] = []
        customers.append(entry)

    customers.sort(key=lambda c: (c['last_date'], c['latest_id']), reverse=True)

    return render(request, 'serviceCRM/customer_list.html', {
        'customers': customers,
        'q': q,
        'total_customers': len(grouped),
    })


@login_required
def todo_list(request):
    filter_type = request.GET.get('filter', 'active')
    if filter_type not in {'active', 'completed', 'all'}:
        filter_type = 'active'

    if filter_type == 'completed':
        todos = Todo.objects.filter(is_completed=True)
    elif filter_type == 'all':
        todos = Todo.objects.all()
    else:
        todos = Todo.objects.filter(is_completed=False)

    all_todos = Todo.objects.all()
    total = all_todos.count()
    completed = all_todos.filter(is_completed=True).count()
    progress = int((completed / total * 100)) if total > 0 else 0

    form = TodoForm(initial={'scheduled_date': timezone.localdate()})
    if request.method == 'POST':
        form = TodoForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, 'Задачата е успешно додадена.')
            return redirect('todo_list')

    context = {
        'todos': todos,
        'form': form,
        'total': total,
        'completed': completed,
        'progress': progress,
        'filter_type': filter_type,
        'active_count': all_todos.filter(is_completed=False).count(),
    }
    return render(request, 'serviceCRM/todo_list.html', context)


@login_required
def todo_edit(request, pk):
    todo = get_object_or_404(Todo, pk=pk)
    if request.method == 'POST':
        form = TodoForm(request.POST, instance=todo)
        if form.is_valid():
            form.save()
            messages.success(request, 'Задачата е ажурирана.')
            return redirect('todo_list')
    else:
        form = TodoForm(instance=todo)

    context = {
        'form': form,
        'todo': todo,
        'is_edit': True,
    }
    return render(request, 'serviceCRM/todo_edit.html', context)


def _redirect_todo_list(request):
    filter_type = request.POST.get('filter', 'active')
    if filter_type not in {'active', 'completed', 'all'}:
        filter_type = 'active'
    return redirect(f"{reverse('todo_list')}?filter={filter_type}")


@login_required
@require_POST
def todo_toggle(request, pk):
    todo = get_object_or_404(Todo, pk=pk)
    todo.is_completed = not todo.is_completed
    todo.save()
    return _redirect_todo_list(request)


@login_required
@require_POST
def todo_delete(request, pk):
    todo = get_object_or_404(Todo, pk=pk)
    todo.delete()
    messages.success(request, 'Задачата е избришана.')
    return _redirect_todo_list(request)


@login_required
def upload_attachment(request, ticket_id):
    ticket = get_object_or_404(Insert, ticket_id=ticket_id)

    if request.method == 'POST':
        images = request.FILES.getlist('images')
        caption = request.POST.get('caption', '').strip()

        if not images:
            messages.error(request, 'Изберете барем една слика за прикачување.')
            return render(request, 'serviceCRM/upload_attachment.html', {'ticket': ticket})

        saved_count = 0
        errors = []
        for image in images:
            if image.size > MAX_ATTACHMENT_SIZE:
                errors.append(f'{image.name}: датотеката е поголема од 10MB.')
                continue

            try:
                with Image.open(image) as img:
                    img.verify()
                    img_format = img.format
                image.seek(0)
            except (UnidentifiedImageError, OSError):
                errors.append(f'{image.name}: невалидна слика.')
                continue

            if img_format not in ALLOWED_IMAGE_FORMATS:
                errors.append(f'{image.name}: дозволени се само JPEG, PNG, GIF и WEBP слики.')
                continue

            TicketAttachment.objects.create(
                ticket=ticket,
                image=image,
                caption=caption,
                uploaded_by=request.user,
            )
            saved_count += 1

        if saved_count:
            messages.success(request, f'{saved_count} слика(и) успешно прикачени.')
        for error in errors:
            messages.error(request, error)

        if saved_count and not errors:
            return redirect('nalog', ticket_id=ticket_id)
        if not saved_count:
            return render(request, 'serviceCRM/upload_attachment.html', {'ticket': ticket})
        return redirect('nalog', ticket_id=ticket_id)

    return render(request, 'serviceCRM/upload_attachment.html', {'ticket': ticket})


@login_required
@require_POST
def delete_attachment(request, pk):
    attachment = get_object_or_404(TicketAttachment, pk=pk)
    ticket_id = attachment.ticket.ticket_id
    if attachment.image:
        attachment.image.delete(save=False)
    attachment.delete()
    messages.success(request, 'Сликата е избришана.')
    return redirect('nalog', ticket_id=ticket_id)


@login_required
def analytics_dashboard(request):
    today = timezone.localdate()
    week_ago = today - timedelta(days=7)
    month_ago = today - timedelta(days=30)

    total_tickets = Insert.objects.count()
    active_tickets = Insert.objects.filter(done=False).count()
    completed_tickets = Insert.objects.filter(done=True).count()

    device_display = dict(Insert.DEVICE_TYPES)
    status_display = dict(Insert.STATUS_CHOICES)

    tickets_by_device = list(
        Insert.objects.values('device_type').annotate(count=Count('id')).order_by('-count')
    )
    for item in tickets_by_device:
        item['device_type_display'] = device_display.get(item['device_type'], item['device_type'])

    tickets_by_status = list(
        Insert.objects.filter(done=False).values('status').annotate(count=Count('id')).order_by('-count')
    )
    for item in tickets_by_status:
        item['status_display'] = status_display.get(item['status'], item['status'])

    # Safe Python revenue aggregation over free-form `plateno` values
    total_revenue = Decimal('0')
    count_with_payment = 0
    revenue_map = defaultdict(lambda: {'total': Decimal('0'), 'count': 0})

    for device_type, plateno in Insert.objects.filter(done=True).exclude(plateno='').exclude(
        plateno__isnull=True
    ).values_list('device_type', 'plateno'):
        amount = parse_payment_amount(plateno)
        if amount is None:
            continue
        total_revenue += amount
        count_with_payment += 1
        revenue_map[device_type]['total'] += amount
        revenue_map[device_type]['count'] += 1

    revenue_stats = {
        'total_revenue': total_revenue if count_with_payment else None,
        'avg_revenue': (total_revenue / count_with_payment) if count_with_payment else None,
        'count_with_payment': count_with_payment,
    }

    revenue_by_device = [
        {
            'device_type': dt,
            'device_type_display': device_display.get(dt, dt),
            'total': data['total'],
            'avg': data['total'] / data['count'],
            'count': data['count'],
        }
        for dt, data in revenue_map.items()
    ]
    revenue_by_device.sort(key=lambda x: x['total'], reverse=True)

    # Single query for average repair time overall and by device type
    duration_rows = list(
        Insert.objects.filter(
            done=True,
            date_close__isnull=False,
            date_close__gte=F('date'),
        ).values_list('device_type', 'date', 'date_close')
    )
    avg_repair_time = None
    device_durations = defaultdict(list)
    if duration_rows:
        all_days = []
        for device_type, start_date, close_date in duration_rows:
            days = (close_date - start_date).days
            all_days.append(days)
            device_durations[device_type].append(days)
        avg_repair_time = round(sum(all_days) / len(all_days), 1)

    repair_time_by_device = [
        {
            'device_type': device_display.get(dt, dt),
            'avg_days': round(sum(days_list) / len(days_list), 1),
            'count': len(days_list),
        }
        for dt, days_list in device_durations.items()
    ]
    repair_time_by_device.sort(key=lambda x: x['avg_days'], reverse=True)

    recent_tickets = Insert.objects.filter(date__gte=month_ago).order_by('-date', '-id')[:10]
    tickets_this_week = Insert.objects.filter(date__gte=week_ago).count()
    tickets_this_month = Insert.objects.filter(date__gte=month_ago).count()
    completed_this_week = Insert.objects.filter(done=True, date_close__gte=week_ago).count()
    completed_this_month = Insert.objects.filter(done=True, date_close__gte=month_ago).count()

    context = {
        'total_tickets': total_tickets,
        'active_tickets': active_tickets,
        'completed_tickets': completed_tickets,
        'tickets_by_device': tickets_by_device,
        'tickets_by_status': tickets_by_status,
        'revenue_stats': revenue_stats,
        'revenue_by_device': revenue_by_device,
        'avg_repair_time': avg_repair_time,
        'repair_time_by_device': repair_time_by_device,
        'recent_tickets': recent_tickets,
        'tickets_this_week': tickets_this_week,
        'tickets_this_month': tickets_this_month,
        'completed_this_week': completed_this_week,
        'completed_this_month': completed_this_month,
    }
    return render(request, 'serviceCRM/analytics.html', context)


@login_required
def customer_history(request, phone):
    target_digits = normalize_phone(phone)
    if target_digits:
        matching_phones = [
            existing for existing in Insert.objects.values_list('phone', flat=True).distinct()
            if normalize_phone(existing) == target_digits
        ]
        tickets = Insert.objects.filter(phone__in=matching_phones).order_by('-date', '-id')
    else:
        tickets = Insert.objects.filter(phone=phone).order_by('-date', '-id')

    tickets_list = list(tickets)
    customer_name = tickets_list[0].name if tickets_list else ''
    display_phone = tickets_list[0].phone if tickets_list else phone

    total_revenue = Decimal('0')
    repair_days = []
    completed_count = 0
    active_count = 0

    for ticket in tickets_list:
        if ticket.done:
            completed_count += 1
            amount = parse_payment_amount(ticket.plateno)
            if amount is not None:
                total_revenue += amount
            if ticket.date_close and ticket.date_close >= ticket.date:
                repair_days.append((ticket.date_close - ticket.date).days)
        else:
            active_count += 1

    stats = {
        'total_tickets': len(tickets_list),
        'completed_tickets': completed_count,
        'active_tickets': active_count,
        'total_revenue': total_revenue,
        'avg_repair_time': round(sum(repair_days) / len(repair_days), 1) if repair_days else None,
    }

    context = {
        'phone': display_phone,
        'customer_name': customer_name,
        'tickets': tickets_list,
        'stats': stats,
    }
    return render(request, 'serviceCRM/customer_history.html', context)
