#!/usr/bin/env python3
"""Publish a folder as an AgenTack site. Standard library only (Python 3.8+).

    export AGENTACK_API_BASE_URL=http://localhost:8000      # default
    export AGENTACK_API_KEY=ap_...                          # from `agentack create-key`

    python3 examples/publish_folder.py examples/sample-site                  # new site
    python3 examples/publish_folder.py examples/sample-site --update SITE_ID # replace a site
    python3 examples/publish_folder.py examples/sample-site --json           # print the request body only

The folder becomes the request body {"files": [{"path", "content", "encoding"}]}. The rules match
the dashboard's "Publish a folder": the folder's own name is dropped from paths, hidden files and
files with other extensions are skipped (and listed), text files go as utf8 when they decode
cleanly, everything else as base64. The server stays the judge of the limits.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ALLOWED = {"html", "css", "js", "svg", "png", "jpg", "jpeg", "webp", "ico", "txt", "json"}
TEXT = {"html", "css", "js", "svg", "txt", "json"}


def build_payload(folder):
    """Return ({"files": [...]}, skipped) for a folder. skipped is a list of (path, reason)."""
    root = Path(folder)
    if not root.is_dir():
        raise SystemExit(f"error: {folder} is not a folder")
    files, skipped = [], []
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = path.relative_to(root).as_posix()
        if any(part.startswith(".") for part in rel.split("/")):
            skipped.append((rel, "hidden"))
            continue
        ext = path.suffix.lower().lstrip(".")
        if ext not in ALLOWED:
            skipped.append((rel, "extension not allowed"))
            continue
        data = path.read_bytes()
        if ext in TEXT:
            try:
                files.append({"path": rel, "content": data.decode("utf-8"), "encoding": "utf8"})
                continue
            except UnicodeDecodeError:
                pass
        files.append({"path": rel, "content": base64.b64encode(data).decode("ascii"), "encoding": "base64"})
    return {"files": files}, skipped


def send(method, url, key, payload):
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method=method,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.load(resp)
    except urllib.error.HTTPError as err:
        try:
            return err.code, json.load(err)
        except ValueError:
            return err.code, {"error": {"code": "http_error", "message": err.reason}}
    except urllib.error.URLError as err:
        raise SystemExit(f"error: cannot reach {url}: {err.reason}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Publish a folder as an AgenTack site.")
    parser.add_argument("folder", help="folder with an index.html at its top level")
    parser.add_argument("--update", metavar="SITE_ID", help="replace this site instead of creating one")
    parser.add_argument("--json", action="store_true", help="print the request body and send nothing")
    args = parser.parse_args(argv)

    payload, skipped = build_payload(args.folder)
    for rel, why in skipped:
        print(f"skipped {rel} ({why})", file=sys.stderr)
    if not any(f["path"] == "index.html" for f in payload["files"]):
        raise SystemExit("error: the folder needs an index.html at its top level")
    if args.json:
        json.dump(payload, sys.stdout)
        sys.stdout.write("\n")
        return 0

    key = (os.environ.get("AGENTACK_API_KEY") or os.environ.get("AGENTPAGES_API_KEY", ""))
    if not key:
        raise SystemExit("error: set AGENTACK_API_KEY (create one with `agentack create-key --name me`)")
    base = (os.environ.get("AGENTACK_API_BASE_URL") or os.environ.get("AGENTPAGES_API_BASE_URL") or "http://localhost:8000").rstrip("/")
    if args.update:
        status, body = send("PUT", f"{base}/v1/sites/{args.update}", key, payload)
    else:
        status, body = send("POST", f"{base}/v1/sites", key, payload)
    if status >= 400:
        err = body.get("error", {})
        print(f"error: HTTP {status} {err.get('code', '')}: {err.get('message', '')}", file=sys.stderr)
        return 1
    verb = "Updated" if args.update else "Published"
    print(f"{verb}: {body['url']}")
    print(f"id {body['id']}  version {body['version']}  ({len(payload['files'])} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
