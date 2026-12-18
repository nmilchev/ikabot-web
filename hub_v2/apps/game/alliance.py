"""N-351: the alliance page -- everything by job (703 reads, 704 acts), never by manual control."""

# What 704 may do, by the Embassy link the game grants the character: label, icon, irreversible
ACTIONS = {
    "sendIKMessage": ("Mensagem circular", "bi-megaphone", False),
    "interior": ("Página interna", "bi-file-earmark-lock", False),
    "exterior": ("Página externa", "bi-globe2", False),
    "embassyCommitAlliance": ("Deixar a liderança", "bi-box-arrow-right", True),
    "embassyDissolve": ("Dispersar aliança", "bi-x-octagon", True),
}


class Unavailable(Exception):
    pass


def active_action(ga):
    """The 704 of this character still to run (one at a time)."""
    from apps.jobs.models import Job

    return Job.objects.filter(game_account=ga, action_code=704, status__in=("queued", "scheduled", "running")).first()
