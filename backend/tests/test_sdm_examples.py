"""Conformance examples of the SIEX records (``sdm-examples/`` at the repository root).

Each example is built ONLY by the record builders in ``app.siex_records`` from a
synthetic field operation, and compared byte for byte with its file. To rewrite the
files after a deliberate builder change, from ``backend/``:

    NKZ_REWRITE_SDM_EXAMPLES=1 python -m tests.test_sdm_examples
"""
import json
import os
from pathlib import Path

import pytest

from app import siex_records as sr

EXAMPLES_DIR = Path(__file__).resolve().parent.parent.parent / "sdm-examples"
REWRITE_ENV = "NKZ_REWRITE_SDM_EXAMPLES"

TENANT = "tenant-a"
OPERATION = f"urn:ngsi-ld:AgriParcelOperation:{TENANT}:op-0001"
PARCEL = f"urn:ngsi-ld:AgriParcel:{TENANT}:parcel-0001"
CROP = f"urn:ngsi-ld:AgriCrop:{TENANT}:crop-0001"


def _operation(op_type: str, fields: dict) -> dict:
    return {
        "id": OPERATION,
        "type": "AgriParcelOperation",
        "operationType": op_type,
        "status": "completed",
        "startedAt": {"@type": "DateTime", "@value": "2026-05-01T08:00:00Z"},
        "endedAt": {"@type": "DateTime", "@value": "2026-05-01T10:00:00Z"},
        "hasAgriParcel": PARCEL,
        **fields,
    }


def _entity(record_type: str, op: dict, legal: dict = None) -> dict:
    entity_id = sr.record_id_for_operation(op["id"], TENANT)
    return {
        "id": sr.record_urn(record_type, TENANT, entity_id),
        "type": record_type,
        **sr.BUILDERS[record_type](op, legal),
    }


def examples() -> dict:
    spraying = _operation("spraying", {
        "productName": "Example fungicide",
        "productRegistryRef": "ES-00000",
        "productRate": 1.5,
        "productRateUnit": "L/ha",
        "targetPest": "Powdery mildew",
        "equipmentRoma": "ROMA-0000",
        "gipJustification": "threshold",
        "batchNumber": "LOT-1",
        "sprayVolumeLHa": 300,
        "treatedAreaHa": 2.5,
        "notes": "Example note",
    })
    fertilization = _operation("fertilization", {
        "fertilizerType": "NPK 15-15-15",
        "fertilizerRegistryRef": "F-0000",
        "fertilizerRate": 200,
        "notes": "Example note",
    })
    return {
        # The legal copy gives the local day and the crop of the day (hasAgriCrop).
        "AgriPhytosanitary.json": _entity("AgriPhytosanitary", spraying, {"dia": "2026-05-01", "cultivo_ref": CROP}),
        "AgriFertilize.json": _entity("AgriFertilize", fertilization),
        # A use of treated seed: the product, number and seed lot from its legal copy (no dose).
        "AgriPhytosanitary-seed-use.json": _seed_use_entity(),
    }


def _seed_use_entity() -> dict:
    op = _operation("pesticide", {
        "id": f"urn:ngsi-ld:AgriParcelOperation:{TENANT}:sow-0001-seed-es-00000",
        "hasSowingOperation": f"urn:ngsi-ld:AgriParcelOperation:{TENANT}:sow-0001",
    })
    legal = {"dia": "2026-05-01", "cultivo_ref": CROP, "producto": "Example seed treatment",
             "numero_registro": "ES-00000", "lote": "LOT-1"}
    entity_id = sr.record_id_for_operation(op["id"], TENANT)
    return {"id": sr.record_urn("AgriPhytosanitary", TENANT, entity_id), "type": "AgriPhytosanitary",
            **sr.build_seed_use_attrs(op, legal)}


def _render(entity: dict) -> str:
    return json.dumps(entity, indent=2, ensure_ascii=False) + "\n"


@pytest.mark.parametrize("name", sorted(examples()))
def test_example_file_matches_builder(name):
    path = EXAMPLES_DIR / name
    assert path.exists(), f"{path} missing: rewrite with {REWRITE_ENV}=1 python -m tests.test_sdm_examples"
    assert path.read_text(encoding="utf-8") == _render(examples()[name])


def test_examples_dir_holds_only_builder_output():
    assert sorted(p.name for p in EXAMPLES_DIR.glob("*.json")) == sorted(examples())


if __name__ == "__main__":
    if os.getenv(REWRITE_ENV) != "1":
        raise SystemExit(f"set {REWRITE_ENV}=1 to rewrite {EXAMPLES_DIR}")
    EXAMPLES_DIR.mkdir(exist_ok=True)
    for name, entity in examples().items():
        (EXAMPLES_DIR / name).write_text(_render(entity), encoding="utf-8")
        print(f"wrote {EXAMPLES_DIR / name}")
