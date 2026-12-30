"""Assemble or verify a local replay-only release. No upload or remote writes."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from evals.compare.__main__ import validate
from evals.compare.runs import approved_replay, read_run
from evals.dataset import REVISION
from ingestion.corpus import COMMIT, ROOT
from retrieval.encoders import FIXTURE

WEB = ROOT / "apps/web"
RELEASES = ROOT / "data/releases"
ROUTES = ("", "chat", "architecture", "about", "benchmarks", "sources")
CONFIG = (
    "Dockerfile",
    ".dockerignore",
    "pyproject.toml",
    "uv.lock",
    "apps/api/starters.json",
    "retrieval/indexes.json",
    "apps/web/package.json",
    "apps/web/package-lock.json",
    "apps/web/next.config.ts",
    ".vercelignore",
    "vercel.json",
    "render.yaml",
    "supabase/config.toml",
)
PRIVATE_NAME = re.compile(
    r"^\.env|^\.secrets$|\.(pem|key|p12|pfx|log)$|^credentials.*\.json$|^service-account.*\.json$"
    r"|^sourcebound-.*\.json$|held-?out|^plain-words\.json$|^pointed-out\.json$",
    re.IGNORECASE,
)
SECRET = re.compile(
    r"AIza[0-9A-Za-z_-]{35}|\bgsk_[0-9A-Za-z]{40,}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|postgres(?:ql)?://[^\s\"'/:@]+:[^\s\"'@]+@"
)
PUBLIC = {"providers": False, "corrective": False, "allowlist": "starters"}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def files(folder):
    return {
        p.relative_to(folder).as_posix(): sha(p) for p in sorted(folder.rglob("*")) if p.is_file()
    }


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def reports(root):
    # Next writes route HTML and router data alongside the public reports.
    return {p: digest for p, digest in files(root / "benchmarks").items() if p.endswith(".json")}


def check_replays(root):
    # A JSON file in public/ is not proof that its answer was approved.
    folder = root / "replays"
    for name in files(folder):
        match = re.fullmatch(r"(D[0-9]{2})-([ABC])\.json", name)
        if not match:
            raise ValueError("Unexpected replay file")
        data = json.loads((folder / name).read_text(encoding="utf8"))
        run, checkpoints = read_run(data["run_id"])
        approved = approved_replay(run, checkpoints, *match.groups())
        if fingerprint(data) != fingerprint(approved):
            raise ValueError("Replay differs from reviewed evidence")


def run(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def inventory(site, *, live=False):
    if not all((site / route / "index.html").is_file() for route in ROUTES):
        raise ValueError("Incomplete static site")
    enabled = "Ask live" in (site / "index.html").read_text(encoding="utf8")
    if live and not enabled:
        raise ValueError("Missing pilot frontend")
    if not live and enabled:
        raise ValueError("Refusing a live-enabled frontend")
    if sha(site / "FASTAPI-LICENSE.txt") != sha(ROOT / "fixtures/FASTAPI-LICENSE"):
        raise ValueError("Missing FastAPI license")
    for path in site.rglob("*"):
        if path.is_symlink() or PRIVATE_NAME.search(path.name):
            raise ValueError("Unexpected release file")
        # Read as Latin-1 so a key inside any kind of file is noticed. The error never repeats it.
        if path.is_file() and SECRET.search(path.read_text(encoding="latin-1")):
            raise ValueError("A release file contains what looks like a key")
    return files(site)


def archive_name(record):
    return record["source_commit"][:10] + "-" + fingerprint(record)[:12]


def verify(folder):
    record = json.loads((folder / "release.json").read_text(encoding="utf8"))
    content = inventory(folder / "site")
    check_replays(folder / "site")
    if (
        record["schema"] != 1
        or not re.fullmatch(r"sha256:[a-f0-9]{64}", record["api_image"])
        or folder.name != archive_name(record)
        or record["configuration"] != {p: sha(ROOT / p) for p in CONFIG}
        or record["migration_sha256"] != fingerprint(files(ROOT / "supabase/migrations"))
        or record["fastapi_commit"] != COMMIT
        or record["mode"] != "replay"
        or record["api_public"] != PUBLIC
        or record["site_sha256"] != fingerprint(content)
        or record["reports"] != reports(folder / "site")
        or record["reports"] != reports(WEB / "public")
        or record["released_examples"] != files(folder / "site/replays")
        or record["released_examples"] != files(WEB / "public/replays")
        or record["corpus"] != REVISION
        or record["encoder"] != FIXTURE
        or record["starter_sha256"] != sha(ROOT / "fixtures/walkthrough.json")
        or record["manifest_sha256"] != sha(ROOT / "fixtures/manifest.json")
    ):
        raise ValueError("Incompatible release or changed archive")
    return record


def verified_image(folder):
    image = verify(folder)["api_image"]
    if run("docker", "image", "inspect", "--format", "{{.Id}}", image) != image:
        raise ValueError("Missing matching API image")
    return image


def build_web(api_origin=""):
    validate()
    check_replays(WEB / "public")
    for name in ("manifest", "walkthrough"):
        data = json.loads((ROOT / f"fixtures/{name}.json").read_text(encoding="utf8"))
        if data["revision"] != REVISION:
            raise ValueError("Incompatible artifact revision")
    env = {
        **os.environ,
        "NEXT_PUBLIC_API_ORIGIN": api_origin,
        "SOURCEBOUND_RECORD_BUILD": "1" if api_origin else "0",
        "NEXT_TELEMETRY_DISABLED": "1",
    }
    for command in (
        ["node_modules/next/dist/bin/next", "build", "--webpack"],
        ["scripts/export-paths.mts"],
    ):
        subprocess.run(["node", *command], cwd=WEB, env=env, check=True)
    site = WEB / ("dist" if api_origin else "out")
    content = inventory(site, live=bool(api_origin))
    if reports(site) != reports(WEB / "public"):
        raise ValueError("Benchmark changed during export")
    return site, content


def assemble():
    site, content = build_web()
    manifest = json.loads((ROOT / "fixtures/manifest.json").read_text(encoding="utf8"))
    source = run("git", "rev-parse", "HEAD")
    image = run("docker", "build", "--quiet", "--tag", "sourcebound-api:phase6", ".")
    image_id = run("docker", "image", "inspect", "--format", "{{.Id}}", image)
    record = {
        "schema": 1,
        "mode": "replay",
        "source_commit": source,
        "dirty": bool(run("git", "status", "--porcelain")),
        "site_sha256": fingerprint(content),
        "api_image": image_id,
        "api_public": PUBLIC,
        "configuration": {p: sha(ROOT / p) for p in CONFIG},
        "migration_sha256": fingerprint(files(ROOT / "supabase/migrations")),
        "fastapi_commit": COMMIT,
        "corpus": REVISION,
        "encoder": FIXTURE,
        "indexed_pages": len(manifest["documents"]),
        "passages": sum(page["chunks"] for page in manifest["documents"]),
        "manifest_sha256": sha(ROOT / "fixtures/manifest.json"),
        "starter_sha256": sha(ROOT / "fixtures/walkthrough.json"),
        "starter_mode": "recorded fixture",
        "released_examples": files(site / "replays"),
        "reports": reports(site),
    }
    folder = RELEASES / archive_name(record)
    if folder.exists():
        verify(folder)
        print("Already assembled", folder)
        return
    folder.mkdir(parents=True, exist_ok=False)
    shutil.copytree(site, folder / "site")
    (folder / "release.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf8")
    verify(folder)
    print("Local release candidate", folder)
    if record["dirty"]:
        print("Uncommitted source. Rebuild from a clean checkout before publication.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["assemble", "verify"])
    parser.add_argument("folder", type=Path, nargs="?")
    args = parser.parse_args()
    if args.command == "assemble":
        assemble()
    elif args.folder:
        print("Verified", args.folder, verified_image(args.folder))
    else:
        parser.error("verify needs the archived directory")


if __name__ == "__main__":
    main()
