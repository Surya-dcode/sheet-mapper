"""Command line: profile, propose, dryrun, confirm, import, serve, eval."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .dryrun import apply_mapping, clean_records, dry_run
from .infer import profile_sheet
from .mapping import Mapping
from .pipeline import TIERS, Mapper
from .reader import read_sheet
from .schema import load_schema
from .store import MappingStore, reuse


def _mapper(args) -> Mapper:
    provider = None
    if getattr(args, "llm", "fake") == "endpoint":
        from .tiers.llm import OpenAICompatibleProvider

        provider = OpenAICompatibleProvider()
    embedder = None
    if getattr(args, "embedder", "minilm") == "hashing":
        from .tiers.embedding import HashingEmbedder

        embedder = HashingEmbedder()
    return Mapper(load_schema(args.schema), provider=provider, embedder=embedder)


def cmd_profile(args) -> int:
    sheet = read_sheet(args.file)
    print(f"{sheet.source}: {len(sheet.rows)} data rows, {sheet.width} columns")
    for note in sheet.notes:
        print(f"  {note}")
    for line, text in sheet.skipped_above:
        print(f"  skipped above header, row {line}: {text}")
    for line, why, prev in sheet.dropped:
        print(f"  dropped row {line} ({why}): {prev}")
    for p in profile_sheet(sheet):
        print(f"\n[{p.index}] {p.name!r} -> {p.header.normalized!r}  ({p.filled} filled)")
        for k in sorted(p.kinds.values(), key=lambda k: -k.rate):
            if k.rate >= 0.5 and k.kind != "text":
                print(f"    {k.evidence()}")
    return 0


def _print_mapping(mapping: Mapping) -> None:
    for p in mapping.proposals:
        src = " + ".join(p.sources)
        tgt = p.target or "(no match)"
        tf = json.dumps(p.transform) if p.transform else ""
        print(f"{src:32} -> {tgt:22} {p.level:6} {p.confidence:.2f}  {tf}")
        for r in p.reasons[:3]:
            print(f"{'':36}{r}")
    for n in mapping.notes:
        print(f"note: {n}")


def cmd_propose(args) -> int:
    mapper = _mapper(args)
    store = MappingStore(args.store) if args.customer else None
    a = mapper.analyze(args.file, args.entity, args.tier, customer=args.customer, store=store)
    _print_mapping(a.mapping)
    if a.drift:
        print("drift:", json.dumps(a.drift.to_dict()))
    if args.out:
        a.mapping.save(args.out)
        print(f"wrote {args.out}")
    return 0


def cmd_dryrun(args) -> int:
    schema = load_schema(args.schema)
    mapping = Mapping.load(args.mapping)
    sheet = read_sheet(args.file)
    report = dry_run(sheet, mapping, schema.entity(mapping.entity))
    if args.json:
        print(json.dumps(report, indent=2, default=str))
        return 0
    print(
        f"{report['rows_ok']}/{report['rows_total']} rows would import, "
        f"{report['rows_failing']} fail"
    )
    for reason, n in report["failure_reasons"].items():
        print(f"  {n:5}  {reason}")
    for field, c in report["coerced"].items():
        print(f"  coerced {field}: {c['count']} values, e.g. {c['examples'][:2]}")
    for field, n in report["nulls_introduced"].items():
        print(f"  became empty {field}: {n}")
    for field, misses in report["enum_misses"].items():
        for raw, m in misses.items():
            print(f"  not allowed {field}: {raw!r} x{m['count']} (suggest {m['suggestion']!r})")
    if report["unmapped_required"]:
        print(f"  required fields with no column: {report['unmapped_required']}")
    return 0


def cmd_confirm(args) -> int:
    schema = load_schema(args.schema)
    mapping = Mapping.load(args.mapping)
    sheet = read_sheet(args.file)
    report = dry_run(sheet, mapping, schema.entity(mapping.entity))
    if report["unmapped_required"]:
        print(f"refusing: required fields not mapped: {report['unmapped_required']}")
        return 2
    store = MappingStore(args.store)
    store.confirm(args.customer, mapping, profile_sheet(sheet))
    print(f"saved {store.path(args.customer)}")
    return 0


def cmd_import(args) -> int:
    mapper = _mapper(args)
    store = MappingStore(args.store)
    saved = store.load(args.customer)
    if not saved:
        print(f"refusing: no confirmed mapping for {args.customer!r}; review and confirm first")
        return 2
    sheet = read_sheet(args.file)
    profiles = profile_sheet(sheet)
    entity = mapper.schema.entity(saved["entity"])
    fresh = mapper.propose(profiles, entity, "deterministic")
    mapping, drift = reuse(saved, profiles, entity, fresh)
    if not drift.clean:
        print("refusing: the headers or formats changed since the mapping was confirmed")
        print(json.dumps(drift.to_dict(), indent=2))
        return 3
    results = apply_mapping(sheet, mapping, entity)
    records = clean_records(results)
    with open(args.out, "w") as fh:
        for rec in records:
            fh.write(json.dumps(rec, default=str) + "\n")
    failed = [r for r in results if not r.ok]
    print(f"imported {len(records)} rows to {args.out}; {len(failed)} rows held back")
    if failed and args.rejects:
        Path(args.rejects).write_text(
            json.dumps([{"row": r.line, "errors": r.errors} for r in failed], indent=1)
        )
        print(f"held-back rows written to {args.rejects}")
    return 0


def cmd_serve(args) -> int:
    from .web import serve

    serve(args.store, args.host, args.port, _mapper(args))
    return 0


def cmd_eval(args) -> int:
    from .evaluate import markdown_table, run_eval

    tiers = args.tiers.split(",")
    report = run_eval(args.dir, tiers, _mapper(args))
    table = markdown_table(report)
    print(f"{report['files']} files in {args.dir}\n")
    print(table)
    for tier, s in report["tiers"].items():
        extra = f", embedder {s['embedder']}" if "embedder" in s else ""
        print(f"\n{tier}: {s['seconds']}s{extra}")
        if "llm_rejections_and_retries" in s:
            print(f"  llm replies rejected or retried: {s['llm_rejections_and_retries']}")
        for e in s["errors"][:5]:
            print(f"  {e}")
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(report, indent=1, default=str))
        Path(args.out).with_suffix(".md").write_text(table + "\n")
        print(f"\nwrote {args.out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="sheetmapper", description=__doc__)
    ap.add_argument("--schema", help="target schema YAML (default: the bundled CRM schema)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, tier=True):
        p.add_argument("--llm", choices=["fake", "endpoint"], default="fake")
        p.add_argument("--embedder", choices=["minilm", "hashing"], default="minilm")
        if tier:
            p.add_argument("--tier", choices=TIERS, default="combined")

    p = sub.add_parser("profile", help="show header detection and inferred value formats")
    p.add_argument("file")
    p.set_defaults(fn=cmd_profile)

    p = sub.add_parser("propose", help="propose a mapping for one export")
    p.add_argument("file")
    p.add_argument("--entity", required=True)
    p.add_argument("--customer", help="reuse this customer's confirmed mapping")
    p.add_argument("--store", default="mappings")
    p.add_argument("--out", help="write the mapping JSON here")
    common(p)
    p.set_defaults(fn=cmd_propose)

    p = sub.add_parser("dryrun", help="apply a mapping to every row without importing")
    p.add_argument("file")
    p.add_argument("--mapping", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_dryrun)

    p = sub.add_parser("confirm", help="save a reviewed mapping for a customer")
    p.add_argument("file")
    p.add_argument("--mapping", required=True)
    p.add_argument("--customer", required=True)
    p.add_argument("--store", default="mappings")
    p.set_defaults(fn=cmd_confirm)

    p = sub.add_parser("import", help="import with a confirmed mapping (refuses on drift)")
    p.add_argument("file")
    p.add_argument("--customer", required=True)
    p.add_argument("--store", default="mappings")
    p.add_argument("--out", required=True, help="JSON lines file for the imported records")
    p.add_argument("--rejects", help="write rows that failed validation here")
    common(p, tier=False)
    p.set_defaults(fn=cmd_import)

    p = sub.add_parser("serve", help="run the local review page")
    p.add_argument("--store", default="mappings")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    common(p, tier=False)
    p.set_defaults(fn=cmd_serve)

    p = sub.add_parser("eval", help="score the tiers against an eval directory")
    p.add_argument("dir")
    p.add_argument("--tiers", default="deterministic,embedding,llm,combined")
    p.add_argument("--out")
    common(p, tier=False)
    p.set_defaults(fn=cmd_eval)

    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
