from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
import tempfile

from PIL import Image
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Insert, StatusDuration, TicketAttachment, TicketLog, Todo
from .utils import normalize_phone, parse_payment_amount


def make_png_bytes():
    buf = BytesIO()
    img = Image.new('RGB', (16, 16), color=(255, 0, 0))
    img.save(buf, format='PNG')
    return buf.getvalue()


class UtilsTests(TestCase):
    def test_normalize_phone(self):
        self.assertEqual(normalize_phone('070-200 200'), '070200200')
        self.assertEqual(normalize_phone('+389 70 200 200'), '38970200200')
        self.assertEqual(normalize_phone(None), '')

    def test_parse_payment_amount(self):
        self.assertEqual(parse_payment_amount('1500'), Decimal('1500'))
        self.assertEqual(parse_payment_amount('1500 МКД'), Decimal('1500'))
        self.assertEqual(parse_payment_amount('1,500.50 ден'), Decimal('1500.50'))
        self.assertIsNone(parse_payment_amount('без наплата'))
        self.assertIsNone(parse_payment_amount(''))
        self.assertIsNone(parse_payment_amount(None))


@override_settings(
    SECURE_SSL_REDIRECT=False,
    SESSION_COOKIE_SECURE=False,
    CSRF_COOKIE_SECURE=False,
)
class CRMTestCase(TestCase):
    pass


