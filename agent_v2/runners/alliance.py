"""N-351: the alliance, all by job -- never by manual control.

703 reads the embassy (summary, members, resources, ranks, treaties, attacks, troops) and never submits anything.
704 acts on the alliance in two stages: "read" opens the game screen and stores what its form holds; "send" re-reads
it, refuses when anything changed since the player saw it, submits once (never retried) and checks the result.
"""
import hashlib
import json
import re
import time
from requests import RequestException
from datetime import datetime, timezone
from html import unescape
from urllib.parse import parse_qs, urlsplit

from core.runner_registry import register_runner
from runners.base import BaseRunner, RunnerResult

VIEWS = {
    "summary": "embassy", "members": "tabEmbassyMembers",
    "resources": "embassyHomeSecretaryMembers", "applications": "embassyHomeSecretaryApplications",
    "ranks": "embassyEditRanks", "treaties": "embassyTreaties",
    "attacks": "embassyGeneralAttacksToAlly", "troops": "embassyGeneralTroops",
}
OUTGOING = "embassyGeneralAttacksFromAlly"
RESOURCES = ("gold", "resource", "wine", "marble", "crystal", "sulfur")


def text(s):
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", s)).split())


def table(html):
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", html, re.S | re.I):
        cells = re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S | re.I)
        if cells:
            yield cells


def queries(html, location):
    for link in re.findall(r"""(?:href\s*=\s*|ajaxHandlerCall\()['"]([^'"]+)""", html, re.I):
        url = urlsplit(unescape(link))
        if url.netloc or url.scheme or url.path not in ("", "index.php", "/index.php"):
            continue
        q = parse_qs(url.query)
        if "action" in q or any(q.get(k, [str(v)]) != [str(v)] for k, v in location.items()):
            continue
        yield {k: v[0] for k, v in q.items() if len(v) == 1}


def screen(client, params):
    response = client.session.get(client._server_url, params=params, timeout=20, allow_redirects=False)
    if response.status_code != 200:
        raise ValueError("unexpected response")
    raw = response.text
    for match in re.finditer(r'\[\s*"changeView"\s*,', raw):
        (_, payload), _ = json.JSONDecoder().raw_decode(raw, match.start())
        if payload[0] == params["view"]:
            return "".join(v for v in payload if isinstance(v, str) and "<" in v), raw
    raise ValueError("wrong view")


def discover(client, snapshot):
    cities = snapshot.get("cities") or []
    for city in cities.values() if isinstance(cities, dict) else cities:
        slots = city.get("buildings") or []
        for b in slots.values() if isinstance(slots, dict) else slots:
            if b.get("building") == "embassy" and b.get("level"):
                location = dict(cityId=int(city["id"]), position=int(b["position"]))
                html, _ = screen(client, dict(view="embassy", **location))
                facts = [[text(v).rstrip(":") for v in cells] for cells in table(html) if len(cells) == 2]
                identity = next((pair for pair in facts if pair[0].startswith("[")), None)
                if not identity:
                    raise ValueError("missing alliance")
                links = {"embassy"}
                ally_id = ""
                for q in queries(html, location):
                    view = q.get("view", "")
                    if view == "sendIKMessage" and q.get("msgType") == "51":
                        ally_id = q.get("allyId", "")
                    if view == "editAllyPage":
                        view = q.get("type", "")
                    elif view == "embassy":
                        view = q.get("activeTab", "")
                    if view and re.fullmatch(r"[A-Za-z0-9_]+", view):
                        links.add(view)
                return location, dict(tag=identity[0].strip("[]"), name=identity[1], id=ally_id,
                                      facts=facts[facts.index(identity)+1:], links=sorted(links),
                                      checked=datetime.now(timezone.utc).isoformat())
    raise ValueError("missing embassy")


