# Georeferencing

Part of the `ifc` skill. Read this before saying where a building is, before
placing a model on a map, and before combining models from several companies.

**Where a file can say it**, from weak to strong:

| place | what it gives |
|---|---|
| Address on `IfcSite` or `IfcBuilding` | text only |
| `IfcSite.RefLatitude`, `RefLongitude`, `RefElevation` | one point, no rotation; good for sun studies, not for surveying |
| Placement of `IfcSite` | map coordinates put into the geometry; breaks precision in most programs |
| `TrueNorth` on the geometric context | a direction only |
| `IfcMapConversion` with `IfcProjectedCRS` (IFC4 and later) | origin, rotation, scale and coordinate system: the real thing |
| `ePSet_MapConversion`, `ePSet_ProjectedCRS` on `IfcProject` (IFC2X3) | the same as property sets, by convention |

## Reading

`ifcopenshell.util.geolocation` reads both forms:

- `get_helmert_transformation_parameters(model)` gives the origin, the rotation and the
  scale, or `None` if there is no georeferencing.
- `auto_xyz2enh(model, x, y, z)` takes project units and returns easting, northing
  and height in map units. **Without georeferencing it returns the numbers you put
  in, without a warning.**
- `get_grid_north(model)` and `get_true_north(model)` return degrees, anticlockwise from
  the model's y axis. The `angle` below has the opposite sign.
- `dms2dd(*site.RefLatitude)` gives decimal degrees. In negative angles every part
  is negative: `(-87, -38, -21, -839999)`.

**Check before you believe it.** Turn the origin into a place name the user can
confirm. With `pyproj` installed:

```python
import pyproj

to_degrees = pyproj.Transformer.from_crs(crs_name, "EPSG:4326", always_xy=True)
longitude, latitude = to_degrees.transform(easting, northing)
```

`always_xy=True` matters: without it many systems expect northing first.

| what you see | what it usually is |
|---|---|
| `EPSG:3857` with easting and northing 0 | a placeholder the exporter wrote; the model is not georeferenced |
| Coordinates a thousand times too large | millimetres written as if they were metres, although `MapUnit` says metre |
| Latitude and longitude far from the projected coordinates | the authoring tool's default city, for example Boston or Munich. Trust neither until the user confirms |
| `Scale` missing in a millimetre file with metre coordinates | the scale should be 0.001 |
| `MapUnit` missing | it works, but unit conversion goes wrong later |

Report the coordinate system, the origin, the rotation, where that is, and what
does not fit together.

## Writing

This is an edit: `change/editing.md` applies. Get the origin, the height, the rotation
and the coordinate system from the user or a surveyor. Never estimate them from an
address.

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
- The code is for coordinate systems in metres. Some count in feet, as in the USA;
  `pyproj.CRS(name).axis_info[0].unit_name` says so. Then `MapUnit` must be that foot,
  and `Scale` the number of such feet in one project unit.
- Keep the building near its own origin and let the map conversion place it. Do
  not move the geometry to map coordinates: with numbers in the millions, viewers
  start to jitter and thin parts disappear.
- Verify with a second known point, not with the origin you just typed in: compare
  `auto_xyz2enh` with the surveyor's value.

## Several models of one project

They must share the same map conversion, or none. Compare them before any clash
check: `scripts/compare.py` shows `map` and `true_north_degrees` for both files.
Models that are offset by a round number, or turned by the same angle, were
exported from different base points. Fix that in the authoring tools rather than in
the IFC.
