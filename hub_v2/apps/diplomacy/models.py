"""
Models: DiplomacyMessage — inbox mensagens capturadas pelo agente.
"""

import json

from django.conf import settings
from django.db import models

from apps.orgs.scope import OrgScopedManager

from core.mixins.models import UUIDTimestampModel


class IPSharingSnapshot(UUIDTimestampModel):
    """The current options screen, independent from historical inbox messages."""
    objects = OrgScopedManager()
    game_account = models.OneToOneField("accounts.GameAccount", on_delete=models.CASCADE,
                                      related_name="ip_sharing_snapshot")
    peers = models.JSONField(default=list)
    checked_at = models.DateTimeField()
    exit_ip = models.GenericIPAddressField(null=True, blank=True)
    proxy_fingerprint = models.CharField(max_length=64, blank=True, default="")
    source_node_id = models.UUIDField()


class IPSharingPairResult(UUIDTimestampModel):
    """N-334: how the last close attempt of a pair ended, kept apart from the job (jobs get deleted)."""
    objects = OrgScopedManager()
    game_account = models.ForeignKey("accounts.GameAccount", on_delete=models.CASCADE,
                                     related_name="ip_sharing_results")
    peer = models.ForeignKey("accounts.GameAccount", on_delete=models.CASCADE, related_name="+")
    ok = models.BooleanField(default=False)
    message = models.CharField(max_length=255, blank=True, default="")
    finished_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["game_account", "peer"], name="ip_sharing_pair_result_once")]


class DiplomacyMessage(UUIDTimestampModel):
    """
    Mensagem de diplomacia capturada pelo runner DiplomacyCheckRunner.

    Salva todas as mensagens do inbox (tratados, respostas, IP sharing, etc.)
    para consulta na Central de Mensagens do hub.
    """
    objects = OrgScopedManager()  # N-106: only the organization of whoever is logged in

    STATUS_CHOICES = [
        ("new", "Nova"),
        ("notified", "Notificada"),
        ("read", "Lida"),
        ("replied", "Respondida"),
        ("action_taken", "Ação tomada"),
    ]

    game_account = models.ForeignKey(
        "accounts.GameAccount",
        on_delete=models.CASCADE,
        related_name="diplomacy_messages",
    )

    # Identificador da mensagem no jogo (inteiro como string, ex: "342412")
    game_msg_id = models.CharField(max_length=32)

    sender = models.CharField(max_length=255, blank=True, default="")
    subject = models.CharField(max_length=255, blank=True, default="")
    body = models.TextField(blank=True, default="")

    # String de data como vem do jogo (ex: "15/04/26 18:32")
    game_date = models.CharField(max_length=64, blank=True, default="")

    # Parâmetros para envio de resposta
    receiver_id = models.CharField(max_length=32, blank=True, default="")
    reply_to_game_id = models.CharField(max_length=32, blank=True, default="")

    # Lista JSON de ações disponíveis: [{"msg_type": 79, "receiver_id": "100303"}, ...]
    # Vazio = mensagem comum (só permite resposta de texto)
    actions_json = models.TextField(default="[]")

    status = models.CharField(
        max_length=32,
        choices=STATUS_CHOICES,
        default="new",
        db_index=True,
    )

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["game_account", "game_msg_id"],
                name="uq_diplomacymessage_account_msgid",
            )
        ]
        verbose_name = "Mensagem de Diplomacia"
        verbose_name_plural = "Mensagens de Diplomacia"

    def __str__(self):
        return f"[{self.get_status_display()}] {self.sender}: {self.subject}"

    @property
    def actions(self) -> list:
        """Retorna a lista de ações disponíveis (aceitar/recusar tratado, etc.)."""
        try:
            return json.loads(self.actions_json) or []
        except Exception:
            return []

    @property
    def has_actions(self) -> bool:
        return bool(self.actions)


class ExitIPRecord(UUIDTimestampModel):
    """N-297: an address a game account left through to reach the game, and for how long.

    One row per stretch of use: the same account back on the same address after a long pause starts a new row,
    so the history tells when, not only whether."""
    AUTOMATION, MANUAL, IP_SHARING = "automation", "manual", "ip_sharing"
    ORIGIN_CHOICES = [(AUTOMATION, "Automação"), (MANUAL, "Controle manual"), (IP_SHARING, "IP compartilhado")]

    objects = OrgScopedManager()
    game_account = models.ForeignKey("accounts.GameAccount", on_delete=models.CASCADE, related_name="exit_ip_records")
    account = models.ForeignKey("accounts.Account", on_delete=models.CASCADE, related_name="exit_ip_records")
    node = models.ForeignKey("accounts.Node", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    ip = models.GenericIPAddressField(db_index=True)
    proxy_label = models.CharField(max_length=24, blank=True, default="")   # "P232"; "" = no proxy of the list
    origin = models.CharField(max_length=16, choices=ORIGIN_CHOICES, default=AUTOMATION)
    first_seen = models.DateTimeField(db_index=True)
    last_seen = models.DateTimeField(db_index=True)
    uses = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["-last_seen"]
        indexes = [models.Index(fields=["game_account", "ip", "origin", "-last_seen"], name="diplo_exitip_ga_ip_idx")]


class ExitIPCrossing(UUIDTimestampModel):
    """N-297: two game accounts of different lobby accounts that left through the same address."""
    objects = OrgScopedManager()
    ip = models.GenericIPAddressField()
    game_account_a = models.ForeignKey("accounts.GameAccount", on_delete=models.CASCADE, related_name="+")
    game_account_b = models.ForeignKey("accounts.GameAccount", on_delete=models.CASCADE, related_name="+")
    first_at = models.DateTimeField()           # the earliest use of the address by either account
    last_at = models.DateTimeField()            # the latest
    simultaneous = models.BooleanField(default=False)          # both on it at the same time at some point
    together_from = models.DateTimeField(null=True, blank=True)   # the first moment both were on it
    together_to = models.DateTimeField(null=True, blank=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    notified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-last_at"]
        constraints = [models.UniqueConstraint(fields=["ip", "game_account_a", "game_account_b"], name="diplo_exitip_crossing_uniq")]
