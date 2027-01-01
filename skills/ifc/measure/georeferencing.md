---
name: georeferencing
description: Where a building stands - map coordinates, rotation and north. Read before saying where a model is, before placing one on a map, and before combining models from several companies.
---

# Georeferencing

A file can say where the building is in several places, from weak to strong:

| place | what it gives |
|---|---|
| Address on `IfcSite` or `IfcBuilding` | text only |
| `IfcSite.RefLatitude`, `RefLongitude`, `RefElevation` | one point, no rotation; good for sun studies, not for surveying |
| Placement of `IfcSite` | map coordinates put into the geometry, which breaks precision in most programs |
| `TrueNorth` on the geometric context | a direction only |
| `IfcMapConversion` with `IfcProjectedCRS`; in IFC2X3 the property sets `ePSet_MapConversion` and `ePSet_ProjectedCRS` on `IfcProject` | origin, rotation, scale and coordinate system: the real thing |

## Reading

`ifcopenshell.util.geolocation` reads the last row, in all schemas:

- `get_helmert_transformation_parameters(model)`: origin, rotation and scale, or `None`.
- `auto_xyz2enh(model, x, y, z)`: takes project units, and returns easting, northing and
  height in map units. **Without georeferencing it returns the numbers you put in, without a
  warning.**
- `get_grid_north(model)` and `get_true_north(model)`: degrees, anticlockwise from the
  model's y axis. The `angle` below has the opposite sign.
- `dms2dd(*site.RefLatitude)`: decimal degrees. In negative angles every part is negative:
  `(-87, -38, -21, -839999)`.

**Check before you believe it.** Turn the origin into a place name that the user can
confirm. With `pyproj`, where `always_xy=True` matters because many systems expect northing
first:

```python
import pyproj

to_degrees = pyproj.Transformer.from_crs(crs_name, "EPSG:4326", always_xy=True)
longitude, latitude = to_degrees.transform(easting, northing)
```

| what you see | what it usually is |
|---|---|
| `EPSG:3857` with easting and northing 0 | a placeholder of the exporter: the model is not georeferenced |
| Coordinates a thousand times too large | millimetres written as if they were metres, although `MapUnit` says metre |
| Latitude and longitude far from the projected coordinates | the default city of the authoring tool, such as Boston or Munich. Trust neither until the user confirms |
| `Scale` missing in a millimetre file with metre coordinates | it should be 0.001 |
| `MapUnit` missing | it works, but unit conversion goes wrong later |

Report the coordinate system, the origin, the rotation, which place that is, and what does
not fit together.

## Writing

This is an edit (`change/editing.md`). Origin, height, rotation and coordinate system come
from the user or a surveyor. Never estimate them from an address.

```python
import math
import ifcopenshell.api.georeference, ifcopenshell.api.unit

metre = ifcopenshell.api.unit.add_si_unit(model, unit_type="LENGTHUNIT")
ifcopenshell.api.georeference.add_georeferencing(model)
ifcopenshell.api.georeference.edit_georeferencing(
    model,
    projected_crs={"Name": "EPSG:25833", "MapUnit": metre},
    coordinate_operation={
        "Eastings": easting, "Northings": northing, "OrthogonalHeight": height,
        "XAxisAbscissa": math.cos(math.radians(angle)),  # angle of the model's x axis,
        "XAxisOrdinate": math.sin(math.radians(angle)),  # anticlockwise from grid east
        "Scale": metres_per_project_unit,                # 0.001 in a millimetre file
    },
)
```

- In IFC2X3 leave out `MapUnit`; the same calls write the property sets.
- The code is for coordinate systems in metres. Some count in feet, as in the USA, and
  `pyproj.CRS(name).axis_info[0].unit_name` says so. Then `MapUnit` must be that foot, and
  `Scale` the number of such feet in one project unit.
- Keep the building near its own origin and let the map conversion place it. With shapes at
  map coordinates in the millions, viewers jitter and thin parts disappear.
- Verify with a second known point, not with the origin you just typed in: compare
  `auto_xyz2enh` with the surveyor's value.

## Several models of one project

They must share the same map conversion, or none. Compare them before any clash check:
`scripts/compare.py` shows `map` and `true_north_degrees` of both files. Models that are
offset by a round number, or turned by the same angle, were exported from different base
points. Fix that in the authoring tools, not in the IFC.