def stock(raw):
    """Resource values live in table updates, not in the initially empty HTML."""
    result = {}

    def visit(obj, owner=""):
        if isinstance(obj, list):
            for item in obj:
                visit(item, owner)
        if not isinstance(obj, dict):
            return
        owner = str(obj.get("avatarId") or owner)
        if owner.isdigit() and any(k in obj for k in RESOURCES):
            row = result.setdefault(owner, {"id": owner, "name": "", "values": [None]*6})
            row["name"] = text(str(obj.get("avatarName") or obj.get("name") or row["name"]))
            for idx, key in enumerate(RESOURCES):
                val = obj.get(key)
                if isinstance(val, dict):
                    val = val.get("tooltip", val.get("value"))
                value = text(str(val))
                if re.fullmatch(r"\d[\d.,\s]*", value):
                    row["values"][idx] = int(re.sub(r"\D", "", value))
        for k, child in obj.items():
            if k != "sum":
                visit(child, k if k.isdigit() else owner)

    try:
        visit(json.loads(raw))
    except json.JSONDecodeError:
        for m in re.finditer(r'[\[{]\s*"embassyTable"', raw):
            visit(json.JSONDecoder().raw_decode(raw, m.start())[0])
    if not result or any(all(v is None for v in row["values"]) for row in result.values()):
        raise ValueError("empty stock")
    return list(result.values())


def members(html):
    for cells in table(html):
        if len(cells) < 5 or "avatarName" not in cells[1]:
            continue
        match = re.search(r"""(?:avatarId|playerId|destinationPlayerId|receiverId|data-avatar-id)[="' :]+(\d+)""",
                          unescape(" ".join(cells)), re.I)
        status = re.search(r"\buser_status\s+(online|offline)\b", " ".join(cells))
        yield {"id": match[1] if match else "", "name": text(cells[1]), "cities": text(cells[2]),
               "rank": text(cells[3]), "points": text(cells[4]), "last": text(cells[0]),
               "status": status[1] if status else ""}


def read_pages(client, location, view, expected=None):
    params = dict(location, view=view)
    if view == VIEWS["members"]:
        params.update(view="embassy", activeTab=view)
    queue, seen, rows = [params], set(), {}
    while queue:
        query = queue.pop(0)
        marker = tuple(sorted(query.items()))
        if marker in seen:
            continue
        if len(seen) >= 50:
            raise ValueError("page limit")
        seen.add(marker)
        html, raw = screen(client, query)
        if view == VIEWS["members"]:
            page = list(members(html))
        elif view == VIEWS["resources"]:
            page = stock(raw)
        else:
            page = [[text(cell) for cell in row] for row in table(html)]
        if not page and view not in (VIEWS["members"], VIEWS["resources"]) and re.search(
            r"nenhum(?:a)? (?:ataque|movimentação|candidatura|tratado)|não (?:há|existem) (?:ataques|candidaturas|tratados)",
            text(html), re.I,
        ):
            return []
        if not page:
            raise ValueError("unconfirmed empty page")
        for row in page:
            key = (row.get("id") or row["name"]) if isinstance(row, dict) else tuple(row)
            rows[key] = row
        for q in queries(html, location):
            if q.get("view") != params["view"] or q.get("activeTab") != params.get("activeTab"):
                continue
            for name in ("page", "pageNr", "pageNumber", "offset", "start"):
                if q.get(name, "").isdigit():
                    queue.append({**params, name: q[name]})
    if expected is not None and len(rows) != expected:
        raise ValueError("incomplete reading")
    return list(rows.values())


def interval(inputs, key):
    mode = inputs.get(key)
    if mode == "custom":
        return 60 * max(1, int(inputs.get(key + "_minutes") or 1))
    return int(mode) * 3600 if mode in ("4", "24") else 0


def refresh(client, snapshot, inputs, due):
    old = snapshot["base_snapshot"].get("embassy") or {}
    location, data = discover(client, snapshot)
    # First reading (the tag was not known when the job was created): adopt the alliance found.
    if inputs.get("alliance_tag") and data["tag"] != inputs["alliance_tag"] or (
            data["id"] and inputs.get("alliance_id") and inputs["alliance_id"] != data["id"]):
        return {}, ["changed"]
    data["id"] = data["id"] or inputs.get("alliance_id") or ""
    expected = next((int(v.split("/")[0].strip()) for k, v in data["facts"]
                     if "membros" in k.lower() and v.split("/")[0].strip().isdigit()), None)
    sections = data["sections"] = {}
    errors = []
    for key, view in VIEWS.items():
        if key in due and view not in data["links"] and old.get("tag"):
            errors.append(key)  # permission lost since the last reading (first reading: just skipped)
        if key == "summary" or view not in data["links"]:
            continue
        prev = old.get("sections", {}).get(key)
        if prev and old.get("tag") == data["tag"] and old.get("id") == data["id"]:
            sections[key] = prev
        if key not in due:
            continue
        try:
            count = expected if key in ("members", "resources") else None
            rows = read_pages(client, location, view, count)
            if key == "attacks" and OUTGOING in data["links"]:
                rows = [["Recebido", *r] for r in rows] + [
                    ["Enviado", *r] for r in read_pages(client, location, OUTGOING)]
            sections[key] = {"at": int(time.time()), "rows": rows}
        except Exception:
            errors.append(key)
    data["errors"] = errors
    return data, errors


