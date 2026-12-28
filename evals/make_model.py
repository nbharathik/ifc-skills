"""Builds the files a case needs in the current folder. Called by each case's model.sh.

    python evals/make_model.py <case>

Everything comes from tests/models.py, whose answers are known. The changes made here are
the traps: a missing quantity, an odd unit, new GlobalIds.
"""

import contextlib
import io
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "tests"))
with contextlib.redirect_stdout(io.StringIO()):
    import models

import ifcopenshell
import ifcopenshell.api.geometry
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.unit
import ifcopenshell.guid
import ifcopenshell.util.element as element_util

api = ifcopenshell.api


def house(**options):
    with contextlib.redirect_stdout(io.StringIO()):
        return models.house(**options)[0]


def named(model, name, ifc_class="IfcElement"):
    return next(e for e in model.by_type(ifc_class) if e.Name == name)


def plain():
    house().write("model.ifc")


def square_millimetres():
    """Areas and volumes stored in mm2 and mm3."""
    model = house(bare=True)
    for unit in model.by_type("IfcUnitAssignment")[0].Units:
        if unit.UnitType in ("AREAUNIT", "VOLUMEUNIT"):
            unit.Prefix = "MILLI"
    for quantity in model.by_type("IfcQuantityArea"):
        quantity.AreaValue *= 1e6
    for quantity in model.by_type("IfcQuantityVolume"):
        quantity.VolumeValue *= 1e9
    model.write("model.ifc")


def weights():
    """Three steel columns with weights in kilograms: 104.5 + 104.5 + 109.5 = 318.5 kg."""
    model = house(bare=True)
    api.unit.assign_unit(model, units=[api.unit.add_si_unit(model, unit_type="MASSUNIT", prefix="KILO")])
    first = named(model, "Column C1")
    for n, weight in enumerate((104.5, 104.5, 109.5)):
        column = first if n == 0 else api.root.copy_class(model, product=first)
        column.Name = f"Column C{n + 1}"
        api.geometry.edit_object_placement(model, product=column, matrix=models.matrix(7.5, 2.0 + 2 * n, 0))
        quantities = api.pset.add_qto(model, product=column, name="Qto_ColumnBaseQuantities")
        api.pset.edit_qto(model, qto=quantities, properties={"NetWeight": weight})
    model.write("model.ifc")


def two_versions():
    """Column moved, heat pump gone, fire rating of the wall type lowered. The exporter wrote new GlobalIds."""
    model = house(bare=True)
    for n, element in enumerate(model.by_type("IfcElement")):
        element.Tag = str(1000 + n)
    model.write("old.ifc")
    api.root.remove_product(model, product=named(model, "Heat pump"))
    api.geometry.edit_object_placement(model, product=named(model, "Column C1"), matrix=models.matrix(7.5, 4.5, 0))
    own = element_util.get_pset(named(model, "EXT-300", "IfcWallType"), "Pset_WallCommon")
    api.pset.edit_pset(model, pset=model.by_id(own["id"]), properties={"FireRating": "F60"})
    for root in model.by_type("IfcRoot"):
        root.GlobalId = ifcopenshell.guid.new()
    model.write("new.ifc")


def personal():
    """People, an office, a client, an address and a login, some of them inside longer texts."""
    model = house()
    header = model.header.file_name
    header.author, header.organization = ("Erika Mustermann",), ("Muster Architekten GmbH",)
    header.name = r"C:\Users\emustermann\Projekte\Lindenhof.ifc"
    model.by_type("IfcBuilding")[0].Name = "Lindenhof"
    wall = named(model, "Wall G South")
    api.pset.edit_pset(
        model,
        pset=api.pset.add_pset(model, product=wall, name="Company_Info"),
        properties={
            "Bearbeiter": "E. Mustermann",
            "Material": "Kalksandstein",
            "Remark": "Lindenhof, call Mustermann at +49 381 1234567",
        },
    )
    model.by_type("IfcSite")[0].SiteAddress = model.create_entity(
        "IfcPostalAddress", AddressLines=("Hafenweg 12",), Town="Rostock", PostalCode="18055"
    )
    model.write("model.ifc")


CASES = {
    "missing-fire-rating": plain,
    "net-wall-area": plain,
    "area-in-square-millimetres": square_millimetres,
    "column-weight": weights,
    "compare-versions": two_versions,
    "duct-through-wall": plain,
    "map-location": plain,
    "bcf-issue": plain,
    "schedule-dates": plain,
    "anonymise": personal,
    "write-ids": plain,
}

if __name__ == "__main__":
    CASES[sys.argv[1]]()
