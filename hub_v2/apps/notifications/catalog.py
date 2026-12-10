"""N-235: the kinds of notice, how they look and where they reach a person by default."""
from __future__ import annotations

CATEGORIES = {
    "jogo": {"label": "Jogo", "icon": "bi-controller", "color": "#3e84a8", "soft": "rgba(62,132,168,.13)"},
    "atualizacao": {"label": "Atualizações", "icon": "bi-arrow-up-circle", "color": "#5f8c4e", "soft": "rgba(95,140,78,.14)"},
    "suporte": {"label": "Suporte", "icon": "bi-headset", "color": "#8a6bb5", "soft": "rgba(138,107,181,.14)"},
    "servico": {"label": "Serviço", "icon": "bi-broadcast", "color": "#c9862b", "soft": "rgba(201,134,43,.15)"},
    "plano": {"label": "Plano", "icon": "bi-credit-card", "color": "#a8782a", "soft": "rgba(201,156,78,.18)"},
    "seguranca": {"label": "Segurança", "icon": "bi-shield-lock", "color": "#b5523b", "soft": "rgba(181,82,59,.13)"},
}

# kind: category, label, icon, default {bell, email}, locked (cannot be turned off), telegram toggle field
KINDS = {
    "attack_alert": {"category": "jogo", "label": "Ataques", "icon": "bi-shield-exclamation", "tone": "bad",
                     "bell": True, "email": False, "telegram": "notify_attack_alert"},
    "raid_alert": {"category": "jogo", "label": "Piratas", "icon": "bi-tsunami", "tone": "bad",
                   "bell": True, "email": False, "telegram": "notify_raid_alert"},
    "job_failed": {"category": "jogo", "label": "Falha de job", "icon": "bi-x-octagon", "tone": "bad",
                   "bell": True, "email": False, "telegram": "notify_job_failed"},
    "captcha": {"category": "jogo", "label": "Captcha esperando", "icon": "bi-puzzle", "tone": "warn",
                "bell": True, "email": False, "telegram": ""},
    "diplomacy_message": {"category": "jogo", "label": "Mensagens e tratados", "icon": "bi-envelope-paper",
                          "bell": True, "email": False, "telegram": "notify_diplomacy_message"},
    "low_wine": {"category": "jogo", "label": "Vinho acabando", "icon": "bi-cup-straw", "tone": "warn",
                 "bell": True, "email": False, "telegram": "notify_low_wine"},
    "combat_report": {"category": "jogo", "label": "Relatórios de combate", "icon": "bi-crosshair",
                      "bell": False, "email": False, "telegram": "notify_combat_report"},
    "island_monitor": {"category": "jogo", "label": "Monitor de ilhas", "icon": "bi-binoculars",
                       "bell": False, "email": False, "telegram": "notify_island_monitor"},
    "game_other": {"category": "jogo", "label": "Outros do jogo", "icon": "bi-bell",
                   "bell": False, "email": False, "telegram": ""},
    "update": {"category": "atualizacao", "label": "Novas versões", "icon": "bi-arrow-up-circle", "tone": "good",
               "bell": True, "email": False, "telegram": ""},
    "ticket": {"category": "suporte", "label": "Respostas de suporte", "icon": "bi-headset",
               "bell": True, "email": True, "telegram": ""},
    "incident": {"category": "servico", "label": "Situação do serviço", "icon": "bi-broadcast", "tone": "warn",
                 "bell": True, "email": False, "telegram": ""},
    "proxy_change": {"category": "servico", "label": "Proxies", "icon": "bi-hdd-network",
                     "bell": True, "email": False, "telegram": "notify_proxy_change"},
    "billing": {"category": "plano", "label": "Plano e pagamento", "icon": "bi-credit-card",
                "bell": True, "email": True, "telegram": ""},
    "login": {"category": "seguranca", "label": "Acesso de um aparelho novo", "icon": "bi-shield-lock", "tone": "warn",
              "bell": True, "email": True, "locked": True, "telegram": ""},
    "account_change": {"category": "seguranca", "label": "Senha e e-mail alterados", "icon": "bi-key", "tone": "warn",
                       "bell": True, "email": True, "locked": True, "telegram": ""},
    "ip_crossing": {"category": "seguranca", "label": "Mesmo IP de outro dono", "icon": "bi-link-45deg", "tone": "warn",
                    "bell": True, "email": False, "telegram": "notify_ip_crossing"},
}

# events of the Telegram dispatcher that have no kind of their own here
GAME_EVENT_FALLBACK = "game_other"


def kind_of_event(event_key: str) -> str:
    return event_key if event_key in KINDS else GAME_EVENT_FALLBACK


def spec(kind: str) -> dict:
    return KINDS.get(kind) or KINDS[GAME_EVENT_FALLBACK]


def wants(preference_data: dict | None, kind: str, channel: str) -> bool:
    item = spec(kind)
    if item.get("locked"):
        return bool(item.get(channel))
    chosen = ((preference_data or {}).get(kind) or {}).get(channel)
    return bool(item.get(channel)) if chosen is None else bool(chosen)
