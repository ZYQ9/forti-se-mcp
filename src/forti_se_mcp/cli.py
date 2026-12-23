"""forti-se-mcp command line: serve, build, update, query."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _build(args) -> None:
    from .build import sources, writer

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    cache = Path(args.cache).resolve()
    local = {"og": args.og, "ds": args.ds, "ag": args.ag}
    needed = {"core": ("og", "ds"), "admin": ("ag",), "datasheets": ("ds",)}.get(args.only, tuple(local))
    src = {k: sources.fetch(k, cache, Path(local[k]) if local[k] else None) for k in needed}
    for s in src.values():
        print(f"{s.repo}: {s.sha[:10]} ({s.commit_date})")
    prev = Path(args.prev).resolve() if args.prev else None
    infos = {}
    if args.only in (None, "core"):
        infos["forti-core.db"] = writer.build_core(out, src["og"], src["ds"],
                                                   prev / "forti-core.db" if prev else None)
    if args.only in (None, "admin"):
        infos["forti-admin.db"] = writer.build_admin(out, src["ag"],
                                                     prev / "forti-admin.db" if prev else None)
    if args.only in (None, "datasheets"):
        info = writer.build_datasheets(out, src["ds"], prev / "forti-datasheets.db" if prev else None)
        if info:
            infos["forti-datasheets.db"] = info
    if not args.no_package:
        m = writer.package(out, infos)
        print(json.dumps(m, indent=2))


def _check(args) -> None:
    """Print changed=true|false (GitHub Actions output format) by comparing source HEADs
    with the sources recorded in the latest release's build_info.json."""
    import os

    import httpx

    from . import fetch
    from .build import sources

    heads = sources.remote_heads(os.environ.get("GITHUB_TOKEN"))
    try:
        r = httpx.get(fetch._url("build_info.json"), follow_redirects=True, timeout=30)
        r.raise_for_status()
        built = r.json().get("sources", {})
    except Exception as e:
        print(f"no previous release ({e})", file=sys.stderr)
        built = {}
    changed = [k for k, sha in heads.items() if built.get(f"{k}_sha") != sha]
    print(f"heads: {heads}", file=sys.stderr)
    print(f"changed_sources: {changed or 'none'}", file=sys.stderr)
    line = f"changed={'true' if changed else 'false'}"
    print(line)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(line + "\n")


def _query(args) -> None:
    from . import knowledge as K

    kb = K.Knowledge.open()
    fn = {
        "sku": lambda: K.lookup_sku(kb, args.terms[0]),
        "skus": lambda: K.find_skus(kb, args.terms[0], args.kind),
        "specs": lambda: K.get_specs(kb, args.terms[0]),
        "compare": lambda: K.compare_models(kb, args.terms),
        "find-models": lambda: K.find_models(kb, json.loads(args.terms[0])),
        "models": lambda: K.list_datasheet_models(kb, " ".join(args.terms) or None),
        "ds": lambda: K.search_datasheets(kb, " ".join(args.terms), product=args.product),
        "og": lambda: K.search_ordering_guides(kb, " ".join(args.terms), product=args.product),
        "ag": lambda: K.search_admin_guide(kb, " ".join(args.terms), product=args.product,
                                           version=args.version),
        "section": lambda: K.get_admin_section(kb, int(args.terms[0])),
        "sources": lambda: K.list_sources(kb),
    }[args.what]
    print(json.dumps(fn(), indent=2, ensure_ascii=False))


def _serve(args) -> None:
    from . import server

    server.run(http=args.http, host=args.host, port=args.port, auto_update=not args.no_update)


def _update(args) -> None:
    from . import fetch

    if args.from_dir:
        print(json.dumps(fetch.install_local(Path(args.from_dir).resolve()), indent=2))
    else:
        print(json.dumps(fetch.update(force=True), indent=2))


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="forti-se-mcp", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="run the MCP server (stdio by default)")
    s.add_argument("--http", action="store_true", help="streamable HTTP instead of stdio")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--no-update", action="store_true", help="don't check GitHub for newer DBs")
    s.set_defaults(func=_serve)

    b = sub.add_parser("build", help="build the databases from the grabber repos")
    b.add_argument("--out", default="dist")
    b.add_argument("--cache", default="build-cache", help="where source repos are cloned")
    b.add_argument("--prev", help="folder with a previous build, to reuse embeddings")
    b.add_argument("--only", choices=["core", "admin", "datasheets"])
    b.add_argument("--og", help="use a local og-grabber checkout")
    b.add_argument("--ds", help="use a local ds-grabber checkout")
    b.add_argument("--ag", help="use a local ag-grabber checkout")
    b.add_argument("--no-package", action="store_true", help="skip .gz and build_info.json")
    b.set_defaults(func=_build)

    u = sub.add_parser("update", help="download the latest databases from GitHub Releases")
    u.add_argument("--from", dest="from_dir", help="install a local build folder instead")
    u.set_defaults(func=_update)

    c = sub.add_parser("check", help="have the source repos changed since the latest release?")
    c.set_defaults(func=_check)

    q = sub.add_parser("query", help="run a tool from the command line (prints JSON)")
    q.add_argument("what", choices=["sku", "skus", "specs", "compare", "find-models", "og", "ag",
                                    "models", "ds",
                                    "section", "sources"])
    q.add_argument("terms", nargs="*")
    q.add_argument("--kind")
    q.add_argument("--product")
    q.add_argument("--version")
    q.set_defaults(func=_query)

    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
