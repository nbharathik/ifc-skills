---
name: essentials
description: How an IFC model is built and how to work with one - schemas, files, links between objects, storeys, types, values, shapes, the basic calls, and the standards around IFC (bSDD, IDS, BCF, MVD, COBie). Read before explaining IFC or a model to someone, when you do not know where a model stores something, and when a file does not open.
---

# IFC essentials

IFC (Industry Foundation Classes) is the open standard for models of buildings and
infrastructure, published by buildingSMART as ISO 16739-1.

Contents: schemas, files, objects and links, storeys and rooms, types, values, shapes and
positions, other content, what a model does not say, basic calls, standards around IFC.

## Schemas

| `model.schema` | version, with a link to its documentation |
|---|---|
| `IFC2X3` | [TC1](https://standards.buildingsmart.org/IFC/RELEASE/IFC2x3/TC1/HTML/), older and still very common |
| `IFC4` | [ADD2 TC1](https://standards.buildingsmart.org/IFC/RELEASE/IFC4/ADD2_TC1/HTML/), ISO 16739-1:2018 |
| `IFC4X3` | [ADD2](https://ifc43-docs.standards.buildingsmart.org/), ISO 16739-1:2024; adds roads, railways, bridges, ports and alignments |

Names differ between them, so check the schema before you name anything:

| | IFC2X3 | IFC4 and IFC4X3 |
|---|---|---|
| Walls, slabs, doors together | `IfcBuildingElement` | the same, in IFC4X3 `IfcBuiltElement` |
| Ducts, pipes, cables | `IfcFlowSegment`, `IfcFlowFitting` | `IfcDuctSegment`, `IfcPipeFitting` and so on |
| Types of doors and windows | `IfcDoorStyle`, `IfcWindowStyle` | `IfcDoorType`, `IfcWindowType` |
| Kind of a wall, door or room | not on the element; rooms have `InteriorOrExteriorSpace` | `PredefinedType` |
| Sets of quantities | `BaseQuantities`, or a name of the program's own | `Qto_WallBaseQuantities` and so on |

## Files

- `.ifc` is text in the STEP format (ISO 10303-21), and `.ifczip` the same, zipped. `.ifcxml`
  is the XML form, which IfcOpenShell does not read: ask for an `.ifc`.
- `SchemaError` on opening: no version reads release candidates such as IFC4X3_RC2, and 0.9 no
  IFC4X1, IFC4X2 or an IFC4X3 that is not IFC4X3_ADD2, which 0.8.5 reads. Otherwise ask for an
  export as IFC4 or IFC4X3_ADD2.
- `model.header` says where a file comes from: program, time and author in `file_name`, and the
  model view (MVD, see the end) in `file_description`. Read it before you trust anything odd.

## Objects and links

Elements, rooms, storeys, types, property sets and the links between them derive from
`IfcRoot` and have a `GlobalId` of 22 characters, which stays when the file is saved again.
Materials, single properties and points have none. `Name` is free text and often not unique:
one real model has 934 walls with 17 names.

Links are objects too. The helpers in `SKILL.md` follow most of them for you:

| what it says | link | where to read it |
|---|---|---|
| a part of something: a storey of a building, a room of a storey, a flight of a stair | `IfcRelAggregates` | `Decomposes`, back `IsDecomposedBy` |
| a wall on a storey, a chair in a room | `IfcRelContainedInSpatialStructure` | `ContainedInStructure`, back `ContainsElements` |
| the type | `IfcRelDefinesByType` | `IsTypedBy`, in IFC2X3 `IsDefinedBy` |
| properties and quantities | `IfcRelDefinesByProperties` | `IsDefinedBy` |
| material, codes, documents | `IfcRelAssociatesMaterial`, `IfcRelAssociatesClassification`, `IfcRelAssociatesDocument` | `HasAssociations` |
| a hole in a wall, and the door in it | `IfcRelVoidsElement`, `IfcRelFillsElement` | `HasOpenings`, then `HasFillings`; from the door `FillsVoids` |
| systems, zones and other groups | `IfcRelAssignsToGroup` | `HasAssignments`, back `IsGroupedBy` |
| walls that join, ports that are connected | `IfcRelConnectsPathElements`, `IfcRelConnectsPorts` | `ConnectedTo`, `ConnectedFrom` |
| the surfaces around a room, for energy analysis | `IfcRelSpaceBoundary` | `BoundedBy` of the room, back `ProvidesBoundaries` |

## Storeys and rooms

`IfcProject` > `IfcSite` > `IfcBuilding` > `IfcBuildingStorey` > `IfcSpace`: each is a part of
the one before. Elements are not parts of a storey but contained in it, and of a stair, roof or
curtain wall only the whole is: its parts have no storey of their own. In IFC4X3 an
`IfcBridge`, `IfcRoad`, `IfcRailway` or `IfcMarineFacility` can stand in place of the building,
with parts such as `IfcBridgePart` in place of storeys.

## Types

An element (`IfcWall`) may have a type (`IfcWallType`), which holds what its elements share:
properties (in `HasPropertySets`), materials and often the shape. Some values are only there.
`PredefinedType` says which kind it is: an `IfcCovering` can be a `CEILING`, `FLOORING`
or `CLADDING`. `USERDEFINED` means that the kind is free text in `ObjectType`, on a type in
`ElementType`. `element_util.get_predefined_type(el)` returns that text.

## Values

- **Properties.** `Pset_*` are the standard sets, each made for certain classes. All others
  come from a program or a company: valid, but not standard. A property usually holds one typed
  value (`IfcPropertySingleValue` with an `IfcLabel`, `IfcBoolean` or `IfcLengthMeasure`).
  `get_psets` returns a list for an enumeration or a list, a dictionary for a range, a table or
  a complex property, and leaves out references to other objects.
- **Quantities** are lengths, areas, volumes, weights, counts and times (`IfcQuantityLength`
  and so on), in IFC4X3 also plain numbers. Many programs write them only if an option of the
  export is on.
- **Units** are declared once, on the project: SI units with a prefix such as `MILLI`, or
  others such as feet. The `Name` of a unit is `METRE` even in a millimetre file, because the
  prefix is stored separately. A building 40,000 units long is in millimetres.
- **Materials** are one `IfcMaterial`, an `IfcMaterialList`, layers (`IfcMaterialLayerSet`, for
  walls and slabs), or from IFC4 on profiles (`IfcMaterialProfileSet`, for beams and columns)
  and constituents (`IfcMaterialConstituentSet`, such as the frame and the glass of a window).
- **Classification** gives an element a code of a system such as Uniclass or of bSDD, through
  an `IfcClassificationReference`, often with a web address in `Location`.

## Shapes and positions

- An element can have several shapes. Their `RepresentationIdentifier` tells them apart:
  `Body` in 3D, `Axis`, `FootPrint`, `Box`, `Annotation`. A `Body` is a solid pulled along a
  path, a closed surface, a mesh, or a copy of the shape of the type (`IfcMappedItem`).
- A hole is an element too (`IfcOpeningElement`), which the program subtracts from the wall.
- Positions are relative: the wall to its storey, the storey to the building, and so on. The
  place on the map is stored apart from them (`measure/georeferencing.md`).

## Other content

| what | classes |
|---|---|
| Building services, joined at ports | `IfcDistributionSystem`, `IfcDistributionPort` (`measure/systems.md`) |
| Groups of rooms or elements, independent of the storeys | `IfcZone`, `IfcGroup` |
| Axes and 2D drawings, which are not physical things | `IfcGrid`, `IfcAnnotation` |
| Time (4D) and money (5D) | `IfcWorkSchedule`, `IfcTask`, `IfcCostSchedule` (`measure/time-and-cost.md`) |
| Links to outside information | `IfcDocumentReference`, `IfcLibraryReference` |
| Structural analysis, apart from the real beams | `IfcStructuralAnalysisModel` |
| The line of a road or railway, in IFC4X3 | `IfcAlignment` |

## What a model does not say

- A model is one export, from one program, at one moment. Where it is silent, say so: the
  building may still have it.
- What is missing was often left out by the model view or an option of the export. A new export
  is better than a guess.
- `IfcBuildingElementProxy` means that the program did not know a better class.
- One project is usually several files: architecture, structure, building services. They must
  share an origin. Each has its own units, and the same storey often has another GlobalId in
  each.

## Basic calls

- `ifcopenshell.open(path)` opens a file. `model.by_type("IfcWall")` gives all walls, with
  subclasses: a list on 0.8 and a tuple on 0.9, so join two results with `[*a, *b]`.
  `model.by_guid(global_id)` gives one element.
- `el.is_a()` is its class, and `el.is_a("IfcElement")` also knows the classes above it.
  `el.get_info()` has all attributes, `model.get_inverse(el)` everything that refers to it.
- An attribute that a class does not have raises an `AttributeError`, and many are empty: read
  them with `getattr(el, "HasOpenings", ())`.
- `dir(ifcopenshell.util.element)` lists the helpers of a module. If there is none for the job,
  loop over `by_type` and the attributes, and say so. All of it is in the
  [documentation](https://docs.ifcopenshell.org/).

## Standards around IFC

| standard | what it is |
|---|---|
| [bSDD](https://search.bsdd.buildingsmart.org/), buildingSMART Data Dictionary | classes and properties of IFC and many other publishers, each with a fixed web address (`check/names.md`) |
| [IDS](https://github.com/buildingSMART/IDS), Information Delivery Specification | a list of what a model must contain, which programs can check (`check/ids.md`) |
| BCF, BIM Collaboration Format | issues that point at elements by GlobalId (`check/issues.md`) |
| MVD, Model View Definition | the part of IFC that an export is made for: Coordination View in IFC2X3; in IFC4 Reference View, to look at and check, or Design Transfer View, to edit further |
| COBie | the part for handing a building over to its operator |
