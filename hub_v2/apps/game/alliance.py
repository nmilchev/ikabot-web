"""N-351: the alliance page -- everything by job (703 reads, 704 acts), never by manual control."""
import re

# What 704 may do: key -> (Embassy link that grants it, label, icon, irreversible)
ACTIONS = {
    "circular": ("sendIKMessage", "Mensagem circular", "bi-megaphone", False),
    "interior": ("interior", "Página interna", "bi-file-earmark-lock", False),
    "exterior": ("exterior", "Página externa", "bi-globe2", False),
    "offices": ("embassyCharges", "Distribuir cargos", "bi-person-badge", False),
    "rank": ("embassyAssignRanks", "Atribuir estatuto", "bi-award", False),
    "addrank": ("embassyEditRanks", "Criar estatuto", "bi-plus-circle", False),
    "ally": ("embassyEditAlly", "Editar aliança", "bi-pencil-square", False),
    "leader": ("embassyCommitAlliance", "Deixar a liderança", "bi-box-arrow-right", True),
}
# The permissions the game's "Adicionar um novo rank" form offers, with its own labels; forum rights 0-4.
RANK_PERMISSIONS = {"opUpgrade": "Promover membro", "opDegrade": "Rebaixar membro", "opKick": "Expulsar membro",
                    "opMail": "Mensagem para a aliança", "opStatus": "Ver o status online", "opMemberCity": "Lista de cidades",
                    "opTreaty": "Tratados da aliança"}
FORUM_RIGHTS = {"0": "Nenhuma", "1": "Ler", "2": "Ler/Escrever", "3": "Moderar", "4": "Administrar"}
OFFICE_NAMES = {"diplomat": "Diplomata", "general": "General", "homeSecretary": "Secretário de Estado"}
CIRCULAR_LIMIT = 8000
ALLY_NAME_LIMIT = 15                              # the game's own form (maxlength="15")
ALLY_TEXT = re.compile(r"^[A-Za-z0-9 ]+$")       # the game refuses anything else in the name and the short description
EDITOR_BLANK = "..."                              # the game's page editor opens with "..." instead of the saved text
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


def map_cities(ga, ids):
    """Cities of these players from the newest world map of this world read by this organization, for when the game
    hides them (a member without "Lista de cidades"). Returns ({avatar id: [city]}, when the map was read)."""
    from apps.worldintel.models import WorldDump, WorldDumpCity
    dump = (WorldDump._base_manager.filter(game_account__server_id=ga.server_id, status="complete",
                                     account__organization_id=ga.account.organization_id)
            .order_by("-captured_at").first())
    if dump is None or not ids:
        return {}, None
    found = {}
    rows = (WorldDumpCity._base_manager.filter(dump=dump, owner_id__in=list(ids)).select_related("island")
            .order_by("owner_id", "island__x", "island__y", "position"))
    for c in rows:
        found.setdefault(c.owner_id, []).append({"id": c.game_city_id, "island": c.island.island_id, "name": c.name,
                                                 "coords": f"{c.island.x}:{c.island.y}", "level": c.level})
    return found, dump.captured_at
