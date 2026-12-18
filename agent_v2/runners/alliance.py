"""N-351: the alliance, all by job -- never by manual control.

703 reads the embassy (summary, members, resources, ranks, treaties, attacks, troops) and never submits anything.
704 sends what the player confirmed on the hub (circular, pages, offices, a member's rank, alliance data, leadership):
it opens the game's screen, checks the form is the one we know, sends once (never retried) and checks the result.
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
from game_client.constants import GAME_AJAX_HEADERS as AJAX_HEADERS
from runners.base import BaseRunner, RunnerResult

VIEWS = {  # section -> the link on the embassy that grants it (the game shows each link only to who may open it)
    "summary": "embassy", "members": "tabEmbassyMembers", "pages": "tabEmbassyAllyPage",
    "resources": "embassyHomeSecretaryMembers", "applications": "embassyHomeSecretaryApplications",
    "offices": "embassyCharges", "ranks": "embassyEditRanks", "treaties": "embassyTreaties",
    "attacks": "embassyGeneralAttacksToAlly", "troops": "embassyGeneralTroops",
}
OUTGOING = "embassyGeneralAttacksFromAlly"
# Screens that are a tab of the embassy view.
TABS = {"tabEmbassyMembers", "tabEmbassyAllyPage"}
EMPTY = re.compile(r"nenhum(?:a)?\s+(?:membro\s+de\s+sua\s+aliança\s+está|ataque|movimenta|candidatura|pedido|tratado)"
                   r"|não\s+(?:há|existe[m]?)\s+(?:quaisquer\s+)?(?:ataques|ações|pedidos|candidaturas|tratados)", re.I)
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


def _entries(raw):
    """The game's answer as a list of [command, payload]: the ajax JSON, or the commands embedded in a full page."""
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [e for e in data if isinstance(e, list) and len(e) > 1]
    except ValueError:
        pass
    out = []
    for match in re.finditer(r'\[\s*"(?:changeView|updateGlobalData|changeHTML|updateTemplateData)"\s*,', raw):
        try:
            out.append(json.JSONDecoder().raw_decode(raw, match.start())[0])
        except ValueError:
            continue
    return out


def screen(client, params):
    """Opens a game view the way the game's own links do (ajax=1 with the current token), through the client's
    request path: human delay, captcha, session and maintenance checks. Returns (html of the view, raw answer)."""
    query = dict(params, ajax="1")
    if getattr(client, "_action_request", ""):
        query["actionRequest"] = client._action_request
    response = client._request("GET", client._server_url, params=query, headers=dict(AJAX_HEADERS),
                               timeout=30, allow_redirects=False)
    if response.status_code != 200:
        raise ValueError("unexpected response")
    raw = response.text
    html = None
    for command, payload in _entries(raw):
        if command == "updateGlobalData" and isinstance(payload, dict) and payload.get("actionRequest"):
            client._action_request = str(payload["actionRequest"])
        if command == "changeView" and isinstance(payload, list) and payload and payload[0] == params["view"]:
            html = "".join(v for v in payload if isinstance(v, str) and "<" in v)
    if html is None:
        raise ValueError("wrong view")
    return html, raw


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


def members(html):
    """Rows of the game's member list (#allyMemberList). Presence is the class of the first cell
    ("user_status online"); the cities come from the cell's tooltip links."""
    for attrs, row in re.findall(r"<tr\b([^>]*)>(.*?)</tr>", html, re.S | re.I):
        tds = re.findall(r"<td\b([^>]*)>(.*?)</td>", row, re.S | re.I)
        if len(tds) < 5 or "avatarName" not in tds[1][1]:
            continue
        avatar = re.search(r"avatarId=(\d+)", unescape(tds[1][1]))
        status = re.search(r"user_status\s+(\w+)", tds[0][0])
        cities = [{"id": c, "island": i, "name": text(n), "coords": xy}
                  for i, c, n, xy in re.findall(
                      r"islandId=(\d+)&(?:amp;)?selectCity=(\d+)[^>]*>([^<\[]*?)\s*\[(\d+:\d+)\]", tds[2][1])]
        count = re.search(r"magnify_icon[^>]*>\s*(\d+)", tds[2][1])
        points = re.sub(r"\D", "", text(tds[4][1]))
        yield {"id": avatar[1] if avatar else "", "name": text(tds[1][1]),
               "status": status[1] if status else "", "last": text(tds[0][1]),
               "city_count": int(count[1]) if count else len(cities), "cities": cities,
               "rank": text(tds[3][1]), "points": int(points) if points else None,
               "can_assign": "embassyAssignRanks" in tds[3][1], "own": "highlight" in attrs}


