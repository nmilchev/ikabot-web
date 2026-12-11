"""
Agent API: salva batch de mensagens de diplomacia.

POST /api/agent/diplomacy/messages/
Auth: AgentTokenAuthentication + IsAgent
"""

from __future__ import annotations

import json
import logging

from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import GameAccount
from core.auth.backends import AgentTokenAuthentication
from core.auth.permissions import IsAgent

from .models import DiplomacyMessage, IPSharingPairResult, IPSharingSnapshot

logger = logging.getLogger(__name__)


class _PeerSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=128)
    player_id = serializers.RegexField(r"^\d+$", max_length=32)
    state = serializers.ChoiceField(choices=["active", "incoming", "pending"])


class _OutcomeSerializer(serializers.Serializer):
    peer_game_account_id = serializers.UUIDField()
    ok = serializers.BooleanField()
    message = serializers.CharField(max_length=255, allow_blank=True, required=False, default="")


class _SharingSerializer(serializers.Serializer):
    game_account_id = serializers.UUIDField()
    peers = _PeerSerializer(many=True, max_length=1000)
    exit_ip = serializers.IPAddressField(allow_null=True)
    proxy_fingerprint = serializers.RegexField(r"^[a-f0-9]{64}$", required=False, allow_blank=True, default="")
    observed_at = serializers.DateTimeField(required=False)
    outcomes = _OutcomeSerializer(many=True, required=False, max_length=200)   # N-334


class IPSharingSaveView(APIView):
    authentication_classes = [AgentTokenAuthentication]
    permission_classes = [IsAgent]

    def post(self, request):
        from datetime import timedelta
        from django.db import transaction
        from django.shortcuts import get_object_or_404
        from django.utils import timezone
        serializer = _SharingSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        # Token scope alone is organization-wide: also enforce the exact account's node.
        ga = get_object_or_404(GameAccount, pk=data.pop("game_account_id"),
                              account__node_id=request.agent_node_id)
        outcomes = data.pop("outcomes", [])
        observed_at = data.pop("observed_at", timezone.now())
        if observed_at > timezone.now() + timedelta(minutes=1):
            return Response({"error":"O relógio do agente está adiantado. A leitura anterior foi preservada."}, status=400)
        observed_at = min(observed_at, timezone.now())
        with transaction.atomic():
            # Serialize by account, including the first snapshot creation.
            GameAccount.objects.select_for_update().get(pk=ga.pk)
            current = IPSharingSnapshot.objects.filter(game_account=ga).first()
            if current and str(current.source_node_id) == str(request.agent_node_id) and current.checked_at > observed_at:
                return Response({"saved":False, "reason":"older_observation"})
            snapshot, _ = IPSharingSnapshot.objects.update_or_create(game_account=ga, defaults={
                **data, "checked_at": observed_at, "source_node_id": request.agent_node_id,
            })
            for item in outcomes:
                # Only a partner of the same organization and world: the agent can't write about anyone else.
                peer = GameAccount._base_manager.filter(pk=item["peer_game_account_id"], server_id=ga.server_id,
                    account__organization_id=ga.account.organization_id).first()
                if peer and peer.pk != ga.pk:
                    IPSharingPairResult.objects.update_or_create(game_account=ga, peer=peer, defaults={
                        "ok": item["ok"], "message": item.get("message", "")[:255], "finished_at": observed_at})
        try:
            from .exit_ips import from_sharing
            from_sharing(snapshot)                         # N-297: the reading also tells where the account left from
        except Exception:  # noqa: BLE001 - the agreements are saved either way
            logger.warning("Could not keep the exit address of IP sharing reading %s", snapshot.pk, exc_info=True)
        return Response({"saved": True})


class _ExitSerializer(serializers.Serializer):
    game_account_id = serializers.UUIDField()
    exit_ip = serializers.IPAddressField()
    proxy_fingerprint = serializers.RegexField(r"^[a-f0-9]{64}$", required=False, allow_blank=True, default="")
    first_seen = serializers.DateTimeField()
    last_seen = serializers.DateTimeField()
    uses = serializers.IntegerField(min_value=0, max_value=100000, default=1)


class _ExitBatchSerializer(serializers.Serializer):
    records = _ExitSerializer(many=True, max_length=500)