def reserved(runner, client, aid):
    norm = runner.game_sessions._normalize_proxy_url
    proxy = norm(getattr(client.session, "_proxy_url", ""))
    return bool(proxy and proxy in [norm(u) for u in runner.game_sessions._lobby_proxy_urls(account_id=aid)])


def bootstrap(runner, client, aid, ga, alliance, base, snapshot):
    """Status job: read only the main view for a new or unknown alliance."""
    known = base.get("embassy") or {}
    tag = (alliance.get("tag") or "").strip("[]")
    if not ga or not tag:
        return
    if known.get("tag") == tag and not (
        known.get("id") and alliance.get("id") and known["id"] != alliance["id"]
    ):
        return
    if not reserved(runner, client, aid):
        return  # the 703 job ("Ler agora") reads it through the lobby proxy
    _, data = discover(client, snapshot)
    if data["tag"] == tag:
        data["id"] = data["id"] or alliance.get("id", "")
        runner.hub.patch_snapshot_base(ga, {"embassy": data})


def follow_attacks(runner, client, aid, ga, snapshot, jid):
    embassy = snapshot["base_snapshot"]["embassy"]
    if not embassy.get("follow_701") or VIEWS["attacks"] not in embassy.get("links", []):
        return
    if not reserved(runner, client, aid):
        raise ValueError("missing reserved proxy")
    data, errors = refresh(client, snapshot, {
        "alliance_tag": embassy["tag"], "alliance_id": embassy.get("id"),
    }, {"attacks"})
    if data:
        for key in ("attempted", "summary_at"):
            if key in embassy:
                data[key] = embassy[key]
    runner.hub.patch_snapshot_base(ga, {"embassy": data})
    if errors:
        runner.log(jid, "warn", "Leitura militar da aliança incompleta.")


@register_runner(703)
class AllianceRunner(BaseRunner):
    def execute(self, job):
        jid, aid, ga = job["job_id"], job["account_id"], job.get("game_account_id")
        inputs = job.get("inputs") or {}
        if not ga:
            return RunnerResult(success=False, data={"error": "Personagem não informada."})
        snapshot = self.hub.get_snapshot(game_account_id=ga)
        base = snapshot.get("base_snapshot") or {}
        old = base.get("embassy") or {}
        options = {k: interval(inputs, k) for k in VIEWS}
        now = int(time.time())
        last = {k: old.get("sections", {}).get(k, {}).get("at", 0) for k in VIEWS}
        last["summary"] = old.get("summary_at", 0)
        for k, stamp in old.get("attempted", {}).items():
            if k in last:
                last[k] = max(last[k], stamp)
        due = {k for k, seconds in options.items() if seconds and last[k]+seconds <= now}
        if not old.get("tag"):
            due.add("summary")
        requested = old.get("request") or {}
        for key in [requested.get("section"), *(requested.get("sections") or [])]:
            if key in VIEWS and (key == "summary" or inputs.get(key, "off") != "off"):
                due.add(key)
        if due:
            creds = self.resolve_credentials(aid, {}, game_account_id=ga)
            if not creds:
                return RunnerResult(success=False, data={"error": "missing_credentials"})
            client = self.game_sessions.get_or_login_game_client(
                account_id=aid, game_account_id=ga, creds=creds, lobby_only=True,
                log=lambda level, msg: self.log(jid, level, msg))
            try:
                data, errors = refresh(client, snapshot, inputs, due)
            except (ValueError, KeyError, IndexError, RequestException):
                self.log(jid, "warn", "Embaixada indisponível. Dados anteriores preservados.")
                return RunnerResult(reschedule_seconds=900, data={"errors": ["embassy"]})
            self.save_game_client(ga, client)
            if not data:
                self.hub.patch_snapshot_base(ga, {"embassy": {}})
                return RunnerResult(success=False, data={"error": "A personagem mudou de aliança."})
            data["summary_at"] = now
            data["completed"] = requested.get("token")
            data["attempted"] = {**old.get("attempted", {}), **{k: now for k in due}}
            last["summary"] = now
            for k in due:
                last[k] = now
            if errors:
                self.log(jid, "warn", "Leitura incompleta, mantida a anterior: " + ", ".join(errors))
            denied = sorted(k for k in due if k != "summary" and VIEWS[k] not in data["links"] and k not in errors)
            if denied:
                self.log(jid, "info", "Sem permissão na Embaixada, ignorado: " + ", ".join(denied))
        else:
            data, errors = old, []
        if due:
            self.hub.patch_snapshot_base(ga, {"embassy": data})
        wait = min((last[k]+v-now for k, v in options.items() if v), default=86400)
        adopted = None
        if data and data.get("tag") and data["tag"] != inputs.get("alliance_tag"):
            adopted = {**inputs, "alliance_tag": data["tag"], "alliance_id": data.get("id") or ""}
        return RunnerResult(reschedule_seconds=max(60, wait), reschedule_inputs=adopted,
                            data={"read": sorted(due), "errors": errors})


