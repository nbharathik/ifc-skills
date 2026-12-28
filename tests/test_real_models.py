"""The programs survive files from real software. Skipped unless you point to a folder of models:

    IFC_TEST_MODELS=/path/to/models python -m pytest tests/test_real_models.py

Models are never committed. GitHub downloads a few public ones for this once a week; the
addresses are in .github/workflows/test.yml. Other good ones are in buildingSMART's
Sample-Test-Files and Community-Sample-Test-Files.
"""

import os
import pathlib

import pytest
from common import TEMP, program, quiet

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.shape as shape_util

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


def test_shapes_are_the_same_one_by_one(path):
    """An engine that cannot draw a solid leaves it out or draws others twice, depending on how it is called."""
    helper, model, settings = program("ifc", "takeoff"), ifcopenshell.open(path), ifcopenshell.geom.settings()
    elements = [e for e in model.by_type("IfcElement") if e.Representation]
    elements = elements[:: max(1, len(elements) // 100)]
    together = {s.id: shape_util.get_area(s.geometry) for s in helper.shapes(model, elements, settings)}
    for element in elements:
        simple = helper.drawn_as(element) <= helper.FAST
        engine = "hybrid-cgal-simple-opencascade" if simple else "opencascade"
        try:
            shape = ifcopenshell.geom.create_shape(settings, element, geometry_library=engine)
        except RuntimeError:  # it has nothing that can be drawn
            assert element.id() not in together
            continue
        assert together[element.id()] == pytest.approx(shape_util.get_area(shape.geometry), rel=0.001), str(element)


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
