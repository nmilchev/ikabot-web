from django.apps import AppConfig


class BillingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.billing"
    verbose_name = "Cobrança"

    def ready(self):
        from django.contrib.auth.signals import user_logged_in

        from .service_mail import owner_logged_in

        user_logged_in.connect(owner_logged_in, dispatch_uid="billing.trial_owner_ip")