def stock(raw):
    """Members' resources: the table arrives empty and is filled by updateTemplateData
    (".avatar<ID> .gold": {"text": "50,95M", "tooltip": "50.951.268"}). Returns (rows, number of pages)."""
    result, pages = {}, 1
    for command, payload in _entries(raw):
        if command != "updateTemplateData" or not isinstance(payload, dict):
            continue
        pages = int(payload.get("sumPages") or 1)
        for key, val in payload.items():
            m = re.search(r"\.avatar(\d+)\s+\.(\w+)$", key)
            if not m:
                continue
            row = result.setdefault(m[1], {"id": m[1], "name": "", "values": [None] * 6})
            value = val.get("tooltip", val.get("text", "")) if isinstance(val, dict) else val
            if m[2] == "name":
                row["name"] = text(str(val.get("text", "") if isinstance(val, dict) else val))
            elif m[2] in RESOURCES:
                digits = re.sub(r"\D", "", str(value))
                row["values"][RESOURCES.index(m[2])] = int(digits) if digits else None
    if not result or any(all(v is None for v in row["values"]) for row in result.values()):
        raise ValueError("empty stock")
    return list(result.values()), pages


def _tables(html):
    return re.findall(r"<table\b[^>]*>(.*?)</table>", html, re.S | re.I)


def _int(cell):
    digits = re.sub(r"\D", "", text(cell))
    return int(digits) if digits else 0


def treaties(html):
    """One row per alliance with treaties, counting each kind (columns named by the game)."""
    rows = []
    for tbl in _tables(html):
        heads = [text(h) for h in re.findall(r"<th\b[^>]*>(.*?)</th>", tbl, re.S | re.I)]
        for cells in table(tbl):
            ally = re.search(r"allyId=(\d+)[^>]*>(.*?)</a>", cells[0], re.S)
            if not ally:
                continue
            counts = {heads[i]: _int(c) for i, c in enumerate(cells[1:], 1) if i < len(heads)}
            rows.append({"ally_id": ally[1], "tag": text(ally[2]),
                         "name": text(cells[0]).rsplit(" - [", 1)[0].strip(), "counts": counts})
    return rows


def troops(html):
    """Troops of each member: unit id (from the column's sort link) -> count; unit names in "units"."""
    players, names = {}, {}
    for tbl in _tables(html):
        cols = []
        for attrs, inner in re.findall(r"<th\b([^>]*)>(.*?)</th>", tbl, re.S | re.I)[1:]:
            unit = re.search(r"orderBy=(\d+)", inner)
            cols.append(unit[1] if unit else "")
            if unit:
                names[unit[1]] = _attrs(attrs).get("title", "")
        for cells in table(tbl):
            avatar = re.search(r"avatarId=(\d+)", cells[0])
            if not avatar:
                continue
            row = players.setdefault(avatar[1], {"id": avatar[1], "name": text(re.sub(r"<a\b[^>]*title=[^>]*>.*?</a>", "", cells[0])), "units": {}})
            for uid, cell in zip(cols, cells[1:]):
                if uid:
                    row["units"][uid] = _int(cell)
    rows = list(players.values())
    for row in rows:
        row["unit_names"] = names
    return rows


def offices(html):
    """Who holds each office (the selected option of each select on "Distribuir cargos")."""
    rows = []
    for form in outline(html):
        for sel in form["selects"]:
            chosen = next((o for o in sel["options"] if o["selected"]), None)
            if sel["name"] in ("diplomat", "general", "homeSecretary"):
                rows.append({"office": sel["name"], "id": chosen["value"] if chosen else "",
                             "name": chosen["label"] if chosen else "",
                             "candidates": [{"id": o["value"], "name": o["label"]} for o in sel["options"]]})
    return rows


