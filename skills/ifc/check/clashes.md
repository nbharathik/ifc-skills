---
name: clashes
description: Collisions and distances between elements. Read before looking for clashes, in one model or between two, and before measuring a clearance.
---

# Clashes and clearances

## Steps

1. **Run** `clash.py` with two groups of elements, each a file and a query in the selector
   syntax of IfcOpenShell. It is read-only and measures the space that two elements share:

   ```text
   python <skill folder>/scripts/clash.py arc.ifc "IfcWall, IfcSlab" mep.ifc "IfcDuctSegment, IfcDuctFitting" --out .ifc-skills/clashes.csv
   ```

   - To check a model against itself, name the same file twice. Different units of length do
     not matter.
   - Openings are cut first, so a duct through a proper opening is no clash. What only
     touches is none either: the shared space must be thicker than `--tolerance`, 0.01 m
     unless you say otherwise. Thinner pipes and sheets are found when they go through.
   - `--clearance 0.05` also lists the pairs with less than 5 cm between them. For the
     distance between two elements, use their GlobalIds as queries, in single quotes because
     of the `$` in some of them, and a clearance that is surely larger.

2. **Check that both files share an origin.** The report holds the extent of each group in
   metres. Two models that do not meet have no clashes, and that is not good news. Look at
   both with `scripts/snapshot.py`, and see `measure/georeferencing.md`.

3. **Remove what is meant to be**: parts of one assembly, an air outlet in its ceiling, a
   hanger and its pipe, insulation around the same pipe, a planned opening that is modelled
   as an element. Look yourself at the pairs marked `unclear`: one of the two is only a face
   or an open surface, so it has no inside.

4. **Group** by the element that has to give way, usually the wall or the slab. 112 pairs
   can be 44 walls.

5. **Report** it as a question to the designers, because the model does not know whether the
   opening is missing or the duct is wrong. Give the tolerance, the classes checked and the
   number left out: "44 walls are pierced by ducts without an opening, checked with 1 cm
   tolerance; 6 door contacts ignored." Offer it as BCF (`check/issues.md`), one issue per
   wall or per area; `x`, `y` and `z` of a clash are a point for the camera.

## Pitfalls

- In IFC2X3, ducts, pipes and cable conduits are all `IfcFlowSegment` and `IfcFlowFitting`,
  and only the class of the type tells them apart. This query finds the ducts:
  `'IfcDistributionElement, query:"type.class"*=Duct'`.
- Do not use `clash_intersection_many` or `clash_collision_many` of IfcOpenShell, nor
  IfcClash, which is built on them. The first missed 31 of 112 clashes between two public
  models. The second does not see what lies completely inside something else.