# ---------------------------------------------------------------- 704: act on the alliance (two stages, by job)

EDITORS = ("sendIKMessage", "interior", "exterior")
DESTRUCTIVE = ("embassyCommitAlliance", "embassyDissolve")
ACTIONS = EDITORS + DESTRUCTIVE


def _attrs(tag):
    found = {k.lower(): unescape(v) for k, _, v in re.findall(r"""([\w:-]+)\s*=\s*(["'])(.*?)\2""", tag, re.S)}
    for flag in ("checked", "selected", "disabled"):
        if re.search(r"\s" + flag + r"\b", tag, re.I):
            found.setdefault(flag, flag)
    return found


def outline(html):
    """Every form of the screen that posts back to the game, as data: hidden fields, what the player may fill."""
    forms = []
    for tag, body in re.findall(r"<form\b([^>]*)>(.*?)</form>", html, re.S | re.I):
        target = urlsplit(_attrs(tag).get("action", ""))
        if target.scheme or target.netloc or target.path not in ("", "index.php", "/index.php"):
            continue
        form = {"hidden": {k: v[0] for k, v in parse_qs(target.query).items() if len(v) == 1},
                "textareas": [], "texts": [], "selects": [], "checks": [], "submits": [], "password": False}
        for item in re.findall(r"<input\b[^>]*>", body, re.S | re.I):
            a = _attrs(item)
            kind, name = (a.get("type") or "text").lower(), a.get("name")
            if kind == "password":
                form["password"] = True
            elif not name:
                continue
            elif kind == "hidden":
                form["hidden"][name] = a.get("value", "")
            elif kind in ("checkbox", "radio"):
                form["checks"].append({"name": name, "value": a.get("value", "on"), "kind": kind, "checked": "checked" in a})
            elif kind in ("submit", "button", "image"):
                form["submits"].append({"name": name, "value": a.get("value", "")})
            else:
                form["texts"].append({"name": name, "value": a.get("value", ""), "kind": kind})
        for attrs, content in re.findall(r"<textarea\b([^>]*)>(.*?)</textarea>", body, re.S | re.I):
            name = _attrs(attrs).get("name")
            if name:
                form["textareas"].append({"name": name, "value": unescape(content)})
        for attrs, inner in re.findall(r"<select\b([^>]*)>(.*?)</select>", body, re.S | re.I):
            name = _attrs(attrs).get("name")
            if not name:
                continue
            options = []
            for oattrs, label in re.findall(r"<option\b([^>]*)>(.*?)</option>", inner, re.S | re.I):
                oa = _attrs(oattrs)
                options.append({"value": oa.get("value", text(label)), "label": text(label), "selected": "selected" in oa})
            form["selects"].append({"name": name, "options": options})
        forms.append(form)
    return forms


