"""Private workstation entry point for reviewed document context packages."""

import json
from pathlib import Path

from .long_context import Facet, Reference, Request, assemble
from .workstation_files import Config, atomic_write, json_private, keys
from .workstation_store import catalog, knowledge


def prepare_context(root: Path, selected: Config, request: Path, output: Path) -> tuple[dict, int]:
    row = keys(json_private(request), "schema bindings facets references window_bytes reserve_bytes")
    if type(row["schema"]) is not int or row["schema"] != 1:
        raise ValueError("invalid_context_schema")
    ids = catalog(row["bindings"])
    if not ids or not set(ids) <= set(catalog(json_private(root / "catalog.json"))):
        raise PermissionError("binding_not_in_catalog")
    facets = row["facets"]
    references = row["references"]
    if type(facets) is not list or not 1 <= len(facets) <= 8 or type(references) is not list or len(references) > 4000:
        raise ValueError("invalid_context_request")
    plan = Request(
        tuple(Facet(**keys(facet, "name query version compare_versions")) for facet in facets),
        tuple(Reference(**keys(reference, "origin target label")) for reference in references),
        row["window_bytes"], row["reserve_bytes"],
    )
    if any(link.origin not in ids or link.target not in ids for link in plan.references):
        raise ValueError("reference_outside_request")
    with knowledge(root, selected, ids, quotation=True) as approved:
        # Removing a denied record could conceal a disagreement or a relevant condition.
        if len(approved) != len(ids):
            return {"status": "evidence_or_rights_no_longer_current"}, 4
    result = assemble(approved, plan)
    diagnostics = {"status": result.status, "facets": len(result.facets), "used_bytes": result.used,
                   "available_bytes": result.available}
    if result.context is None:
        return {**diagnostics, "facet_statuses": [facet.status for facet in result.facets]}, 4
    with knowledge(root, selected, ids, quotation=True) as current:
        if current != approved:
            return {"status": "evidence_or_rights_no_longer_current"}, 4
        # Keep the fresh journal snapshot through the atomic private write.
        atomic_write(output, json.loads(result.context))
    return diagnostics, 0
