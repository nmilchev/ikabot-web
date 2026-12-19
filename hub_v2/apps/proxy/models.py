"""
Models: ProxyProfile — proxy management via Webshare.io or manual entry.
"""

from django.db import models

from apps.orgs.scope import OrgScopedManager
from apps.orgs.services import default_organization_id

from core.mixins.models import TimestampModel


class ProxyProfile(TimestampModel):
    """
    A proxy entry synced from Webshare.io or manually configured.
    """
    objects = OrgScopedManager()  # N-106: only the organization of whoever is logged in

    class Provider(models.TextChoices):
        WEBSHARE = "webshare", "Webshare"
        MANUAL = "manual", "Manual"
        OTHER = "other", "Outro"

    webshare_id = models.CharField(max_length=64, null=True, blank=True, unique=True)
    # N-106: who owns it. Stage 1 fills it with the default organization; nothing filters by it yet.
    organization = models.ForeignKey(
        "orgs.Organization", on_delete=models.PROTECT, null=True, blank=True,
        default=default_organization_id, related_name="proxies",
    )
    provider = models.CharField(
        max_length=16,
        choices=Provider.choices,
        default=Provider.MANUAL,
        help_text="Source of this proxy entry",
    )
    address = models.CharField(max_length=255)
    port = models.IntegerField()
    username = models.CharField(max_length=128, blank=True, default="")
    password_enc = models.TextField(blank=True, default="")
    country_code = models.CharField(max_length=8, blank=True, default="")
    active = models.BooleanField(default=True)

    # N-129: a platform proxy lent to one customer's account (its organization is the customer's meanwhile)
    lent_to = models.ForeignKey(
        "accounts.Account", on_delete=models.SET_NULL, null=True, blank=True, related_name="lent_proxies",
    )

    # N-298: whoever used it first keeps it. A proxy never goes to another lobby (or node), not even after it
    # is freed or given back to the platform; only "Liberar" on /proxy/ makes it free again.
    owner_account = models.ForeignKey(
        "accounts.Account", on_delete=models.SET_NULL, null=True, blank=True, related_name="owned_proxies",
    )
    owner_node = models.ForeignKey(
        "accounts.Node", on_delete=models.SET_NULL, null=True, blank=True, related_name="owned_proxies",
    )
    owned_since = models.DateTimeField(null=True, blank=True)   # set once used; null = never used (free)

    # Which node is using this proxy
    assigned_node = models.OneToOneField(
        "accounts.Node",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="proxy_profile",
    )

    # Testing / health check
    last_test_at = models.DateTimeField(null=True, blank=True)
    last_test_status = models.BooleanField(
        null=True, blank=True,
        help_text="True if last test succeeded, False if failed, null if never tested",
    )
    last_test_ip = models.CharField(
        max_length=64, blank=True, default="",
        help_text="External IP returned during last test",
    )
    last_test_latency_ms = models.IntegerField(
        null=True, blank=True,
        help_text="Latency in milliseconds from last test",
    )

    class Meta:
        ordering = ["address"]

    def __str__(self):
        return f"{self.address}:{self.port} ({self.country_code})"

    @property
    def proxy_url(self) -> str:
        """Format as http://user:pass@host:port"""
        if self.username:
            from core.encryption import decrypt

            try:
                password = decrypt(self.password_enc) if self.password_enc else ""
            except Exception:
                password = ""
            return f"http://{self.username}:{password}@{self.address}:{self.port}"
        return f"http://{self.address}:{self.port}"

    @property
    def test_status_label(self) -> str:
        """Human-readable test status."""
        if self.last_test_status is None:
            return "Nunca testado"
        return "OK" if self.last_test_status else "Falha"


