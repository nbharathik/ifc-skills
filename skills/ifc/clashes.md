# Clashes and clearances

Part of the `ifc` skill. Read this before looking for collisions or measuring
distances between elements.

**Before anything else, check that the models share an origin.** Draw both with
`scripts/snapshot.py`, or compare their extents in metres. Two models that do not
overlap have no clashes, and that is not good news.

Different length units do not matter: the geometry engine works in metres. Load
both files into one tree:

```python
import multiprocessing
import ifcopenshell.geom

try:
    tree = ifcopenshell.geom.tree(backend="opencascade.trianglebvh")  # needed from 0.9 on
except TypeError:
    tree = ifcopenshell.geom.tree()
for file, wanted in ((model_a, group_a), (model_b, group_b)):
    shapes = ifcopenshell.geom.iterator(
        ifcopenshell.geom.settings(), file, multiprocessing.cpu_count(), include=wanted)
    if shapes.initialize():
        while True:
            tree.add_element(shapes.get())
            if not shapes.next():
                break

found = tree.clash_intersection_many(group_a, group_b, tolerance=0.01, check_all=True)
pairs = {}
for clash in found:
    a, b = sorted((clash.a.get_argument(0), clash.b.get_argument(0)))  # GlobalIds
    if a != b:
        pairs[a, b] = max(clash.distance, pairs.get((a, b), 0))
```

Leave out `IfcFeatureElement`, spaces and annotations. Openings are cut before the
check, so a duct through a proper opening is no clash.

- `clash_intersection_many` is the one to use. `clash_collision_many` is quicker
  but misses a pipe that lies completely inside a slab.
- `clash_clearance_many(a, b, clearance=0.05, check_all=True)` finds pairs that are
  closer than the clearance, with the distance.
- `a` and `b` of a result may come from either group. Sort them, as above.
- **Drop pairs that only touch.** A wall standing on a slab is sometimes reported
  as a deep clash. If the bounding boxes of the two overlap by less than the
  tolerance in any direction, it is contact.
- IfcClash wraps the same functions. Its 0.9 version does not run with
  IfcOpenShell 0.8.

**From a list to a finding:**

1. Remove what is meant to be: a door in its wall, parts of one assembly, a
   hanger and its pipe, insulation around the same pipe.
2. Group by the element that has to give way, usually the wall or the slab. In one
   public building 82 pairs were 42 walls with 72 ducts and fittings.
3. Give the tolerance, the classes checked and the number left out: "42 walls are
   pierced by ducts without an opening, checked with 1 cm tolerance; 6 door
   contacts ignored."
4. Offer the result as BCF (`issues.md`), one issue per wall or per area.

A clash is a question to the designers. The model does not know whether the
opening is missing or the duct is wrong.
