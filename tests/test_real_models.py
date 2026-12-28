"""The programs survive files from real software. Skipped unless you point to a folder of models:

    IFC_TEST_MODELS=/path/to/models python -m pytest tests/test_real_models.py

Models are never committed. Good public ones: DigitalHub (RWTH Aachen), Schependomlaan,
buildingSMART's Sample-Test-Files and Community-Sample-Test-Files, and the IfcOpenHouse.
"""

import os
import pathlib

import pytest
from common import TEMP, program, quiet

import ifcopenshell

FOLDER = os.environ.get("IFC_TEST_MODELS")
MODELS = sorted(pathlib.Path(FOLDER).rglob("*.ifc")) if FOLDER else []
LARGEST = float(os.environ.get("IFC_TEST_MEGABYTES", 60))


@pytest.fixture(scope="module", params=MODELS, ids=lambda p: p.stem)
def path(request):
    if request.param.stat().st_size > LARGEST * 1e6:
        pytest.skip(f"larger than {LARGEST:.0f} MB")
    try:
        ifcopenshell.open(str(request.param))
    except ifcopenshell.SchemaError:
        pytest.skip("a release-candidate schema")
    return str(request.param)


def test_a_file_equals_itself(path):
    report = program("ifc", "compare").compare(path, path)
    assert (report["added"], report["deleted"], report["changed"], report["types"]["changed"]) == (0, 0, 0, 0)


def test_takeoff(path):
    for ifc_class in ("IfcWall", "IfcSlab", "IfcFlowSegment"):
        rows, report = program("ifc", "takeoff").takeoff(path, ifc_class)
        assert len(rows) == report["elements"] and sum(g["count"] for g in report["groups"]) == len(rows)


def test_anonymise(path):
    report = program("ifc-anonymise", "anonymise").clean(path, str(TEMP / "anonymous.ifc"))
    assert report["still_present"] == {} and report["before"] == report["after"]


def test_snapshot(path):
    model = ifcopenshell.open(path)
    if not [e for e in model.by_type("IfcElement") if e.Representation]:
        pytest.skip("nothing to draw")
    out = TEMP / "real.png"
    quiet(program("ifc", "snapshot").draw, model, str(out))
    assert out.stat().st_size > 2000