class AccountProxyReservation(TimestampModel):
    """Stable proxy reservation for one lobby account."""
    objects = OrgScopedManager()  # N-106: only the organization of whoever is logged in

    account = models.ForeignKey(
        "accounts.Account",
        on_delete=models.CASCADE,
        related_name="proxy_reservations",
    )
    proxy_profile = models.OneToOneField(
        ProxyProfile,
        on_delete=models.CASCADE,
        related_name="account_reservation",
    )

    class Meta:
        ordering = ["created_at", "proxy_profile__address"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "proxy_profile"],
                name="uq_account_proxy_reservation_account_proxy",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.account_id} -> {self.proxy_profile.address}:{self.proxy_profile.port}"


class ProxyPeriod(models.Model):
    """N-298: one stretch of a proxy's life: which address it had and who had it (lobby, node, nobody).

    A new stretch starts whenever the provider changes the address or the proxy changes hands. Kept after the
    proxy itself is deleted (proxy_label stays). Stretches imported from the IP history (N-297) have
    source="import".
    """
    objects = OrgScopedManager()  # a customer only sees the stretches while the proxy was theirs (or lent to them)

    RESERVED, NODE, PARKED, FREE, GONE = "reserved", "node", "parked", "free", "gone"
    STATES = [(RESERVED, "Em uso pelo lobby"), (NODE, "De nó"), (PARKED, "Parado"), (FREE, "Livre"), (GONE, "Fora da lista")]

    proxy = models.ForeignKey(ProxyProfile, on_delete=models.SET_NULL, null=True, blank=True, related_name="periods")
    proxy_label = models.CharField(max_length=16)
    organization = models.ForeignKey("orgs.Organization", on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name="proxy_periods")
    address = models.CharField(max_length=255)
    port = models.IntegerField(default=0)
    state = models.CharField(max_length=10, choices=STATES)
    account = models.ForeignKey("accounts.Account", on_delete=models.SET_NULL, null=True, blank=True, related_name="proxy_periods")
    account_label = models.CharField(max_length=120, blank=True, default="")
    node = models.ForeignKey("accounts.Node", on_delete=models.SET_NULL, null=True, blank=True, related_name="proxy_periods")
    node_label = models.CharField(max_length=120, blank=True, default="")
    lent = models.BooleanField(default=False)
    source = models.CharField(max_length=10, default="hub")      # hub | import
    released = models.BooleanField(default=False)               # "Liberar": no longer blocks the address
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]
        indexes = [
            models.Index(fields=["proxy", "ended_at"], name="proxy_period_open_idx"),
            models.Index(fields=["address"], name="proxy_period_addr_idx"),
        ]

    def __str__(self):
        return f"{self.proxy_label} {self.address} {self.state} {self.account_label or self.node_label}"


class ProxyReplacement(TimestampModel):
    """N-328: a proxy the hub asked Webshare to replace (or one replaced by hand, kept for the month's count).

    queued: waiting for the maintenance run (and the month's allowance); requested: Webshare is working on it;
    completed / failed: its answer. The proxy itself stays its owner's: the new address comes as a new proxy."""
    QUEUED, REQUESTED, COMPLETED, FAILED, DROPPED = "queued", "requested", "completed", "failed", "dropped"
    STATES = [(QUEUED, "Na fila"), (REQUESTED, "Pedida"), (COMPLETED, "Concluída"), (FAILED, "Falhou"), (DROPPED, "Desistida")]
    LOGIN, STUCK, MANUAL, EXTRA = "login", "stuck", "manual", "extra"
    REASONS = [(LOGIN, "Falhou no login do lobby"), (STUCK, "Parado com dono e falhando"), (MANUAL, "Pedida à mão"),
               (EXTRA, "Sobrando no lobby")]

    proxy = models.ForeignKey(ProxyProfile, on_delete=models.SET_NULL, null=True, blank=True, related_name="replacements")
    proxy_label = models.CharField(max_length=16)
    address = models.CharField(max_length=255)
    account = models.ForeignKey("accounts.Account", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    reason = models.CharField(max_length=10, choices=REASONS)
    state = models.CharField(max_length=10, choices=STATES, default=QUEUED, db_index=True)
    webshare_id = models.BigIntegerField(null=True, blank=True)
    error = models.CharField(max_length=200, blank=True, default="")
    requested_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.proxy_label} ({self.get_state_display()})"