def ranks(html):
    """Ranks ("Editar rank"): kind, name, description and the permissions ticked."""
    rows = []
    for row in re.findall(r"<tr\b[^>]*rowRanks[^>]*>(.*?)</tr>", html, re.S | re.I):
        cells = re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S | re.I)
        if len(cells) < 2:
            continue
        rid = re.search(r"rID=(\d+)|\[(\d+)\]", row)
        desc = re.search(r'<span class="smallFont">(.*?)</span>', cells[1], re.S)
        rows.append({"id": next(g for g in rid.groups() if g) if rid else "", "kind": text(cells[0]),
                     "name": text(re.sub(r"<span.*?</span>", "", cells[1], flags=re.S)),
                     "description": text(desc[1]) if desc else "",
                     "permissions": [_attrs(i).get("name") for i in re.findall(r"<input\b[^>]*>", row)
                                     if "checked" in _attrs(i)]})
    return rows


def listing(html):
    """Generic list (applications, attacks): data rows only -- header rows, spacer and message rows left out."""
    rows = []
    for tbl in _tables(html):
        heads = [text(h) for h in re.findall(r"<th\b[^>]*>(.*?)</th>", tbl, re.S | re.I)]
        for raw in re.findall(r"<tr\b[^>]*>(.*?)</tr>", tbl, re.S | re.I):
            cells = re.findall(r"<td\b([^>]*)>(.*?)</td>", raw, re.S | re.I)
            if len(cells) < 2 or "<input" in raw or any("colspan" in a for a, _ in cells):
                continue  # filters (radio buttons), spacer and message rows
            avatar = re.search(r"avatarId=(\d+)", raw)
            rows.append({"id": avatar[1] if avatar else "", "cells": [text(c) for _, c in cells], "columns": heads})
    return rows


PAGE_HTML_LIMIT = 200_000


def page_box(html):
    """The internal page as the game renders it to every member (the leaders may write HTML there)."""
    box = re.search(r'class="content allypage"[^>]*>(.*?)</div>\s*<div class="footer"', html, re.S)
    return box[1] if box else ""


def page_text(html):
    """What the internal page shows (rendered by the game), as plain text."""
    return text(page_box(html))


def page_source(html):
    """The editor of a page: its BBCode source and home page (what the game itself shows in the form)."""
    form = next((f for f in outline(html) if f["hidden"].get("function") == "editText"), None)
    if not form:
        raise ValueError("missing editor")
    area = next((t["value"] for t in form["textareas"] if t["name"] == "text"), None)
    home = next((t["value"] for t in form["texts"] if t["name"] == "homepage"), "")
    if area is None:
        raise ValueError("missing editor")
    return {"source": area, "homepage": home}


PARSERS = {"members": members, "applications": listing, "treaties": treaties, "troops": troops,
           "offices": offices, "ranks": ranks, "attacks": listing}


def _row_key(row):
    for name in ("office", "id", "ally_id"):
        if row.get(name):
            return row[name]
    return json.dumps(row, sort_keys=True)


def read_pages(client, location, view, expected=None, key=None):
    """Reads one section, following its own page links. An empty page counts only when the game says so."""
    key = key or next((k for k, v in VIEWS.items() if v == view), view)
    params = dict(location, view="embassy", activeTab=view) if view in TABS else dict(location, view=view)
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
        if key == "resources":
            page, total = stock(raw)
            if query is params:
                queue += [{**params, "page": str(n)} for n in range(1, min(total, 50))]
        else:
            page = list(PARSERS.get(key, members)(html))
        if not page:
            if EMPTY.search(text(html)) or key == "offices":
                continue
            raise ValueError("unconfirmed empty page")
        for row in page:
            rows[_row_key(row)] = row
        if key == "members":
            for q in queries(html, location):
                same = (q.get("view") == "embassy" and q.get("activeTab") == view) or q.get("view") == "diplomacyAllyMemberlist"
                for name in ("page", "pageNr", "pageNumber", "offset", "start"):
                    if same and q.get(name, "").isdigit():
                        queue.append({**params, **q, **location})
    if expected is not None and len(rows) != expected:
        raise ValueError("incomplete reading")
    return list(rows.values())


EDITOR_BLANK = "..."   # the game's editor opens with "..." instead of the saved text: the source is not readable there


