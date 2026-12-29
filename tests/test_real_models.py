"""The programs survive files from real software. Point to a folder of models, or only the test house is used:

    IFC_TEST_MODELS=/path/to/models python -m pytest tests/test_real_models.py

Models are never committed. GitHub downloads a few public ones for this once a week; the
addresses are in .github/workflows/test.yml. Other good ones are in buildingSMART's
Sample-Test-Files and Community-Sample-Test-Files.
"""

import collections
import os
import pathlib

import numpy as np
import pytest
from common import TEMP, house_file, program, quiet

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.shape as shape_util
import ifcopenshell.util.unit as unit_util

FOLDER = os.environ.get("IFC_TEST_MODELS")
MODELS = sorted(pathlib.Path(FOLDER).rglob("*.ifc")) if FOLDER else [pathlib.Path(house_file()[0])]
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


def test_shapes_are_complete_or_reported(path):
    """The faster engine leaves things out and says nothing. The takeoff must find the same surface as the default
    engine, or give no volume. Bodies that are written several times count once."""
    helper, model, settings = program("ifc", "takeoff"), ifcopenshell.open(path), ifcopenshell.geom.settings()
    elements = [e for e in model.by_type("IfcElement") if e.Representation and not e.is_a("IfcFeatureElement")]
    elements = elements[:: max(1, len(elements) // 100)]
    found = helper.measure(model, elements, collections.defaultdict(dict), unit_util.calculate_unit_scale(model))
    for element in elements:
        try:
            shape = ifcopenshell.geom.create_shape(settings, element)
            corners = shape_util.get_vertices(shape.geometry)[shape_util.get_faces(shape.geometry)]
            corners = corners[helper.without_copies(corners, np.array(shape.geometry.item_ids))] if len(corners) else []
            area = sum(np.linalg.norm(np.cross(b - a, c - a)) / 2 for a, b, c in corners)
        except RuntimeError:  # it has nothing that can be drawn
            area = 0
        measured = found.get(element.id())
        if measured is None:
            assert area == 0, str(element)
        elif measured.volume:
            assert measured.surface == pytest.approx(area, rel=0.02), str(element)
            assert not helper.incomplete(model, element, shape.geometry), str(element)


def test_takeoff(path):
    for ifc_class in ("IfcWall", "IfcSlab", "IfcFlowSegment"):
        rows, report = program("ifc", "takeoff").takeoff(path, ifc_class)
        assert len(rows) == report["elements"] and sum(g["count"] for g in report["groups"]) == len(rows)


def test_clash(path):
    """Two ways to look at it: what shares space with something, by the program, also touches it or lies inside it, by
    the functions of the library."""
    tool, model = program("ifc", "clash"), ifcopenshell.open(path)
    query = "IfcWall, IfcSlab, IfcFlowSegment"
    shapes = list(tool.world_shapes(model, tool.selector.filter_elements(model, query)).values())
    if not shapes:
        pytest.skip("nothing to check")
    rows, _ = quiet(tool.clash, path, query, path, query)
    pair = lambda a, b: frozenset((a, b))
    near = {pair(a.element.GlobalId, b.element.GlobalId)
            for a, b, _ in tool.closer_than(0.0001, [model, model], [shapes, shapes])}
    by_guid = {shape.element.GlobalId: shape for shape in shapes}
    for row in (row for row in rows if row["result"] == "clash"):
        a, b = by_guid[row["a"]], by_guid[row["b"]]
        inside = any((s.low > t.low - 0.001).all() and (s.high < t.high + 0.001).all() for s, t in ((a, b), (b, a)))
        assert inside or pair(row["a"], row["b"]) in near, row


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