def pick_form(key, forms, ally_id=""):
    """The one form this action may send, or None. Editors match the game's own fields; the destructive screens must
    hold exactly one form that posts a game request (anything else is a screen we do not know)."""
    usable = [f for f in forms if f["hidden"].get("actionRequest")]
    if key == "sendIKMessage":
        found = [f for f in usable if (f["hidden"].get("action"), f["hidden"].get("function"), f["hidden"].get("msgType"))
                 == ("Messages", "send", "51") and any(t["name"] == "content" for t in f["textareas"])
                 and (not ally_id or f["hidden"].get("allyId") in (None, ally_id))]
    elif key in ("interior", "exterior"):
        found = [f for f in usable if f["hidden"].get("action") == "Alliance" and f["hidden"].get("type") == key
                 and any(t["name"] == "text" for t in f["textareas"])]
    else:
        found = [f for f in usable if f["hidden"].get("action") and f["hidden"].get("action") != "Messages"
                 and not f["textareas"]]
    return found[0] if len(found) == 1 else None


def form_version(key, form):
    """What the player saw: every field but the per-request token. Anything different on sending refuses it."""
    seen = {**form, "hidden": {k: v for k, v in form["hidden"].items() if k != "actionRequest"}}
    return hashlib.sha256(json.dumps([key, seen], sort_keys=True).encode()).hexdigest()


def action_query(key, location, data):
    if key == "sendIKMessage":
        if not data.get("id"):
            raise ValueError("alliance id unknown")
        return dict(location, view="sendIKMessage", allyId=data["id"], msgType=51)
    if key in ("interior", "exterior"):
        return dict(location, view="editAllyPage", type=key)
    return dict(location, view=key)


def fill(key, form, inputs):
    """The fields to send: the game's hidden ones, what the player wrote or chose, the submit button."""
    fields = dict(form["hidden"])
    if key in EDITORS:
        area = "content" if key == "sendIKMessage" else "text"
        content = str(inputs.get("content") or "").replace("\r\n", "\n")
        if not content.strip():
            raise ValueError("empty content")
        fields[area] = content
        for item in form["texts"]:
            fields[item["name"]] = str(inputs.get("homepage") or "") if item["name"] == "homepage" else item["value"]
    else:
        choices = inputs.get("choices") or {}
        for item in form["texts"]:
            fields[item["name"]] = item["value"]
        for select in form["selects"]:
            wanted = str(choices.get(select["name"], ""))
            allowed = [o["value"] for o in select["options"]]
            if wanted not in allowed:
                raise ValueError("choice not offered")
            fields[select["name"]] = wanted
        for check in form["checks"]:
            if check["name"] in choices and str(choices[check["name"]]) == check["value"]:
                fields[check["name"]] = check["value"]
    for button in form["submits"][:1]:
        fields[button["name"]] = button["value"]
    return fields