def keep_known(rows, previous):
    """Where the editor shows only "...", keep the source last known (what the hub sent and the game confirmed)."""
    known = {r.get("type"): r for r in previous or [] if r.get("type") in ("interior", "exterior")}
    for row in rows:
        if row.get("type") in known and (row.get("source") or "").strip() == EDITOR_BLANK:
            row.update(source=known[row["type"]].get("source"), homepage=known[row["type"]].get("homepage", ""))
    return rows


def plain(source):
    """What a page shows, to look for it on the game's screen: no BBCode, no HTML (leaders may write either),
    no images, entities decoded, one space."""
    source = re.sub(r"\[img\].*?\[/img\]|\[img_[a-z]+\]", " ", source or "", flags=re.S | re.I)
    source = re.sub(r"\[/?(?:b|i|u|s|code|url|color|align|quote|spoiler)(?:=[^\]]*)?\]", " ", source, flags=re.I)
    return text(source)            # strips the HTML tags and decodes the entities, like the screen read


def read_texts(client, location, links, ally_id=""):
    """Internal page as members see it, the external page as anyone sees it (the alliance's public page, open to
    plain members too), and the source of each page whose editor this character may open."""
    html, _ = screen(client, dict(location, view="embassy", activeTab="tabEmbassyAllyPage"))
    box = page_box(html)
    rows = [{"type": "view", "text": text(box), "html": box[:PAGE_HTML_LIMIT]}]  # the hub cleans it before showing
    if ally_id:
        public, _ = screen(client, dict(location, view="allyPage", allyId=ally_id))
        box = page_box(public)
        rows.append({"type": "public", "text": text(box), "html": box[:PAGE_HTML_LIMIT]})
    for kind in ("interior", "exterior"):
        if kind in links:
            editor, _ = screen(client, dict(location, view="editAllyPage", type=kind))
            rows.append({"type": kind, **page_source(editor)})
    return rows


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
            if key == "pages":
                rows = keep_known(read_texts(client, location, data["links"], data.get("id")), (prev or {}).get("rows"))
            else:
                rows = read_pages(client, location, view, count, key)
            if key == "attacks":
                rows = [{**r, "direction": "in"} for r in rows]
                if OUTGOING in data["links"]:
                    rows += [{**r, "direction": "out"} for r in read_pages(client, location, OUTGOING, key="attacks")]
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


# 704: what the player confirmed on the hub, sent once. Each key: the Embassy link that grants it and the game's form.
ACTIONS = {
    "circular": ("sendIKMessage", ("Messages", "send")),
    "interior": ("interior", ("AllyScreen", "editText")),
    "exterior": ("exterior", ("AllyScreen", "editText")),
    "offices": ("embassyCharges", ("AllyScreen", "editPosts")),
    "rank": (None, ("AllyScreen", "giveRank")),          # granted per member (the rank link on the member list)
    "addrank": ("embassyEditRanks", ("AllyScreen", "addRank")),
    "ally": ("embassyEditAlly", ("AllyScreen", "edit")),
    "leader": ("embassyCommitAlliance", ("AllyScreen", "editLeader")),
}
OFFICES = ("diplomat", "general", "homeSecretary")
RANK_PERMISSIONS = ("opUpgrade", "opDegrade", "opKick", "opMail", "opStatus", "opMemberCity", "opTreaty")


def action_screen(key, location, data, inputs):
    if key == "circular":
        if not data.get("id"):
            raise ValueError("alliance id unknown")
        return dict(location, view="sendIKMessage", allyId=data["id"], msgType=51)
    if key in ("interior", "exterior"):
        return dict(location, view="editAllyPage", type=key)
    if key == "rank":
        return dict(location, view="embassyAssignRanks", **{"with": str(inputs.get("with") or "")})
    return dict(location, view=ACTIONS[key][0])


