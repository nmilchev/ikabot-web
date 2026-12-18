"""N-351: the alliance page -- everything by job (703 reads, 704 acts), never by manual control."""

# What 704 may do: key -> (Embassy link that grants it, label, icon, irreversible)
ACTIONS = {
    "circular": ("sendIKMessage", "Mensagem circular", "bi-megaphone", False),
    "interior": ("interior", "Página interna", "bi-file-earmark-lock", False),
    "exterior": ("exterior", "Página externa", "bi-globe2", False),
    "offices": ("embassyCharges", "Distribuir cargos", "bi-person-badge", False),
    "rank": ("embassyAssignRanks", "Atribuir estatuto", "bi-award", False),
    "ally": ("embassyEditAlly", "Editar aliança", "bi-pencil-square", False),
    "leader": ("embassyCommitAlliance", "Deixar a liderança", "bi-box-arrow-right", True),
}
OFFICE_NAMES = {"diplomat": "Diplomata", "general": "General", "homeSecretary": "Secretário de Estado"}
CIRCULAR_LIMIT = 8000
PAGE_LIMIT = 50000


def allowed(data, key, members=None):
    """May this character do it? The game shows the link only to who may open the screen."""
    link = ACTIONS[key][0]
    if key == "rank":
        return any(r.get("can_assign") for r in (members or []))
    return link in data.get("links", [])


class Unavailable(Exception):
    pass


def active_action(ga):
    """The 704 of this character still to run (one at a time)."""
    from apps.jobs.models import Job

    return Job.objects.filter(game_account=ga, action_code=704, status__in=("queued", "scheduled", "running")).first()