@register_runner(704)
class AllianceActionRunner(BaseRunner):
    """704: the circular, the internal/external pages, leaving the leadership, dispersing -- read, confirm, send."""

    def _store(self, ga, key, state):
        self.hub.patch_snapshot_base(ga, {"alliance_forms": {key: {**state, "at": int(time.time())}}})

    def execute(self, job):
        jid, aid, ga = job["job_id"], job["account_id"], job.get("game_account_id")
        inputs = job.get("inputs") or {}
        key, stage = inputs.get("key"), inputs.get("stage")
        base = {"tag": inputs.get("alliance_tag"), "stage": stage, "job": jid, "request": inputs.get("request")}
        if not ga or key not in ACTIONS or stage not in ("read", "send") or not inputs.get("alliance_tag"):
            return RunnerResult(success=False, data={"error": "invalid inputs"})
        snapshot = self.hub.get_snapshot(game_account_id=ga)
        creds = self.resolve_credentials(aid, {}, game_account_id=ga)
        if not creds:
            return RunnerResult(success=False, data={"error": "missing_credentials"})
        client = self.game_sessions.get_or_login_game_client(
            account_id=aid, game_account_id=ga, creds=creds, lobby_only=True,
            log=lambda level, msg: self.log(jid, level, msg))

        def refuse(message):
            self.log(jid, "warn", message)
            self._store(ga, key, {**base, "stage": "error", "error": message})
            return RunnerResult(success=False, data={"error": message})

        try:
            location, data = discover(client, snapshot)
            if data["tag"] != inputs["alliance_tag"]:
                return refuse("A personagem não está mais nesta aliança.")
            data["id"] = data["id"] or inputs.get("alliance_id") or ""
            if key not in data["links"]:
                return refuse("A personagem não tem mais esta permissão na Embaixada.")
            html, _ = screen(client, action_query(key, location, data))
        except (ValueError, KeyError, IndexError, RequestException):
            return refuse("A Embaixada não abriu esta tela. Nada foi enviado.")
        forms = outline(html)
        form = pick_form(key, forms, data["id"])
        if form is None:
            self.log(jid, "warn", "Formulários na tela: " + json.dumps(
                [{"hidden": sorted(f["hidden"]), "fields": [x["name"] for x in f["texts"] + f["selects"] + f["checks"]]}
                 for f in forms])[:1500])
            return refuse("A tela do jogo não tem o formulário esperado. Nada foi enviado.")
        if form["password"]:
            return refuse("O jogo pede a senha nesta tela; o hub não digita senhas. Nada foi enviado.")
        version = form_version(key, form)
        shown = {**form, "hidden": {k: v for k, v in form["hidden"].items() if k != "actionRequest"}}
        self.save_game_client(ga, client)

        if stage == "read":
            self._store(ga, key, {**base, "version": version, "form": shown})
            self.log(jid, "info", "Tela lida; aguardando a confirmação no hub.")
            return RunnerResult(success=True, data={"version": version})

        if inputs.get("version") != version:
            return refuse("A tela do jogo mudou desde a leitura. Leia de novo antes de confirmar. Nada foi enviado.")
        if key in DESTRUCTIVE and str(inputs.get("confirm_tag") or "").strip("[] ") != data["tag"]:
            return refuse("Confirmação da tag não confere. Nada foi enviado.")
        try:
            fields = fill(key, form, inputs)
        except ValueError:
            return refuse("Conteúdo ou escolha inválidos. Nada foi enviado.")
        try:
            answer = client.session.post(client._server_url, data=fields, timeout=30, allow_redirects=False)
            sent = answer.status_code in (200, 302)
        except RequestException:
            sent = None                        # may have reached the game: never repeat
        self.log(jid, "warn", f"Enviado ao jogo: {key} (uma vez, sem repetir).")
        ok, result = False, "O jogo não confirmou. Confira no jogo antes de repetir."
        try:
            if key in ("interior", "exterior"):
                after = pick_form(key, outline(screen(client, action_query(key, location, data))[0]), data["id"])
                saved = next((t["value"] for t in (after or {}).get("textareas", []) if t["name"] == "text"), None)
                ok = saved is not None and saved.replace("\r\n", "\n").strip() == fields["text"].strip()
                result = "Página atualizada e conferida na Embaixada." if ok else result
            elif key == "sendIKMessage":
                ok = bool(sent)
                result = "Circular entregue ao jogo." if ok else result
            else:
                try:
                    _, now = discover(client, snapshot)
                    gone = now["tag"] != data["tag"] or key not in now["links"]
                except ValueError:
                    gone = True                # no alliance left on the embassy
                ok = gone
                if ok:
                    result = "Aliança dispersada." if key == "embassyDissolve" else "Liderança deixada."
                    if key == "embassyDissolve":
                        self.hub.patch_snapshot_base(ga, {"embassy": {}})
        except (ValueError, KeyError, IndexError, RequestException):
            pass
        self._store(ga, key, {**base, "stage": "sent", "ok": ok, "result": result})
        self.log(jid, "info" if ok else "warn", result)
        return RunnerResult(success=True, data={"ok": ok, "result": result})


# ---------------------------------------------------------------- 705: capture the embassy screens (diagnostic, read only)