def pick_form(key, forms, data, inputs):
    """The game's form for this action, checked field by field; None when the screen is not the one we know."""
    action, function = ACTIONS[key][1]
    found = [f for f in forms if (f["hidden"].get("action"), f["hidden"].get("function")) == (action, function)]
    if len(found) != 1:
        return None
    form = found[0]
    areas = {t["name"] for t in form["textareas"]}
    if key == "circular" and not (form["hidden"].get("msgType") == "51" and form["hidden"].get("allyId") == data.get("id")
                                  and "content" in areas):
        return None
    if key in ("interior", "exterior") and not (form["hidden"].get("type") == key and "text" in areas):
        return None
    if key == "offices" and {s["name"] for s in form["selects"]} != set(OFFICES):
        return None
    if key == "rank" and form["hidden"].get("with") != str(inputs.get("with")):
        return None
    if key == "ally" and not ({"name", "tag"} <= {t["name"] for t in form["texts"]} and "shortdesc" in areas):
        return None
    if key == "addrank" and not ("rankName" in {t["name"] for t in form["texts"]}
                                 and "opForumRights" in {s["name"] for s in form["selects"]}):
        return None
    return form


def fill(key, form, inputs):
    """The fields to send: the game's hidden ones, what the player confirmed, the submit button."""
    fields = dict(form["hidden"])
    if key == "circular":
        fields["content"] = str(inputs.get("content") or "").strip()
        if not fields["content"]:
            raise ValueError("empty content")
    elif key in ("interior", "exterior"):
        fields.update(text=str(inputs.get("text") or ""), homepage=str(inputs.get("homepage") or ""), isPreview="0")
    elif key == "offices":
        for select in form["selects"]:
            wanted = str(inputs.get(select["name"]) or "")
            if wanted not in [o["value"] for o in select["options"]]:
                raise ValueError("choice not offered")
            fields[select["name"]] = wanted
    elif key == "rank":
        offered = [c["value"] for c in form["checks"] if c["name"] == "rID"]
        if str(inputs.get("rid")) not in offered:
            raise ValueError("rank not offered")
        fields["rID"] = str(inputs["rid"])
    elif key == "ally":
        language = next((s for s in form["selects"] if s["name"] == "language"), None)
        chosen = next((o["value"] for o in (language or {}).get("options", []) if o["selected"]), None)
        fields.update(name=str(inputs.get("name") or ""), tag=str(inputs.get("tag") or ""),
                      shortdesc=str(inputs.get("shortdesc") or ""))
        if chosen:
            fields["language"] = chosen
        if not fields["name"].strip() or not fields["tag"].strip():
            raise ValueError("empty name")
    elif key == "addrank":
        name = str(inputs.get("rank_name") or "").strip()
        offered = {c["name"] for c in form["checks"]}
        forum = next(s for s in form["selects"] if s["name"] == "opForumRights")
        if not name or str(inputs.get("forum") or "0") not in [o["value"] for o in forum["options"]]:
            raise ValueError("invalid rank")
        fields.update(rankName=name, opForumRights=str(inputs.get("forum") or "0"))
        if inputs.get("special"):
            if "opSpecialRank" not in offered:
                raise ValueError("special not offered")
            fields["opSpecialRank"] = "on"
        else:
            fields.update(opAutomatic="on", rautomatic=str(int(inputs.get("points") or 0)))
        for perm in inputs.get("permissions") or []:
            if perm not in RANK_PERMISSIONS or perm not in offered:
                raise ValueError("permission not offered")
            fields[perm] = "on"
    for button in form["submits"][:1]:
        if button["name"]:
            fields[button["name"]] = button["value"]
    return fields


def leader_link(html, leader):
    """The game's own "Deixar a liderança" request for the chosen member (commitAllianceConfirm('...'))."""
    for link in re.findall(r"commitAllianceConfirm\('([^']+)'\)", unescape(html)):
        q = {k: v[0] for k, v in parse_qs(urlsplit(link).query).items() if len(v) == 1}
        if (q.get("action"), q.get("function")) == ACTIONS["leader"][1] and q.get("leader") == str(leader):
            return q
    return None


