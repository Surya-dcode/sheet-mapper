"""Local review page: upload an export, review each proposal, dry run, confirm.

    sheetmapper serve --store mappings/

Uploads stay in memory in this process. Nothing is imported from this page; confirming
saves the mapping for the customer, and `sheetmapper import` uses it.
"""

import secrets
from importlib import resources
from pathlib import Path

from .dryrun import dry_run
from .mapping import Mapping
from .pipeline import TIERS, Analysis, Mapper
from .store import MappingStore
from .transforms import build_transform


def apply_edits(mapping: Mapping, analysis: Analysis) -> Mapping:
    """Rebuild transforms for proposals whose target a reviewer changed."""
    by_name = {p.name: p for p in analysis.profiles}
    entity = analysis.entity
    for p in mapping.proposals:
        if p.decision == "changed":
            if p.target and p.target not in entity.targets():
                raise ValueError(f"unknown target {p.target!r}")
            if p.target:
                p.transform, why = build_transform(by_name[p.sources[-1]], entity, p.target)
                p.reasons = ["changed by reviewer"] + why
                p.confidence = 1.0
            else:
                p.transform = None
        if p.decision == "skipped":
            p.transform = p.transform if p.target else None
    taken: dict[str, str] = {}
    for p in mapping.active():
        for f in entity.parts_of(p.target):
            if f in taken:
                raise ValueError(f"{f} is mapped from both {taken[f]!r} and {p.sources[0]!r}")
            taken[f] = p.sources[0]
    return mapping


def column_cards(analysis: Analysis) -> list[dict]:
    out = []
    for p in analysis.profiles:
        best = p.best_kind()
        out.append(
            {
                "name": p.name,
                "normalized": p.header.normalized,
                "samples": p.samples,
                "filled": p.filled,
                "kind": best.kind if best else "empty",
                "evidence": best.evidence() if best else "column is empty",
            }
        )
    return out


def create_app(store_dir: str | Path = "mappings", mapper: Mapper | None = None):
    from fastapi import FastAPI, File, Form, HTTPException, UploadFile
    from fastapi.responses import HTMLResponse

    app = FastAPI(title="sheet-mapper review")
    mapper = mapper or Mapper()
    store = MappingStore(store_dir)
    uploads: dict[str, tuple[str, bytes, str, str]] = {}  # token -> (filename, data, entity, tier)
    page = resources.files("sheetmapper.data").joinpath("review.html").read_text()

    def _analysis(token: str, customer: str | None = None) -> Analysis:
        if token not in uploads:
            raise HTTPException(404, "upload not found; upload the file again")
        name, data, entity, tier = uploads[token]
        return mapper.analyze(name, entity, tier, data=data, customer=customer, store=store)

    @app.get("/", response_class=HTMLResponse)
    def index():
        return page

    @app.get("/api/schema")
    def schema():
        return {
            "tiers": list(TIERS),
            "entities": {
                name: {
                    "targets": e.targets(),
                    "required": [f for f, x in e.fields.items() if x.required],
                }
                for name, e in mapper.schema.entities.items()
            },
        }

    @app.post("/api/analyze")
    async def analyze(
        file: UploadFile = File(...),
        entity: str = Form(...),
        customer: str = Form(""),
        tier: str = Form("combined"),
    ):
        data = await file.read()
        if entity not in mapper.schema.entities:
            raise HTTPException(400, f"unknown entity {entity!r}")
        if tier not in TIERS:
            raise HTTPException(400, f"unknown tier {tier!r}")
        token = secrets.token_urlsafe(8)
        uploads[token] = (file.filename or "upload.csv", data, entity, tier)
        try:
            a = _analysis(token, customer or None)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {
            "token": token,
            "file": file.filename,
            "entity": entity,
            "header_row": a.sheet.header_row,
            "rows": len(a.sheet.rows),
            "notes": a.sheet.notes,
            "skipped_above": a.sheet.skipped_above,
            "columns": column_cards(a),
            "mapping": a.mapping.to_dict(),
            "drift": a.drift.to_dict() if a.drift else None,
        }

    @app.post("/api/dryrun")
    def dryrun(body: dict):
        a = _analysis(body["token"])
        try:
            mapping = apply_edits(Mapping.from_dict(body["mapping"]), a)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return dry_run(a.sheet, mapping, a.entity)

    @app.post("/api/confirm")
    def confirm(body: dict):
        customer = (body.get("customer") or "").strip()
        if not customer:
            raise HTTPException(400, "a customer name is needed to save the mapping")
        a = _analysis(body["token"])
        try:
            mapping = apply_edits(Mapping.from_dict(body["mapping"]), a)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        report = dry_run(a.sheet, mapping, a.entity)
        if report["unmapped_required"]:
            raise HTTPException(400, f"required fields not mapped: {report['unmapped_required']}")
        saved = store.confirm(customer, mapping, a.profiles)
        return {"saved": str(store.path(customer)), "confirmed_at": saved["confirmed_at"]}

    return app


def serve(store_dir: str, host: str = "127.0.0.1", port: int = 8000, mapper: Mapper | None = None):
    import uvicorn

    uvicorn.run(create_app(store_dir, mapper), host=host, port=port)
