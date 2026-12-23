"""Find the databases, and keep them current from GitHub Releases.

Layout of the data folder (outside any synced folder):
    <data>/builds/<build_id>/forti-core.db, forti-admin.db, forti-datasheets.db, build_info.json
    <data>/current.json   -> {"build_id": ...}
    <data>/state.json     -> last check time, last error

A new build is downloaded next to the old one and ``current.json`` is switched
atomically, so a running server keeps its open files until it reopens.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path

from platformdirs import user_data_dir

REPO = os.environ.get("FORTI_SE_REPO", "ZYQ9/forti-se-mcp")
TAG = os.environ.get("FORTI_SE_RELEASE_TAG", "db-latest")
CHECK_EVERY = 24 * 3600
FILES = ("forti-core.db", "forti-admin.db", "forti-datasheets.db")
_lock = threading.Lock()


def data_dir() -> Path:
    d = Path(os.environ.get("FORTI_SE_DATA_DIR") or user_data_dir("forti-se-mcp", False))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _write(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.replace(tmp, path)


def db_dir() -> Path | None:
    env = os.environ.get("FORTI_SE_DB_DIR")
    if env:
        return Path(env)
    cur = _read(data_dir() / "current.json").get("build_id")
    if cur and (data_dir() / "builds" / cur / "forti-core.db").exists():
        return data_dir() / "builds" / cur
    return None


def status() -> dict:
    if os.environ.get("FORTI_SE_DB_DIR"):
        return {"mode": "fixed folder (FORTI_SE_DB_DIR); automatic updates off"}
    st = _read(data_dir() / "state.json")
    st["mode"] = f"managed; updates from github.com/{REPO} release '{TAG}'"
    st["current_build"] = _read(data_dir() / "current.json").get("build_id")
    return st


def _url(name: str) -> str:
    return f"https://github.com/{REPO}/releases/download/{TAG}/{name}"


def update(force: bool = False) -> dict:
    """Download a newer build if there is one. Safe to call from several threads."""
    if os.environ.get("FORTI_SE_DB_DIR"):
        return {"skipped": "FORTI_SE_DB_DIR is set"}
    import logging

    import httpx

    logging.getLogger("httpx").setLevel(logging.WARNING)

    with _lock:
        d = data_dir()
        state = _read(d / "state.json")
        if not force and time.time() - state.get("last_check_ts", 0) < CHECK_EVERY and db_dir():
            return {"skipped": "checked within the last day", **status()}
        state["last_check_ts"] = time.time()
        state["last_check"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        try:
            with httpx.Client(follow_redirects=True, timeout=60) as http:
                r = http.get(_url("build_info.json"))
                r.raise_for_status()
                info = r.json()
                bid = info["build_id"]
                current = _read(d / "current.json").get("build_id")
                # An older version of this package may have fetched this build without the newer files.
                complete = all((d / "builds" / bid / n).exists() for n in FILES if n in info["files"])
                if bid == current and complete:
                    state["last_error"] = None
                    _write(d / "state.json", state)
                    return {"updated": False, "build_id": bid}
                part = d / "builds" / (bid + ".part")
                shutil.rmtree(part, ignore_errors=True)
                part.mkdir(parents=True)
                for name in FILES:
                    meta = info["files"].get(name)
                    if not meta:
                        continue
                    gz = part / (name + ".gz")
                    with http.stream("GET", _url(name + ".gz")) as resp:
                        resp.raise_for_status()
                        with open(gz, "wb") as f:
                            for chunk in resp.iter_bytes(1 << 20):
                                f.write(chunk)
                    h = hashlib.sha256()
                    with gzip.open(gz, "rb") as src, open(part / name, "wb") as dst:
                        while block := src.read(1 << 20):
                            h.update(block)
                            dst.write(block)
                    gz.unlink()
                    if h.hexdigest() != meta["sha256"]:
                        raise RuntimeError(f"{name}: checksum mismatch")
                (part / "build_info.json").write_text(json.dumps(info, indent=2))
                final = d / "builds" / bid
                if bid == current and final.exists():      # add the missing files, keep open ones
                    for f in part.iterdir():
                        if not (final / f.name).exists():
                            os.replace(f, final / f.name)
                    shutil.rmtree(part, ignore_errors=True)
                else:
                    shutil.rmtree(final, ignore_errors=True)
                    os.replace(part, final)
                _write(d / "current.json", {"build_id": bid})
                _cleanup(d, keep={bid, current})
                state["last_error"] = None
                _write(d / "state.json", state)
                return {"updated": True, "build_id": bid, "previous": current}
        except Exception as e:  # network down, release missing: keep serving what we have
            state["last_error"] = f"{type(e).__name__}: {e}"
            _write(d / "state.json", state)
            return {"updated": False, "error": state["last_error"]}


def install_local(src: Path) -> dict:
    """Install a build folder (forti-se-mcp build output) as the current managed build."""
    info = json.loads((src / "build_info.json").read_text())
    bid = info["build_id"]
    d = data_dir()
    with _lock:
        final = d / "builds" / bid
        part = d / "builds" / (bid + ".part")
        shutil.rmtree(part, ignore_errors=True)
        part.mkdir(parents=True)
        for name in FILES:
            if (src / name).exists():
                shutil.copy2(src / name, part / name)
        shutil.copy2(src / "build_info.json", part / "build_info.json")
        shutil.rmtree(final, ignore_errors=True)
        os.replace(part, final)
        current = _read(d / "current.json").get("build_id")
        _write(d / "current.json", {"build_id": bid})
        _cleanup(d, keep={bid, current})
    return {"installed": bid, "folder": str(final)}


def _cleanup(d: Path, keep: set) -> None:
    for p in (d / "builds").iterdir():
        if p.name not in keep:
            shutil.rmtree(p, ignore_errors=True)   # files still open on Windows stay until next time


def update_in_background() -> threading.Thread:
    def run():
        res = update()
        if res.get("error"):
            print(f"forti-se-mcp: update check failed: {res['error']}", file=sys.stderr)
        elif res.get("updated"):
            print(f"forti-se-mcp: downloaded build {res['build_id']}", file=sys.stderr)

    t = threading.Thread(target=run, daemon=True, name="forti-se-update")
    t.start()
    return t
