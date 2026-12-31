"""Build a separate pilot frontend, note a release or check readiness without a question."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from apps.api.contracts import Documents
from ingestion.corpus import ROOT
from retrieval.encoders import FIXTURE, PREFERRED
from retrieval.indexes import INDEXES
from scripts.release import RELEASES, build_web, fingerprint, inventory

NOTES = RELEASES / "notes"


def origin(value):
    if not re.fullmatch(r"https?://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?", value):
        raise ValueError("Use an exact HTTPS origin or HTTP loopback origin without a path")
    url = urlsplit(value)
    if url.port == 0 or (url.scheme == "http" and url.hostname not in {"localhost", "127.0.0.1"}):
        raise ValueError("Only local loopback origins may use HTTP")
    return value


def configuration(api):
    settings = json.loads((ROOT / "vercel.json").read_text(encoding="utf8"))
    # Only the public replay site follows main. A pilot is always published separately.
    settings["git"]["deploymentEnabled"] = False
    settings.update(buildCommand="", installCommand="", outputDirectory="public")
    headers = settings["headers"][0]["headers"]
    policy = next(item for item in headers if item["key"] == "Content-Security-Policy")
    prefix = "connect-src 'self';"
    if not policy["value"].startswith(prefix):
        raise ValueError("Check the replay site's connection policy before preparing a pilot")
    policy["value"] = f"connect-src 'self' {origin(api)};" + policy["value"][len(prefix) :]
    return settings


def build(api):
    settings = configuration(api)
    site, content = build_web(api)
    folder = ROOT / "data/pilots" / fingerprint([content, settings])[:16]
    folder.mkdir(parents=True, exist_ok=False)
    shutil.copytree(site, folder / "public")
    if inventory(folder / "public", live=True) != content:
        raise ValueError("Pilot export changed during copy")
    (folder / "vercel.json").write_text(json.dumps(settings, indent=2) + "\n", encoding="utf8")
    print("Local pilot export", folder)


def committed(commit, path):
    return subprocess.check_output(["git", "show", f"{commit}:{path}"], cwd=ROOT)


def describe(commit, api, web):
    """Read one release from Git, so an older one can be described without checking it out."""
    if not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise ValueError("Use the full commit")
    names = subprocess.check_output(
        ["git", "ls-tree", "--name-only", commit, "supabase/migrations/"], cwd=ROOT, text=True
    ).split()
    return {
        "schema": 1,
        "commit": commit,
        "api_origin": origin(api),
        "web_origin": origin(web),
        "index": json.loads(committed(commit, "retrieval/indexes.json"))[PREFERRED],
        "migrations": {
            Path(name).name: hashlib.sha256(committed(commit, name)).hexdigest()
            for name in sorted(names)
            if name.endswith(".sql")
        },
    }


def to_apply(old, new):
    """List the migrations a newer release adds. An applied one may never change or disappear."""
    changed = [name for name, sha in old.items() if new.get(name) != sha]
    if changed:
        raise ValueError("Already applied migrations changed: " + ", ".join(changed))
    added = [name for name in new if name not in old]
    if old and any(name < max(old) for name in added):
        raise ValueError("A new migration sorts before one that is already applied")
    return added


def note(commit, api, web, previous=None):
    """Save which parts belong together. The file is ignored by Git and holds no secret."""
    record = describe(commit, api, web)
    old = json.loads(previous.read_text(encoding="utf8")) if previous else None
    if old:
        record["previous"] = old["commit"]
        record["apply_first"] = to_apply(old["migrations"], record["migrations"])
        record["index_changed"] = old["index"] != record["index"]
    NOTES.mkdir(parents=True, exist_ok=True)
    path = NOTES / f"{commit[:10]}-{fingerprint(record)[:12]}.json"
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf8")
    print("Release note", path)
    if old:
        print("Apply first:", ", ".join(record["apply_first"]) or "nothing")
        print("Index:", "changed, publish it first" if record["index_changed"] else "unchanged")
    return record


def probe(client, web, *, beta=False, check_allowance=False):
    def check(response):
        response.raise_for_status()
        if response.headers.get("access-control-allow-origin") != web:
            raise ValueError("Origin was not allowed by the pilot")
        return response

    ready = check(client.get("/ready", headers={"Origin": web}))
    exposed = {
        h.strip() for h in ready.headers.get("access-control-expose-headers", "").lower().split(",")
    }
    if (
        ready.json().get("status") != "ready"
        or ready.headers.get("x-sourcebound-access") != "pilot"
        or not {"x-sourcebound-access", "x-request-id"} <= exposed
    ):
        raise ValueError("No ready private pilot at this origin")
    if beta and (
        ready.headers.get("x-sourcebound-feedback") != "enabled"
        or "x-sourcebound-feedback" not in exposed
    ):
        raise ValueError("Individual invitations and feedback are unavailable")
    response = check(client.get("/api/v1/documents", headers={"Origin": web}))
    docs = Documents.model_validate(response.json())
    manifest = json.loads((ROOT / "fixtures/manifest.json").read_text(encoding="utf8"))
    if (
        docs.revision not in {rev for name, rev in INDEXES.items() if name != FIXTURE}
        or len(docs.documents) != len(manifest["documents"])
        or {doc.id: doc.url for doc in docs.documents}
        != {doc["id"]: doc["url"] for doc in manifest["documents"]}
        or {doc.id: doc.chunks for doc in docs.documents}
        != {doc["id"]: doc["chunks"] for doc in manifest["documents"]}
    ):
        raise ValueError("Unexpected semantic index or document list")
    routes = [("/api/v1/query/stream", "POST")]
    if beta:
        routes.append(("/api/v1/feedback", "POST"))
        if check_allowance:
            routes.append(("/api/v1/allowance", "GET"))
    for route, method in routes:
        headers = ["authorization", "content-type"] if method == "POST" else ["authorization"]
        preflight = check(
            client.options(
                route,
                headers={
                    "Origin": web,
                    "Access-Control-Request-Method": method,
                    "Access-Control-Request-Headers": ",".join(headers),
                },
            )
        )
        allowed = preflight.headers.get("access-control-allow-headers", "").lower().split(",")
        methods = preflight.headers.get("access-control-allow-methods", "").split(",")
        if not set(headers) <= {h.strip() for h in allowed} or method not in {
            m.strip() for m in methods
        }:
            raise ValueError(f"Browser access unavailable for {route}")
    return docs.revision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("build", "note", "probe"))
    parser.add_argument("--api-origin", type=origin, required=True)
    parser.add_argument("--web-origin", type=origin)
    parser.add_argument("--commit", help="Full commit of the release to note")
    parser.add_argument("--previous", type=Path, help="Note of the release that is running now")
    args = parser.parse_args()
    if args.command == "note":
        if not args.commit or not args.web_origin:
            parser.error("note requires --commit and --web-origin")
        note(args.commit, args.api_origin, args.web_origin, args.previous)
    elif args.command == "build":
        build(args.api_origin)
    elif args.web_origin:
        with httpx.Client(base_url=args.api_origin, timeout=75, trust_env=False) as client:
            print("Pilot readiness, catalog and CORS passed", probe(client, args.web_origin))
    else:
        parser.error("probe requires --web-origin")


if __name__ == "__main__":
    main()
