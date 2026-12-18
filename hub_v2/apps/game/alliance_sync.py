"""Character-scoped alliance permissions and last complete readings."""
import json
import time

VIEWS = {
    "summary": "embassy", "members": "tabEmbassyMembers",
    "resources": "embassyHomeSecretaryMembers", "applications": "embassyHomeSecretaryApplications",
    "ranks": "embassyEditRanks", "treaties": "embassyTreaties",
    "attacks": "embassyGeneralAttacksToAlly", "troops": "embassyGeneralTroops",
}
ICONS = dict(zip(VIEWS, ("shield-check", "people", "box-seam", "person-plus",
                         "journal-text", "file-earmark-check", "bullseye", "flag")))
OFFICES = {"embassyCharges": "Líder", "embassyGeneralTroops": "General",
           "exterior": "Diplomata", "embassyHomeSecretaryMembers": "Secretário de Estado"}


def current(base):
    data = (base or {}).get("embassy") or {}
    own = (base or {}).get("alliance") or {}
    if data.get("tag") and own.get("updated_at") and own.get("updated_at") > data.get("checked", ""):
        if own.get("tag", "").strip("[]") != data.get("tag") or (
                data.get("id") and own.get("id") and own["id"] != data["id"]):
            return {}
    if data.get("request") and time.time() - data["request"].get("at", 0) > 300:
        data.pop("request", None)
        data["timeout"] = True
    return data


def info(ga):
    return current(getattr(getattr(ga, "snapshot", None), "base_snapshot", {}))


def allowed(data):
    return [key for key, view in VIEWS.items() if view in data.get("links", [])]


def offices(data):
    return [role for view, role in OFFICES.items() if view in data.get("links", [])]


def active_job(ga):
    from apps.jobs.models import Job
    return Job.objects.filter(game_account=ga, action_code=703,
                              status__in=("queued", "scheduled", "running")).first()


def active_inputs(ga):
    job = active_job(ga)
    return json.loads(job.inputs_json) if job else {}
