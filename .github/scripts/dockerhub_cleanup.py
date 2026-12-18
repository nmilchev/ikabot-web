#!/usr/bin/env python3
"""Prune stale Docker Hub tags to stop unbounded storage growth (N-79).

Every push to main used to create 3-4 *permanent* tags per component
(latest, X.Y.Z, vX.Y.Z, sha-XXXXXXX) — the metadata-action config in
docker-publish.yml has since been trimmed to only create `latest` and
`vX.Y.Z` going forward, but the historical tags already published (240+
on the hub repo alone, ~248 on agent, ~21 on supervisor) are still
sitting there. Nothing in this codebase resolves images by sha-tag or by
the bare (no "v" prefix) version tag — apps/notes/services.py's
get_registry_release() strips an optional leading "v" from whatever tag
name it finds, so it works with either form, and only "vX.Y.Z" is kept
going forward.

Safe by design:
- Defaults to a dry run (only prints what WOULD be deleted). Pass
  --execute to actually delete.
- Never touches `latest` or any tag that looks like a release version
  (optionally "v"-prefixed X.Y.Z). Only sha-<commit> tags and the
  redundant bare X.Y.Z duplicates (where the "v"-prefixed twin also
  exists) are deletion candidates.
- Aborts with a clear, non-zero-exit error (no partial deletes) if
  login fails or a response doesn't look like what's expected — it
  never guesses its way past an unexpected API response.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time

import requests

HUB_API = "https://hub.docker.com/v2"
REGISTRY = "https://registry-1.docker.io/v2"
REGISTRY_AUTH = "https://auth.docker.io/token"
VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
REPOSITORIES = [
    "blackoneal/ikabot-web-hub",
    "blackoneal/ikabot-web-agent",
    "blackoneal/ikabot-web-supervisor",
]


def login(username: str, password: str) -> str:
    resp = requests.post(
        f"{HUB_API}/users/login/",
        json={"username": username, "password": password},
        timeout=15,
    )
    if resp.status_code != 200:
        raise SystemExit(
            f"Docker Hub login failed ({resp.status_code}): {resp.text[:300]}"
        )
    token = resp.json().get("token")
    if not token:
        raise SystemExit("Docker Hub login response had no token — aborting, not guessing.")
    return token


def list_tags(repository: str, token: str) -> list[dict]:
    tags: list[dict] = []
    url = f"{HUB_API}/repositories/{repository}/tags/"
    params = {"page_size": 100}
    headers = {"Authorization": f"JWT {token}"}
    while url:
        resp = requests.get(url, params=params, headers=headers, timeout=15)
        if resp.status_code != 200:
            raise SystemExit(
                f"Failed to list tags for {repository} ({resp.status_code}): {resp.text[:300]}"
            )
        payload = resp.json()
        tags.extend(payload.get("results") or [])
        url = payload.get("next")
        params = None  # `next` already carries the query string
    return tags


def delete_tag(repository: str, tag: str, token: str) -> None:
    resp = requests.delete(
        f"{HUB_API}/repositories/{repository}/tags/{tag}/",
        headers={"Authorization": f"JWT {token}"},
        timeout=15,
    )
    if resp.status_code not in (200, 202, 204):
        raise SystemExit(
            f"Failed to delete {repository}:{tag} ({resp.status_code}): {resp.text[:300]}"
        )


def _version_key(name: str) -> tuple[int, int, int]:
    found = VERSION_RE.fullmatch(name)
    return tuple(int(part) for part in found.groups()) if found else (-1, -1, -1)


def classify(tag_names: set[str], keep_last: int | None = None, keep_extra: set[str] | None = None) -> tuple[set[str], set[str]]:
    """Return (keep, delete) tag names.

    Keep: "latest" and every "vX.Y.Z" version tag -- or, with keep_last (N-358), only the newest keep_last
    "vX.Y.Z" tags plus the ones in keep_extra (versions still running somewhere).
    Delete: "sha-*" tags, and bare "X.Y.Z" tags whose "vX.Y.Z" twin is
    also present (the exact-duplicate case) — a bare version tag with
    no "v"-prefixed twin is left alone, since we can't tell whether
    something external still depends on that exact name.
    """
    keep_extra = keep_extra or set()
    newest: set[str] = set()
    if keep_last is not None:
        versions = sorted((n for n in tag_names if n.startswith("v") and VERSION_RE.fullmatch(n)), key=_version_key, reverse=True)
        newest = set(versions[:max(0, keep_last)])
    keep: set[str] = set()
    delete: set[str] = set()
    for name in tag_names:
        if name == "latest":
            keep.add(name)
        elif name.startswith("sha-"):
            delete.add(name)
        elif name.startswith("v") and VERSION_RE.fullmatch(name):
            if keep_last is None or name in newest or name in keep_extra:
                keep.add(name)
            else:
                delete.add(name)
        elif VERSION_RE.fullmatch(name):
            if f"v{name}" in tag_names:
                delete.add(name)
            else:
                keep.add(name)
        else:
            keep.add(name)  # unknown pattern — never delete something we don't recognise
    return keep, delete


def _digests(tag: dict) -> list[str]:
    """The image index of a tag first, then the image of each platform under it."""
    out = [tag["digest"]] if tag.get("digest") else []
    out += [i["digest"] for i in tag.get("images") or [] if isinstance(i, dict) and i.get("digest")]
    return out


def digests_to_delete(tags: list[dict], deleted: set[str]) -> list[str]:
    """N-358: the images (digests) of the deleted tags that no kept tag still points to, each index before the platform
    images under it. Deleting a tag leaves its images stored and counted in the repository size; they go only when
    their manifests are deleted by digest."""
    kept = {d for t in tags if t.get("name") not in deleted for d in _digests(t)}
    out: list[str] = []
    for tag in tags:
        if tag.get("name") in deleted:
            out += [d for d in _digests(tag) if d not in kept and d not in out]
    return out


def registry_token(repository: str, username: str, password: str) -> str:
    resp = requests.get(REGISTRY_AUTH, params={"service": "registry.docker.io",
                                               "scope": f"repository:{repository}:pull,push,delete"},
                        auth=(username, password), timeout=15)
    if resp.status_code != 200 or not resp.json().get("token"):
        raise SystemExit(f"Registry token for {repository} refused ({resp.status_code}): {resp.text[:200]}")
    return resp.json()["token"]


def delete_manifest(repository: str, digest: str, token: str) -> str:
    """Delete one untagged image. Returns "deleted", or why it stayed (a failure here never stops the run: the
    registry may still be removing the tag, or another image references it)."""
    resp = requests.delete(f"{REGISTRY}/{repository}/manifests/{digest}",
                           headers={"Authorization": f"Bearer {token}"}, timeout=30)
    if resp.status_code in (200, 202, 204):
        return "deleted"
    return f"kept ({resp.status_code})"


def read_keep_file(path: str) -> dict[str, set[str]]:
    """'repository:tag' per line ('#' comments): versions still running somewhere, never deleted."""
    keep: dict[str, set[str]] = {}
    if not path or not os.path.exists(path):
        return keep
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.split("#", 1)[0].strip()
            if ":" in line:
                repository, tag = line.rsplit(":", 1)
                keep.setdefault(repository.strip(), set()).add(tag.strip())
    return keep


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="Actually delete (default: dry run)")
    parser.add_argument("--repository", action="append", dest="repositories", help="Limit to one repo (repeatable)")
    parser.add_argument("--sleep", type=float, default=0.3, help="Seconds between delete calls (rate-limit friendly)")
    parser.add_argument("--keep-last", type=int, default=None, help="Keep only the newest N vX.Y.Z tags per repo (N-358)")
    parser.add_argument("--keep-file", default="", help="File of repository:tag lines never deleted (versions in use)")
    args = parser.parse_args()

    username = os.environ.get("DOCKERHUB_USERNAME", "")
    password = os.environ.get("DOCKERHUB_TOKEN", "")
    if not username or not password:
        raise SystemExit("DOCKERHUB_USERNAME / DOCKERHUB_TOKEN must be set in the environment.")

    token = login(username, password)

    repos = args.repositories or REPOSITORIES
    in_use = read_keep_file(args.keep_file)
    grand_total_kept = 0
    grand_total_deleted = 0

    for repository in repos:
        tags = list_tags(repository, token)
        tag_names = {t["name"] for t in tags}
        keep, delete = classify(tag_names, args.keep_last, in_use.get(repository))

        print(f"\n=== {repository} ===")
        print(f"total tags: {len(tag_names)} | keep: {len(keep)} | delete: {len(delete)}")
        grand_total_kept += len(keep)
        grand_total_deleted += len(delete)

        for name in sorted(delete):
            if args.execute:
                delete_tag(repository, name, token)
                print(f"  deleted {name}")
                time.sleep(args.sleep)
            else:
                print(f"  would delete {name}")

        # N-358: the images of those tags too -- without this the repository keeps their size
        digests = digests_to_delete(tags, delete)
        print(f"images to delete: {len(digests)}")
        if args.execute and digests:
            registry = registry_token(repository, username, password)
            for digest in digests:
                print(f"  image {digest[:19]}: {delete_manifest(repository, digest, registry)}")
                time.sleep(args.sleep)

    mode = "EXECUTED" if args.execute else "DRY RUN"
    print(f"\n[{mode}] total kept: {grand_total_kept} | total {'deleted' if args.execute else 'to delete'}: {grand_total_deleted}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
