from datetime import timedelta
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.billing import service_mail
from apps.billing.services import account_for
from apps.orgs.models import Membership, Organization
from apps.orgs.services import own_organization
from apps.settings_app import operations
from .models import AccountProtection, ServiceMail
from .privacy import erase_due
from .protection import current_code


@override_settings(EMAIL_READY=True, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class ServiceTests(TestCase):
    password = "example-Test!-121"

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = get_user_model().objects.create_user("test121", "demo121@example.org", self.password)
        self.client.force_login(self.user)

    def manage(self, action, **extra):
        return self.client.post("/conta/dados/", {"action": action, "password": self.password, **extra})

    def test_totp_activation_replay_recovery_and_password_login(self):
        self.assertContains(self.client.get("/conta/?tab=security"), "Configurar aplicativo")
        with patch("apps.users.protection.time.time", return_value=timezone.now().timestamp()) as clock:
            secret = self.manage("setup").context["secret"]
            otp = current_code(secret, int(clock.return_value) // 30)
            codes = self.manage("enable", otp=otp).context["codes"]
            self.assertEqual(len(codes), 8)
            self.client.logout()
            data = {"username": self.user.email, "password": self.password}
            for code in ("", otp):                 # a third wrong code would lock the account (3 tries)
                self.assertEqual(self.client.post("/login/", dict(data, otp=code)).status_code, 200)
            self.assertEqual(self.client.post("/login/", dict(data, otp=codes[0])).status_code, 302)
            self.client.logout()
            for code in ("abcdef", codes[0]):
                self.assertEqual(self.client.post("/login/", dict(data, otp=code)).status_code, 200)
            clock.return_value += 31
            otp = current_code(secret, int(clock.return_value) // 30)
            self.assertEqual(self.client.post("/login/", dict(data, otp=otp)).status_code, 302)
            self.manage("disable", otp=codes[1])
            self.assertFalse(AccountProtection.objects.get(user=self.user).encrypted_secret)

    def test_rate_limit(self):
        self.client.logout()
        for _ in range(3):
            self.client.post("/login/", {"username": self.user.username, "password": "bad"})
        response = self.client.post("/login/", {"username": self.user.username, "password": self.password})
        self.assertContains(response, "Acesso bloqueado")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_personal_download(self):
        self.assertContains(self.client.get("/conta/?tab=privacy"), "Baixar meus dados")
        self.assertEqual(self.manage("personal", password="bad").status_code, 302)
        response = self.manage("personal")
        with ZipFile(BytesIO(b"".join(response.streaming_content))) as archive:
            self.assertIn(self.user.email.encode(), archive.read("perfil.json"))
            self.assertNotIn(b"session_key", archive.read("sessoes.json"))
        self.assertTrue(AuditEvent.objects.filter(action="privacy.export_ready").exists())

    def test_organization_scope(self):
        from apps.accounts.models import Node
        member = self.user.memberships.first()
        self.assertEqual(self.manage("organization", organization=member.organization_id).status_code, 404)
        member.role = Membership.OWNER
        member.save()
        foreign = Organization.objects.create(name="Other", slug="another-121")
        Node.objects.create(name="inside", organization=member.organization)
        Node.objects.create(name="outside", organization=foreign)
        self.assertEqual(self.manage("organization", organization=foreign.pk).status_code, 404)
        response = self.manage("organization", organization=member.organization_id)
        with ZipFile(BytesIO(b"".join(response.streaming_content))) as archive:
            self.assertIn(b"inside", archive.read("nos.json"))
            self.assertNotIn(b"outside", archive.read("nos.json"))
            self.assertNotIn(b"token", archive.read("nos.json"))

    def test_erase_with_grace_cancel_and_last_owner(self):
        self.manage("erase", confirm="EXCLUIR")
        item = AccountProtection.objects.get(user=self.user)
        self.assertGreater(item.erase_after, timezone.now())
        self.manage("cancel")
        item.refresh_from_db()
        self.assertIsNone(item.erase_after)
        own_organization(self.user, "Team")
        self.manage("erase", confirm="EXCLUIR")
        item.refresh_from_db()
        self.assertIsNone(item.erase_after)
        Membership.objects.filter(user=self.user).update(role=Membership.VIEWER)
        self.manage("erase", confirm="EXCLUIR")
        erase_due(self.user.pk)
        self.assertTrue(get_user_model().objects.filter(pk=self.user.pk).exists())
        AccountProtection.objects.filter(pk=item.pk).update(erase_after=timezone.now())
        erase_due(self.user.pk)
        self.assertFalse(get_user_model().objects.filter(pk=self.user.pk).exists())
        self.assertTrue(AuditEvent.objects.filter(action="privacy.erased").exists())

    def test_trial_and_charge_dedup(self):
        first = own_organization(self.user, "First")
        account = account_for(first)
        account.trial_ends_at = timezone.now() + timedelta(hours=25)
        account.save()
        service_mail.trial_notices()
        service_mail.trial_notices()
        for event in ("PAYMENT_CONFIRMED", "PAYMENT_RECEIVED", "PAYMENT_CREDIT_CARD_CAPTURE_REFUSED"):
            service_mail.payment(account, event, {"customer": "cust01", "id": "p1", "value": 17})
        self.assertEqual(ServiceMail.objects.count(), 3)
        service_mail.deliver()
        self.assertEqual(len(mail.outbox), 3)
        second = own_organization(self.user, "Second")
        self.assertLessEqual(account_for(second).trial_ends_at, timezone.now())
        third = Organization.objects.create(name="third", slug="third-121")
        service_mail.payment(account_for(third), "PAYMENT_CREATED", {"customer": "cust01", "id": "p2"})
        self.assertLessEqual(account_for(third).trial_ends_at, timezone.now())

    def test_health_and_telegram_edges(self):
        self.assertEqual(self.client.get("/health/panel/").status_code, 200)
        self.assertEqual(self.client.get("/health/worker/").status_code, 503)
        self.assertEqual(self.client.get("/health/agents/").status_code, 200)
        with patch.dict("os.environ", SERVICE_TELEGRAM_CHAT_ID="test"), patch(
            "apps.telegram.services.bot_api.send_message", return_value={"ok": True}
        ) as notify, patch.object(operations, "offline_nodes") as offline, self.settings(SITE_URL="", HUB_PUBLIC_URL=""):
            for value in [True, True, True, False, False]:
                offline.return_value.exists.return_value = value
                operations.check_monitors()
            self.assertEqual(notify.call_count, 2)

    def test_worker_once(self):
        from django.core.management import call_command
        with patch.object(operations, "check_monitors"), patch("apps.settings_app.maintenance.tick"):
            call_command("service_cycle")
        self.assertEqual(self.client.get("/health/worker/").status_code, 200)


    def test_policy_staff_only_and_configured_signup_rate(self):
        from django.urls import reverse
        rules = dict(operations.policy(), signup_limit=1, grace_days=8)
        url = "/settings/servico/"
        self.assertEqual(self.client.post(url, rules).status_code, 404)
        admin = get_user_model().objects.create_superuser("ops121", "ops@example.org", self.password)
        self.client.force_login(admin)
        self.assertEqual(self.client.post(url, rules).status_code, 302)
        self.assertEqual(operations.policy()["grace_days"], 8)
        self.assertContains(self.client.get("/settings/"), "Cadastro, acesso e operação")
        self.client.logout()
        with self.settings(SIGNUP_OPEN=True):
            for i, status in enumerate([302, 400]):
                response = self.client.post(reverse("site-pt-signup-send"), dict(email=f"s{i}@example.org", username=f"new{i}",
                    organization="New", password1=self.password, password2=self.password, accept_terms="1"))
                self.assertEqual(response.status_code, status)

    def test_policy_change_cannot_shorten_existing_grace(self):
        from apps.settings_app.models import AppSetting
        self.manage("erase", confirm="EXCLUIR")
        due = AccountProtection.objects.get(user=self.user).erase_after
        import json
        AppSetting.objects.create(key=operations.KEY, value=json.dumps(dict(operations.policy(), grace_days=1)))
        self.assertEqual(operations.policy()["grace_days"], 1)
        self.assertEqual(AccountProtection.objects.get(user=self.user).erase_after, due)

    def test_last_owner_checked_again_at_execution(self):
        self.manage("erase", confirm="EXCLUIR")
        own_organization(self.user, "New responsibility")
        AccountProtection.objects.filter(user=self.user).update(erase_after=timezone.now())
        erase_due(self.user.pk)
        self.assertIsNone(AccountProtection.objects.get(user=self.user).erase_after)

    def test_deliver_retries_and_respects_revocation(self):
        team = own_organization(self.user, "Team")
        service_mail.queue(team.pk, "test", "Hello", "Example")
        with patch("apps.billing.service_mail.send_mail", side_effect=OSError):
            service_mail.deliver()
        self.assertEqual(ServiceMail.objects.get().attempts, 1)
        ServiceMail.objects.update(due_at=timezone.now())
        Membership.objects.filter(organization=team).update(role="viewer")
        service_mail.deliver()
        self.assertFalse(ServiceMail.objects.exists())
        self.assertFalse(mail.outbox)

    def test_retain_previous_weeks(self):
        from apps.settings_app.maintenance import expired_copies
        from datetime import date
        rows = [{"name": day, "at": date(2026, 12, day)} for day in (18, 17, 16, 11, 10, 4)]
        self.assertEqual([r["name"] for r in expired_copies(rows, 2, 1)], [16, 10, 4])

    def test_offline_platform_nodes_only(self):
        from apps.accounts.models import Node
        node = Node.objects.create(name="stale", organization=self.user.memberships.first().organization)
        Node.objects.filter(pk=node.pk).update(created_at=timezone.now()-timedelta(hours=3))
        self.client.logout()
        self.assertEqual(self.client.get("/health/agents/").status_code, 200)
        Node.objects.filter(pk=node.pk).update(platform_managed=True)
        self.assertEqual(self.client.get("/health/agents/").status_code, 503)
        Node.objects.filter(pk=node.pk).update(agent_last_seen_at=timezone.now())
        self.assertEqual(self.client.get("/health/agents/").status_code, 200)
