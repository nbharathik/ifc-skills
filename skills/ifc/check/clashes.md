# Clashes and clearances

Part of the `ifc` skill. Read this before looking for collisions or measuring
distances between elements.

Run `scripts/clash.py` from this skill's folder. It is read-only:

```text
python <skill folder>/scripts/clash.py arc.ifc "IfcWall, IfcSlab" mep.ifc "IfcDuctSegment, IfcDuctFitting" --out .ifc-skills/clashes.csv
```

It takes two groups of elements, each as a file and a query in IfcOpenShell's
selector syntax, and measures the space that two elements share.

- **First check that both files share an origin.** The answer holds the extent of
  each group in metres. Two models that do not meet have no clashes, and that is not
  good news. Look at both with `scripts/snapshot.py`, and see `measure/georeferencing.md`.
- Different length units do not matter.
- To check a model against itself, name the same file twice.
- Openings are cut first, so a duct through a proper opening is no clash. What only
  touches is no clash either: the shared space must be thicker than `--tolerance`,
  1 cm unless you say otherwise. Thinner pipes and sheets are found when they go through.
- `--clearance 0.05` also lists the pairs with less than 5 cm between them.
- For the distance between two elements, use their GlobalIds as queries, in single
  quotes because of the `$` in some of them, and a clearance that is surely larger.
- `unclear` means that one of the two is only a face or an open surface, so it has no
  inside. Look at these pairs yourself.
- In IFC2X3, ducts, pipes and cable conduits are all `IfcFlowSegment` and
  `IfcFlowFitting`, and only the class of the type tells them apart. This query finds the
  ducts: `'IfcDistributionElement, query:"type.class"*=Duct'`.

Do not use IfcOpenShell's own `clash_intersection_many` or `clash_collision_many`, nor
IfcClash, which is built on them. The first missed 31 of 112 clashes between two public
models, and it can miss most of them when a model lies a kilometre from its origin. The
second does not see what lies completely inside something else.

**From a list to a finding:**

1. Remove what is meant to be: parts of one assembly, an air outlet in its ceiling, a
   hanger and its pipe, insulation around the same pipe, a planned opening that is
   modelled as an element.
2. Group by the element that has to give way, usually the wall or the slab. In those
   two models 112 pairs were 44 walls with 102 ducts and fittings.
3. Give the tolerance, the classes checked and the number left out: "44 walls are
   pierced by ducts without an opening, checked with 1 cm tolerance; 6 door
   contacts ignored."
4. Offer the result as BCF (`check/issues.md`), one issue per wall or per area. `x`, `y` and
   `z` of a clash are a point for the camera.

A clash is a question to the designers. The model does not know whether the
opening is missing or the duct is wrong.