def verify(key, client, location, data, inputs, fields):
    """Re-open the screen and compare with what was sent. True / False; the circular has no screen to compare."""
    if key == "circular":
        return None
    if key == "leader":
        try:
            _, now = discover(client, {"cities": [{"id": location["cityId"], "buildings": [
                {"building": "embassy", "position": location["position"], "level": 1}]}]})
        except ValueError:
            return False
        return ACTIONS["leader"][0] not in now["links"]
    html, _ = screen(client, action_screen(key, location, data, inputs))
    if key == "addrank":
        return any(r["name"] == fields["rankName"] for r in ranks(html))
    form = pick_form(key, outline(html), data, inputs)
    if form is None:
        return False
    if key in ("interior", "exterior"):
        saved = next((t["value"] for t in form["textareas"] if t["name"] == "text"), "")
        if saved.strip() != EDITOR_BLANK:
            return saved.replace("\r\n", "\n").strip() == fields["text"].replace("\r\n", "\n").strip()
        # the editor does not show the saved text: look for it where the game shows the page
        if key == "interior":
            shown, _ = screen(client, dict(location, view="embassy", activeTab="tabEmbassyAllyPage"))
        else:
            shown, _ = screen(client, dict(location, view="allyPage", allyId=data["id"]))
        wanted = plain(fields["text"])[:60]
        return (wanted in text(shown)) if wanted else None
    if key == "offices":
        return all(next((o["value"] for o in s["options"] if o["selected"]), None) == fields[s["name"]]
                   for s in form["selects"])
    if key == "rank":
        return any(c["name"] == "rID" and c["checked"] and c["value"] == fields["rID"] for c in form["checks"])
    if key == "ally":
        texts = {t["name"]: t["value"] for t in form["texts"]}
        return texts.get("name") == fields["name"] and texts.get("tag") == fields["tag"]
    return None


RESULT = {
    "circular": "Circular enviada à aliança.", "interior": "Página interna salva e conferida.",
    "exterior": "Página externa salva e conferida.", "offices": "Cargos distribuídos e conferidos.",
    "rank": "Estatuto atribuído e conferido.", "ally": "Dados da aliança salvos e conferidos.",
    "leader": "Liderança passada e conferida.", "addrank": "Estatuto criado e conferido.",
}
# After a confirmed action, the sections read again so the page shows the game as it is now.
AFTER = {"interior": "pages", "exterior": "pages", "offices": "offices", "rank": "members", "leader": "members",
         "addrank": "ranks"}