class ExitIPSaveView(APIView):
    """N-297: POST /api/agent/exit-ips/ — the addresses the agent's game sessions left through."""
    authentication_classes = [AgentTokenAuthentication]
    permission_classes = [IsAgent]

    def post(self, request):
        from datetime import timedelta
        from django.utils import timezone
        from apps.accounts.models import Node
        from . import exit_ips
        from .models import ExitIPRecord

        serializer = _ExitBatchSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        now = timezone.now()
        node = Node._base_manager.filter(pk=request.agent_node_id).first()
        labels: dict[str, str] = {}
        saved = 0
        for item in serializer.validated_data["records"]:
            # the token is organization-wide: only the accounts of the agent's own node
            ga = GameAccount._base_manager.filter(pk=item["game_account_id"], account__node_id=request.agent_node_id).first()
            if ga is None:
                continue
            last_seen = min(item["last_seen"], now)
            first_seen = min(item["first_seen"], last_seen)
            if first_seen < now - timedelta(days=7):
                continue                                   # a stale batch that waited too long on the agent
            fingerprint = item.get("proxy_fingerprint") or ""
            if fingerprint not in labels:
                labels[fingerprint] = exit_ips.proxy_label(fingerprint)
            if exit_ips.record(ga, item["exit_ip"], origin=ExitIPRecord.AUTOMATION, first_seen=first_seen,
                               last_seen=last_seen, uses=item["uses"], label=labels[fingerprint], node=node):
                saved += 1
        return Response({"saved": saved})


class _ActionSerializer(serializers.Serializer):
    msg_type = serializers.IntegerField()
    receiver_id = serializers.CharField()


class _MessageSerializer(serializers.Serializer):
    game_msg_id = serializers.CharField(max_length=32)
    sender = serializers.CharField(required=False, default="", allow_blank=True)
    subject = serializers.CharField(required=False, default="", allow_blank=True)
    body = serializers.CharField(required=False, default="", allow_blank=True)
    game_date = serializers.CharField(required=False, default="", allow_blank=True)
    receiver_id = serializers.CharField(required=False, default="", allow_blank=True)
    reply_to = serializers.CharField(required=False, default="", allow_blank=True)
    actions = _ActionSerializer(many=True, required=False, default=list)


class _SaveSerializer(serializers.Serializer):
    game_account_id = serializers.UUIDField()
    messages = _MessageSerializer(many=True)


class DiplomacyMessagesSaveView(APIView):
    """
    POST /api/agent/diplomacy/messages/

    Upserta mensagens de diplomacia vindas do runner.
    Retorna: {"saved": N, "new_count": N}
    """

    authentication_classes = [AgentTokenAuthentication]
    permission_classes = [IsAgent]

    def post(self, request):
        serializer = _SaveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            ga = GameAccount.objects.get(pk=data["game_account_id"])
        except GameAccount.DoesNotExist:
            return Response({"error": "GameAccount not found."}, status=status.HTTP_404_NOT_FOUND)

        saved = 0
        new_count = 0
        # game_msg_id → str(db_uuid) — so the runner can reference messages by UUID
        message_ids: dict[str, str] = {}

        for msg_data in data["messages"]:
            actions_json = json.dumps(msg_data.get("actions") or [])
            defaults = {
                "sender": msg_data.get("sender") or "",
                "subject": msg_data.get("subject") or "",
                "body": msg_data.get("body") or "",
                "game_date": msg_data.get("game_date") or "",
                "receiver_id": msg_data.get("receiver_id") or "",
                "reply_to_game_id": msg_data.get("reply_to") or "",
                "actions_json": actions_json,
            }

            obj, created = DiplomacyMessage.objects.get_or_create(
                game_account=ga,
                game_msg_id=msg_data["game_msg_id"],
                defaults={**defaults, "status": "new"},
            )

            if not created:
                # Atualiza campos mutáveis mas preserva status (pode ter sido marcado como lido)
                for field, value in defaults.items():
                    setattr(obj, field, value)
                obj.save(update_fields=list(defaults.keys()) + ["updated_at"])
            else:
                new_count += 1

            message_ids[msg_data["game_msg_id"]] = str(obj.pk)
            saved += 1

        logger.info("DiplomacyMessages: %d salvas (%d novas) para GA %s", saved, new_count, ga.pk)
        return Response(
            {"saved": saved, "new_count": new_count, "message_ids": message_ids},
            status=status.HTTP_200_OK,
        )