CAPTURE_EXTRA = [dict(view="editAllyPage", type="interior"), dict(view="editAllyPage", type="exterior"),
                 dict(view="embassy", activeTab="tabEmbassyMembers"), dict(view="embassy", activeTab="tabEmbassyAllyPage"),
                 *[dict(view=v) for v in ("embassyHomeSecretaryMembers", "embassyHomeSecretaryApplications",
                                          "embassyEditRanks", "embassyAssignRanks", "embassyCharges", "embassyTreaties",
                                          "embassyEditAlly", "embassyAssignDi", "embassyLeaderBonus",
                                          "embassyCommitAlliance", "embassyDissolve", "embassyGeneralTroops",
                                          "embassyGeneralAttacksToAlly", "embassyGeneralAttacksFromAlly")],
                 dict(view="diplomacyAllyMemberlist", orderBy="nameAsc")]


def _decoded(raw):
    """The views inside the answer, unescaped (their links are quoted inside a JSON string)."""
    out = [raw]
    for match in re.finditer(r'\[\s*"(?:changeView|changeHTML)"\s*,', raw):
        try:
            (_, payload), _ = json.JSONDecoder().raw_decode(raw, match.start())
        except (ValueError, TypeError):
            continue
        out += [v for v in (payload if isinstance(payload, list) else [payload]) if isinstance(v, str)]
    return "".join(out)
CAPTURE_LIMIT = 40


def scrub(raw):
    """Drop the game's one-time tokens before anything leaves the agent."""
    raw = re.sub(r'(name=\\?["\']actionRequest\\?["\'][^>]*?value=\\?["\'])[^"\'\\]*', r"\1-", raw)
    raw = re.sub(r'(value=\\?["\'])[^"\'\\]*(\\?["\'][^>]*?name=\\?["\']actionRequest)', r"\1-\2", raw)
    return re.sub(r'("actionRequest"\s*:\s*")[^"]*', r"\1-", raw)


@register_runner(705)
class AllianceCaptureRunner(BaseRunner):
    """Opens every embassy screen the character can see (GET only, never a form) and logs the scrubbed raw
    answers, so the readers can be written against the real game."""

    def execute(self, job):
        import base64
        import zlib
        jid, aid, ga = job["job_id"], job["account_id"], job.get("game_account_id")
        snapshot = self.hub.get_snapshot(game_account_id=ga)
        creds = self.resolve_credentials(aid, {}, game_account_id=ga)
        if not creds:
            return RunnerResult(success=False, data={"error": "missing_credentials"})
        client = self.game_sessions.get_or_login_game_client(
            account_id=aid, game_account_id=ga, creds=creds, lobby_only=True,
            log=lambda level, msg: self.log(jid, level, msg))
        location, _ = discover(client, snapshot)
        first = client.session.get(client._server_url, params=dict(location, view="embassy"), timeout=20,
                                   allow_redirects=False).text
        for tab in ("tabEmbassyMembers",):  # member pages: the links to the next pages live on the members tab
            first += client.session.get(client._server_url, params=dict(location, view="embassy", activeTab=tab),
                                        timeout=20, allow_redirects=False).text
        wanted, seen, done = [], set(), 0
        for q in [*CAPTURE_EXTRA, *queries(_decoded(first), location)]:
            q = {k: v for k, v in q.items() if k not in ("cityId", "position", "currentCityId")}
            marker = tuple(sorted(q.items()))
            view = q.get("view", "")
            if not (view.startswith("embassy") or view in ("sendIKMessage", "editAllyPage", "diplomacyAllyMemberlist")):
                continue
            if marker not in seen:
                seen.add(marker)
                wanted.append(q)
        for q in wanted[:CAPTURE_LIMIT]:
            params = dict(location, **q)
            try:
                response = client.session.get(client._server_url, params=params, timeout=20, allow_redirects=False)
                body = scrub(response.text)
            except RequestException as exc:
                body = f"ERROR {type(exc).__name__}"
            packed = base64.b64encode(zlib.compress(body.encode("utf-8"), 9)).decode()
            label = "&".join(f"{k}={v}" for k, v in sorted(q.items()))
            parts = [packed[i:i + 50000] for i in range(0, len(packed), 50000)] or [""]
            for n, part in enumerate(parts, 1):
                self.log(jid, "info", f"CAPTURE {label} {n}/{len(parts)} {part}")
            done += 1
            time.sleep(1.5)
        self.save_game_client(ga, client)
        self.log(jid, "info", f"Captura da Embaixada: {done} telas (somente leitura).")
        return RunnerResult(success=True, data={"screens": done})
