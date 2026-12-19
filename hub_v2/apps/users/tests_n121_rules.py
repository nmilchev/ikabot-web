"""N-121, rules decided by Rodrigo on 19/12: 3 wrong logins lock for 10 minutes and e-mail the owner;
a trial is not repeated from the same public address; private and loopback addresses never count."""
import time
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.billing import service_mail
from apps.billing.services import account_for
from apps.orgs.models import Membership
from apps.orgs.services import own_organization
from apps.settings_app import operations
from .models import TrialIdentity

PUBLIC, OTHER, PRIVATE = "93.184.216.34", "151.101.1.69", "127.0.0.1"


class _Sync:
    """Runs the e-mail thread in place."""

    def __init__(self, target, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


@override_settings(EMAIL_READY=True, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
@patch("apps.users.protection.threading.Thread", _Sync)
class LoginLockTests(TestCase):
    password = "example-Test!-121"

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = get_user_model().objects.create_user("lock121", "lock121@example.org", self.password)

    def _try(self, password, username=None, ip=PUBLIC):
        return self.client.post("/login/", {"username": username or self.user.username, "password": password},
                                HTTP_X_REAL_IP=ip)

    def test_two_errors_still_let_the_right_password_in(self):
        self._try("bad"); self._try("bad")
        self._try(self.password)
        self.assertIn("_auth_user_id", self.client.session)
        self.assertEqual(len(mail.outbox), 0)

    def test_the_third_error_locks_and_emails_the_owner_once(self):
        for _ in range(3):
            last = self._try("bad")
        self.assertContains(last, "Acesso bloqueado")
        self.assertContains(self._try(self.password), "Acesso bloqueado")
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["lock121@example.org"])
        self.assertIn("10 minutos", mail.outbox[0].body)
        self.assertIn(PUBLIC, mail.outbox[0].body)
        self.assertNotIn("bad", mail.outbox[0].body)

    def test_username_and_email_count_together(self):
        self._try("bad"); self._try("bad", username="LOCK121@example.org"); self._try("bad")
        self.assertContains(self._try(self.password), "Acesso bloqueado")

    def test_the_lock_ends_after_the_configured_minutes(self):
        for _ in range(3):
            self._try("bad")
        self.assertEqual(cache._expire_info[cache.make_and_validate_key(f"auth:lock:user:{self.user.pk}:ip:{PUBLIC}")] - time.time() // 1 > 590, True)
        cache.delete(f"auth:lock:user:{self.user.pk}:ip:{PUBLIC}")           # what the 10 minutes do
        self._try(self.password)
        self.assertIn("_auth_user_id", self.client.session)

    def test_a_private_address_is_not_named_in_the_mail(self):
        for _ in range(3):
            self._try("bad", ip=PRIVATE)
        self.assertNotIn(PRIVATE, mail.outbox[0].body)

    def test_someone_else_failing_does_not_lock_the_owner_out(self):
        for _ in range(3):
            self._try("bad", ip=OTHER)
        self._try(self.password, ip=PUBLIC)
        self.assertIn("_auth_user_id", self.client.session)
        self.assertIn(OTHER, mail.outbox[0].body)

    def test_one_mail_per_window_even_from_many_addresses(self):
        for ip in ("8.8.8.8", "9.9.9.9"):
            for _ in range(3):
                self._try("bad", ip=ip)
        self.assertEqual(len(mail.outbox), 1)

    def _known_browser(self):
        self._try(self.password)
        device = self.client.cookies["ikahub_device"].value
        self.client.post("/logout/")                         # the real logout keeps the browser known
        self.client.logout()                                 # (the test client's own logout drops every cookie)
        self.client.cookies["ikahub_device"] = device

    def test_many_errors_from_everywhere_lock_new_browsers_but_not_a_known_one(self):
        self._known_browser()
        stranger = self.client_class()
        for n in range(20):
            stranger.post("/login/", {"username": self.user.username, "password": "bad"}, HTTP_X_REAL_IP=f"8.8.{n}.1")
        self.assertContains(stranger.post("/login/", {"username": self.user.username, "password": self.password},
                                          HTTP_X_REAL_IP="1.1.1.1"), "Acesso bloqueado")
        self.assertTrue(any("lugares diferentes" in m.body for m in mail.outbox))
        self._try(self.password, ip="8.8.0.1")                    # even from an address that was locked
        self.assertIn("_auth_user_id", self.client.session)

    def test_a_known_browser_stops_counting_after_a_password_change(self):
        self._known_browser()
        self.user.set_password("another-Pass!-121"); self.user.save()
        for _ in range(3):
            self._try("bad")
        self.assertContains(self._try("another-Pass!-121"), "Acesso bloqueado")

    def test_a_forged_device_cookie_is_ignored(self):
        self.client.cookies["ikahub_device"] = "forjado"
        for _ in range(3):
            self._try("bad")
        self.assertContains(self._try(self.password), "Acesso bloqueado")

    def test_policy_defaults_and_older_saved_rules(self):
        rules = operations.policy()
        self.assertEqual((rules["login_limit"], rules["login_lock_minutes"], rules["login_account_limit"], rules["device_days"]), (3, 10, 20, 90))
        from apps.settings_app.models import AppSetting
        AppSetting.objects.update_or_create(pk=operations.KEY, defaults={"value": '{"signup_limit": 3, "login_limit": 5, "grace_days": 14, "trial_days": 2, "offline_minutes": 5}'})
        rules = operations.policy()
        self.assertEqual((rules["login_limit"], rules["login_lock_minutes"]), (5, 10))


class TrialByAddressTests(TestCase):
    def setUp(self):
        self.first = get_user_model().objects.create_user("first121", "first121@example.org", "x")
        self.second = get_user_model().objects.create_user("second121", "second121@example.org", "x")

    def _trial_ended(self, org):
        return account_for(org).trial_ends_at <= timezone.now()

    def test_a_new_organization_from_an_address_of_another_trial_loses_the_trial(self):
        self.assertFalse(self._trial_ended(own_organization(self.first, "A", ip=PUBLIC)))
        self.assertTrue(self._trial_ended(own_organization(self.second, "B", ip=PUBLIC)))

    def test_another_address_keeps_the_trial(self):
        own_organization(self.first, "A", ip=PUBLIC)
        self.assertFalse(self._trial_ended(own_organization(self.second, "B", ip=OTHER)))

    def test_private_addresses_never_count(self):
        own_organization(self.first, "A", ip=PRIVATE)
        self.assertFalse(self._trial_ended(own_organization(self.second, "B", ip=PRIVATE)))
        self.assertFalse(TrialIdentity.objects.filter(organization_key__isnull=False).exclude(
            fingerprint__in=TrialIdentity.objects.none()).filter(fingerprint=service_mail.fingerprint("trial:ip", PRIVATE)).exists())

    def test_an_owner_login_remembers_the_address(self):
        own_organization(self.first, "A", ip=OTHER)
        self.client.force_login(self.first)                     # force_login sends no request: use the real view
        self.client.logout()
        self.first.set_password("pw-121-test!"); self.first.save()
        self.client.post("/login/", {"username": "first121", "password": "pw-121-test!"}, HTTP_X_REAL_IP=PUBLIC)
        self.assertTrue(self._trial_ended(own_organization(self.second, "B", ip=PUBLIC)))

    def test_an_address_older_than_90_days_is_free_again(self):
        own_organization(self.first, "A", ip=PUBLIC)
        TrialIdentity.objects.filter(fingerprint=service_mail.fingerprint("trial:ip", PUBLIC)).update(
            created_at=timezone.now() - timedelta(days=91))
        self.assertFalse(self._trial_ended(own_organization(self.second, "B", ip=PUBLIC)))

    def test_signup_address_comes_from_the_accepted_terms(self):
        from apps.orgs.models import TermsAcceptance
        own_organization(self.first, "A", ip=PUBLIC)
        TermsAcceptance.objects.create(user=self.second, version="1", ip=PUBLIC)
        self.assertTrue(self._trial_ended(own_organization(self.second, "B")))