@register_runner(704)
class AllianceActionRunner(BaseRunner):
    """704: circular, pages, offices, a member's rank, alliance data, leadership -- confirmed on the hub, sent once."""

    def _store(self, ga, key, state):
        self.hub.patch_snapshot_base(ga, {"alliance_forms": {key: {**state, "at": int(time.time())}}})

    def execute(self, job):
        jid, aid, ga = job["job_id"], job["account_id"], job.get("game_account_id")
        inputs = job.get("inputs") or {}
        key = inputs.get("key")
        base = {"tag": inputs.get("alliance_tag"), "job": jid, "request": inputs.get("request")}
        if not ga or key not in ACTIONS or not inputs.get("alliance_tag"):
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
            self._store(ga, key, {**base, "stage": "error", "ok": False, "error": message})
            return RunnerResult(success=False, data={"error": message})

        try:
            location, data = discover(client, snapshot)
            if data["tag"] != inputs["alliance_tag"]:
                return refuse("A personagem não está mais nesta aliança. Nada foi enviado.")
            data["id"] = data["id"] or inputs.get("alliance_id") or ""
            link = ACTIONS[key][0]
            if link and link not in data["links"]:
                return refuse("A personagem não tem mais esta permissão na Embaixada. Nada foi enviado.")
            html, _ = screen(client, action_screen(key, location, data, inputs))
        except (ValueError, KeyError, IndexError, RequestException):
            return refuse("A Embaixada não abriu esta tela. Nada foi enviado.")
        forms = outline(html)
        if any(f["password"] for f in forms):
            return refuse("O jogo pede a senha nesta tela; o hub não digita senhas. Nada foi enviado.")
        if key == "leader":
            if str(inputs.get("confirm_tag") or "").strip("[] ") != data["tag"]:
                return refuse("Confirmação da tag não confere. Nada foi enviado.")
            request = leader_link(html, inputs.get("leader"))
            if request is None:
                return refuse("O membro escolhido não aparece entre os líderes possíveis. Nada foi enviado.")
            method, fields = "GET", request
        else:
            form = pick_form(key, forms, data, inputs)
            if form is None:
                self.log(jid, "warn", "Formulários na tela: " + json.dumps(
                    [{"hidden": sorted(f["hidden"]), "fields": [x["name"] for x in f["texts"] + f["selects"] + f["checks"]]}
                     for f in forms])[:1500])
                return refuse("A tela do jogo não tem o formulário esperado. Nada foi enviado.")
            try:
                fields = fill(key, form, inputs)
            except ValueError:
                return refuse("O que foi confirmado não cabe no formulário do jogo. Nada foi enviado.")
            method = "POST"
        payload = {**fields, "actionRequest": client._action_request, "ajax": "1"}
        parsed, sent = {}, None
        try:
            options = {"params": payload} if method == "GET" else {"data": payload}
            answer = client._request(method, client._server_url, headers=dict(AJAX_HEADERS), timeout=30,
                                     allow_redirects=False, once=True, **options)
            sent = answer.status_code in (200, 302)
            try:
                parsed = client.ajax_parser.parse_response(answer.json())
            except ValueError:
                parsed = {}
            if parsed.get("new_action_request"):
                client._action_request = parsed["new_action_request"]
        except Exception as exc:  # noqa: BLE001 - it may have reached the game: never repeat, report
            self.log(jid, "warn", f"Sem resposta do jogo ({type(exc).__name__}). Não será repetido.")
        self.log(jid, "warn", f"Enviado ao jogo: {key} (uma vez, sem repetir).")
        errors = [e for e in parsed.get("errors", []) if e]
        ok, result = False, "O jogo não confirmou. Confira no jogo antes de repetir."
        if errors:
            result = "O jogo recusou: " + "; ".join(errors)[:300]
        elif sent:
            try:
                checked = verify(key, client, location, data, inputs, fields)
            except (ValueError, KeyError, IndexError, RequestException):
                checked = False
            ok = parsed.get("success_feedback", False) if checked is None else checked
            if ok:
                result = RESULT[key]
        self.save_game_client(ga, client)
        if ok and key in AFTER:
            sent_page = ({"type": key, "source": fields["text"], "homepage": fields.get("homepage", "")}
                         if key in ("interior", "exterior") else None)
            self._refresh_section(client, ga, snapshot, location, data, AFTER[key], sent_page)
        self._store(ga, key, {**base, "stage": "sent", "ok": ok, "result": result})
        self.log(jid, "info" if ok else "warn", result)
        return RunnerResult(success=True, data={"ok": ok, "result": result})

    def _refresh_section(self, client, ga, snapshot, location, data, section, sent=None):
        """Read the changed section again and keep the rest of the last reading."""
        old = dict(snapshot.get("base_snapshot", {}).get("embassy") or {})
        if old.get("tag") != data["tag"]:
            return
        try:
            if section == "pages":
                previous = [r for r in (old.get("sections", {}).get("pages") or {}).get("rows") or []
                            if not sent or r.get("type") != sent.get("type")] + ([sent] if sent else [])
                rows = keep_known(read_texts(client, location, data["links"], data.get("id")), previous)
            else:
                rows = read_pages(client, location, VIEWS[section], key=section)
        except (ValueError, KeyError, IndexError, RequestException):
            return
        sections = dict(old.get("sections") or {})
        sections[section] = {"at": int(time.time()), "rows": rows}
        self.hub.patch_snapshot_base(ga, {"embassy": {**old, "sections": sections}})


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
        location, data = discover(client, snapshot)
        first = client.session.get(client._server_url, params=dict(location, view="embassy"), timeout=20,
                                   allow_redirects=False).text
        for tab in ("tabEmbassyMembers",):  # member pages: the links to the next pages live on the members tab
            first += client.session.get(client._server_url, params=dict(location, view="embassy", activeTab=tab),
                                        timeout=20, allow_redirects=False).text
        wanted, seen, done = [], set(), 0
        own_page = [dict(view="allyPage", allyId=data["id"])] if data.get("id") else []  # the public page, as anyone sees it
        for q in [*own_page, *CAPTURE_EXTRA, *queries(_decoded(first), location)]:
            q = {k: v for k, v in q.items() if k not in ("cityId", "position", "currentCityId")}
            marker = tuple(sorted(q.items()))
            view = q.get("view", "")
            if not (view.startswith("embassy") or view in ("sendIKMessage", "editAllyPage", "diplomacyAllyMemberlist")
                    or q in own_page):
                continue
            if view == "sendIKMessage" and "receiverId" in q:   # one message form per player: same screen, no news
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