class AuthAndPublicTrackingTests(CRMTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='staff', password='secret')
        self.ticket = Insert.objects.create(
            name='Марко Петровски',
            phone='070200200',
            device_type='LAPTOP',
            brand='Dell',
            description='Не се вклучува',
            date=timezone.localdate(),
        )

    def test_staff_views_require_login(self):
        for url in [
            reverse('dashboard'),
            reverse('insert'),
            reverse('done'),
            reverse('todo_list'),
            reverse('analytics'),
            reverse('global_search'),
            reverse('customer_list'),
            reverse('customer_history', kwargs={'phone': self.ticket.phone}),
            reverse('update', kwargs={'ticket_id': self.ticket.ticket_id}),
        ]:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302, f'{url} should redirect unauthenticated users')

    def test_public_tracking_shows_device_not_customer_name(self):
        response = self.client.get(reverse('track_ticket'), {'ticket_id': f'#{self.ticket.ticket_id.lower()}'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Лаптоп')
        self.assertContains(response, 'Dell')
        self.assertNotContains(response, 'Марко Петровски')

    def test_logout_requires_post(self):
        self.client.force_login(self.user)
        get_resp = self.client.get(reverse('logout'))
        self.assertEqual(get_resp.status_code, 405)

        post_resp = self.client.post(reverse('logout'))
        self.assertEqual(post_resp.status_code, 302)
        self.assertFalse(post_resp.wsgi_request.user.is_authenticated)


class TicketLifecycleTests(CRMTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='staff', password='secret')
        self.client.force_login(self.user)
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)

    def test_create_ticket_with_prefill_and_detail(self):
        get_resp = self.client.get(reverse('insert'), {'name': 'Ана Јованова', 'phone': '071111222'})
        self.assertEqual(get_resp.status_code, 200)
        self.assertContains(get_resp, 'Ана Јованова')
        self.assertContains(get_resp, '071111222')

        post_resp = self.client.post(reverse('insert'), {
            'name': 'Ана Јованова',
            'phone': '071111222',
            'device_type': 'PHONE',
            'brand': 'Samsung',
            'date': timezone.localdate().isoformat(),
            'description': 'Скршен екран',
            'note': 'Без полнач',
        })
        ticket = Insert.objects.get(phone='071111222')
        self.assertRedirects(post_resp, reverse('nalog', kwargs={'ticket_id': ticket.ticket_id}))
        self.assertTrue(StatusDuration.objects.filter(ticket=ticket, status='RECEIVED', exited_at__isnull=True).exists())
        self.assertTrue(TicketLog.objects.filter(ticket=ticket, action='Креирано').exists())

    def test_quick_status_update_close_and_reopen(self):
        ticket = Insert.objects.create(
            name='Петар',
            phone='070111222',
            device_type='DESKTOP',
            brand='HP',
            description='Бавен компјутер',
            date=timezone.localdate(),
        )
        StatusDuration.objects.create(ticket=ticket, status='RECEIVED')

        # Quick status change
        resp = self.client.post(reverse('quick_update_status', kwargs={'ticket_id': ticket.ticket_id}), {
            'status': 'WAITING_PARTS',
        })
        self.assertRedirects(resp, reverse('nalog', kwargs={'ticket_id': ticket.ticket_id}))
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, 'WAITING_PARTS')
        self.assertEqual(StatusDuration.objects.filter(ticket=ticket, exited_at__isnull=True).count(), 1)

        # Close ticket
        close_resp = self.client.post(reverse('close_ticket', kwargs={'ticket_id': ticket.ticket_id}), {
            'repair': 'Заменет SSD',
            'plateno': '2500',
        })
        self.assertRedirects(close_resp, reverse('nalog', kwargs={'ticket_id': ticket.ticket_id}))
        ticket.refresh_from_db()
        self.assertTrue(ticket.done)
        self.assertEqual(ticket.status, 'COMPLETED')
        self.assertEqual(ticket.date_close, timezone.localdate())
        self.assertEqual(StatusDuration.objects.filter(ticket=ticket, exited_at__isnull=True).count(), 0)

        # Reopen by changing status in Update view without unchecking done
        update_resp = self.client.post(reverse('update', kwargs={'ticket_id': ticket.ticket_id}), {
            'status': 'READY',
            'name': ticket.name,
            'phone': ticket.phone,
            'device_type': ticket.device_type,
            'brand': ticket.brand,
            'description': ticket.description,
            'note': ticket.note or '',
            'repair': ticket.repair or '',
            'plateno': ticket.plateno or '',
            'done': 'on',
        })
        self.assertRedirects(update_resp, reverse('nalog', kwargs={'ticket_id': ticket.ticket_id}))
        ticket.refresh_from_db()
        self.assertFalse(ticket.done)
        self.assertEqual(ticket.status, 'READY')
        self.assertIsNone(ticket.date_close)

    def test_delete_ticket_requires_post_and_cleans_attachments(self):
        with override_settings(MEDIA_ROOT=self.tmp_dir.name):
            ticket = Insert.objects.create(
                name='Тест',
                phone='070333444',
                device_type='LAPTOP',
                description='Тест опис',
                date=timezone.localdate(),
            )
            att = TicketAttachment.objects.create(
                ticket=ticket,
                image=SimpleUploadedFile('photo.png', make_png_bytes(), content_type='image/png'),
                uploaded_by=self.user,
            )
            file_path = Path(att.image.path)
            self.assertTrue(file_path.exists())

            get_resp = self.client.get(reverse('delete', kwargs={'ticket_id': ticket.ticket_id}))
            self.assertEqual(get_resp.status_code, 405)
            self.assertTrue(Insert.objects.filter(pk=ticket.pk).exists())

            post_resp = self.client.post(reverse('delete', kwargs={'ticket_id': ticket.ticket_id}))
            self.assertRedirects(post_resp, reverse('dashboard'))
            self.assertFalse(Insert.objects.filter(pk=ticket.pk).exists())
            self.assertFalse(file_path.exists())

    def test_dashboard_and_done_filters(self):
        Insert.objects.create(
            name='Активен',
            phone='070999888',
            device_type='MONITOR',
            brand='LG',
            description='Нема слика',
            status='READY',
            date=timezone.localdate(),
        )
        Insert.objects.create(
            name='Завршен',
            phone='070777666',
            device_type='PRINTER',
            brand='Canon',
            description='Заглавена хартија',
            done=True,
            date=timezone.localdate() - timedelta(days=2),
            date_close=timezone.localdate(),
            plateno='900',
        )
        resp = self.client.get(reverse('dashboard'), {'status': 'READY', 'device_type': 'MONITOR'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'LG')
        self.assertNotContains(resp, 'Canon')

        done_resp = self.client.get(reverse('done'), {'search': 'Canon'})
        self.assertEqual(done_resp.status_code, 200)
        self.assertContains(done_resp, 'Canon')
        self.assertContains(done_resp, '900')


class SearchAndCustomersTests(CRMTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='staff', password='secret')
        self.client.force_login(self.user)
        today = timezone.localdate()
        self.t1 = Insert.objects.create(
            name='Иван Илиев',
            phone='070-200-200',
            device_type='LAPTOP',
            brand='Lenovo',
            description='Тастатура',
            date=today - timedelta(days=5),
            date_close=today - timedelta(days=2),
            done=True,
            plateno='1500 МКД',
        )
        self.t2 = Insert.objects.create(
            name='Иван Илиев',
            phone='070200200',
            device_type='PHONE',
            brand='Apple',
            description='Батерија',
            date=today,
            done=False,
        )

    def test_global_search_direct_jump_by_ticket_id_and_hash_id(self):
        resp_code = self.client.get(reverse('global_search'), {'q': self.t1.ticket_id})
        self.assertRedirects(resp_code, reverse('nalog', kwargs={'ticket_id': self.t1.ticket_id}))

        resp_id = self.client.get(reverse('global_search'), {'q': f'#{self.t2.id}'})
        self.assertRedirects(resp_id, reverse('nalog', kwargs={'ticket_id': self.t2.ticket_id}))

    def test_global_search_by_name_and_phone_digits(self):
        resp = self.client.get(reverse('global_search'), {'q': 'Иван'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Lenovo')
        self.assertContains(resp, 'Apple')

        resp_phone = self.client.get(reverse('global_search'), {'q': '070200200'})
        self.assertEqual(resp_phone.status_code, 200)
        self.assertContains(resp_phone, 'Иван Илиев')

    def test_customer_directory_finds_person_by_ticket_id(self):
        resp = self.client.get(reverse('customer_list'), {'q': self.t1.ticket_id})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Иван Илиев')
        self.assertContains(resp, self.t1.ticket_id)

    def test_customer_history_normalizes_phone_and_parses_revenue(self):
        resp = self.client.get(reverse('customer_history', kwargs={'phone': '070200200'}))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['stats']['total_tickets'], 2)
        self.assertEqual(resp.context['stats']['completed_tickets'], 1)
        self.assertEqual(resp.context['stats']['total_revenue'], Decimal('1500'))
        self.assertEqual(resp.context['stats']['avg_repair_time'], 3.0)

    def test_phone_with_slash_renders_across_views(self):
        ticket = Insert.objects.create(
            name='Два Броја',
            phone='071223693/076924432',
            device_type='LAPTOP',
            brand='Asus',
            description='Тест со два броја',
            date=timezone.localdate(),
        )
        history_url = reverse('customer_history', kwargs={'phone': ticket.phone})
        for url in [
            reverse('dashboard'),
            reverse('customer_list'),
            f"{reverse('global_search')}?q=071223693",
            reverse('nalog', kwargs={'ticket_id': ticket.ticket_id}),
            history_url,
        ]:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, f'Failed on {url}')


class MediaAndAttachmentSecurityTests(CRMTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='staff', password='secret')
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.ticket = Insert.objects.create(
            name='Слика Тест',
            phone='070555666',
            device_type='PHONE',
            description='Екран',
            date=timezone.localdate(),
        )

    def test_media_requires_auth_and_blocks_traversal(self):
        with override_settings(MEDIA_ROOT=self.tmp_dir.name):
            media_file = Path(self.tmp_dir.name) / 'sample.png'
            media_file.write_bytes(make_png_bytes())

            # Sibling prefix directory outside MEDIA_ROOT
            sibling = Path(self.tmp_dir.name + '_other')
            sibling.mkdir(exist_ok=True)
            self.addCleanup(lambda: (sibling / 'secret.txt').unlink(missing_ok=True) or sibling.rmdir())
            (sibling / 'secret.txt').write_text('secret')

            # Unauthenticated denied
            anon_resp = self.client.get('/media/sample.png')
            self.assertEqual(anon_resp.status_code, 403)

            # Authenticated allowed for valid file
            self.client.force_login(self.user)
            ok_resp = self.client.get('/media/sample.png')
            self.assertEqual(ok_resp.status_code, 200)
            ok_resp.close()

            # Traversal blocked
            trav_resp = self.client.get('/media/../' + sibling.name + '/secret.txt')
            self.assertEqual(trav_resp.status_code, 404)

    def test_upload_validation_and_post_only_delete(self):
        self.client.force_login(self.user)
        with override_settings(MEDIA_ROOT=self.tmp_dir.name):
            bad_file = SimpleUploadedFile('evil.svg', b'<svg></svg>', content_type='image/svg+xml')
            bad_resp = self.client.post(reverse('upload_attachment', kwargs={'ticket_id': self.ticket.ticket_id}), {
                'images': bad_file,
                'caption': 'bad',
            })
            self.assertEqual(bad_resp.status_code, 200)
            self.assertEqual(TicketAttachment.objects.count(), 0)

            good_file = SimpleUploadedFile('good.png', make_png_bytes(), content_type='image/png')
            good_resp = self.client.post(reverse('upload_attachment', kwargs={'ticket_id': self.ticket.ticket_id}), {
                'images': good_file,
                'caption': 'ok',
            })
            self.assertRedirects(good_resp, reverse('nalog', kwargs={'ticket_id': self.ticket.ticket_id}))
            att = TicketAttachment.objects.get()
            att_path = Path(att.image.path)
            self.assertTrue(att_path.exists())

            # GET delete rejected
            self.assertEqual(self.client.get(reverse('delete_attachment', kwargs={'pk': att.pk})).status_code, 405)
            self.assertTrue(att_path.exists())

            # POST delete removes DB row and disk file
            del_resp = self.client.post(reverse('delete_attachment', kwargs={'pk': att.pk}))
            self.assertRedirects(del_resp, reverse('nalog', kwargs={'ticket_id': self.ticket.ticket_id}))
            self.assertEqual(TicketAttachment.objects.count(), 0)
            self.assertFalse(att_path.exists())


class TodoAndAnalyticsTests(CRMTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='staff', password='secret')
        self.client.force_login(self.user)

    def test_todo_toggle_and_delete_require_post(self):
        todo = Todo.objects.create(title='Јави се на клиент')

        self.assertEqual(self.client.get(reverse('todo_toggle', kwargs={'pk': todo.pk})).status_code, 405)
        self.assertEqual(self.client.get(reverse('todo_delete', kwargs={'pk': todo.pk})).status_code, 405)

        toggle_resp = self.client.post(reverse('todo_toggle', kwargs={'pk': todo.pk}), {'filter': 'all'})
        self.assertRedirects(toggle_resp, f"{reverse('todo_list')}?filter=all")
        todo.refresh_from_db()
        self.assertTrue(todo.is_completed)

        del_resp = self.client.post(reverse('todo_delete', kwargs={'pk': todo.pk}), {'filter': 'all'})
        self.assertRedirects(del_resp, f"{reverse('todo_list')}?filter=all")
        self.assertFalse(Todo.objects.filter(pk=todo.pk).exists())

    def test_analytics_handles_mixed_plateno_and_shows_statuses(self):
        today = timezone.localdate()
        Insert.objects.create(
            name='Клиент 1',
            phone='070111111',
            device_type='LAPTOP',
            description='Опис 1',
            date=today - timedelta(days=4),
            date_close=today,
            done=True,
            plateno='1500 МКД',
        )
        Insert.objects.create(
            name='Клиент 2',
            phone='070222222',
            device_type='PHONE',
            description='Опис 2',
            date=today,
            done=True,
            plateno='гратис',
        )
        Insert.objects.create(
            name='Клиент 3',
            phone='070333333',
            device_type='TABLET',
            description='Опис 3',
            date=today,
            status='WAITING_PARTS',
            done=False,
        )

        resp = self.client.get(reverse('analytics'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['revenue_stats']['total_revenue'], Decimal('1500'))
        self.assertEqual(resp.context['revenue_stats']['count_with_payment'], 1)
        self.assertContains(resp, 'Чека делови')
        self.assertContains(resp, '1500 ден')


class StaticFilesTests(CRMTestCase):
    def test_admin_css_served_with_css_mime_type(self):
        resp = self.client.get('/static/admin/css/base.css')
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp['Content-Type'].startswith('text/css'), resp['Content-Type'])
        resp.close()


class SecurityAndRegressionTests(CRMTestCase):
    def test_done_detail_requires_login_and_returns_plain_text(self):
        ticket = Insert.objects.create(
            name='<script>alert(1)</script>',
            phone='070444555',
            device_type='LAPTOP',
            description='XSS тест',
            date=timezone.localdate(),
            done=True,
        )
        url = reverse('done_detail', kwargs={'ticket_id': ticket.ticket_id})
        anon_resp = self.client.get(url)
        self.assertEqual(anon_resp.status_code, 302)

        user = get_user_model().objects.create_user(username='staff_xss', password='secret')
        self.client.force_login(user)
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'text/plain; charset=utf-8')
        self.assertContains(resp, '<script>alert(1)</script>')

    def test_close_ticket_accepts_formatted_plateno_over_10_chars(self):
        user = get_user_model().objects.create_user(username='staff_pay', password='secret')
        self.client.force_login(user)
        ticket = Insert.objects.create(
            name='Плаќање Тест',
            phone='070666777',
            device_type='PHONE',
            description='Дисплеј',
            date=timezone.localdate(),
        )
        resp = self.client.post(reverse('close_ticket', kwargs={'ticket_id': ticket.ticket_id}), {
            'repair': 'Замена на екран',
            'plateno': '1,500.50 ден',
        })
        self.assertRedirects(resp, reverse('nalog', kwargs={'ticket_id': ticket.ticket_id}))
        ticket.refresh_from_db()
        self.assertEqual(ticket.plateno, '1,500.50 ден')
        self.assertEqual(parse_payment_amount(ticket.plateno), Decimal('1500.50'))


class ProductionSecuritySettingsTests(TestCase):
    def test_production_defaults_when_debug_false(self):
        self.assertFalse(settings.DEBUG)
        self.assertTrue(settings.SECURE_SSL_REDIRECT)
        self.assertTrue(settings.SESSION_COOKIE_SECURE)
        self.assertTrue(settings.CSRF_COOKIE_SECURE)
        self.assertGreaterEqual(settings.SECURE_HSTS_SECONDS, 31536000)
        self.assertNotEqual(settings.ALLOWED_HOSTS, ['*'])
