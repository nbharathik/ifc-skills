# Building services: systems and networks

Part of the `ifc` skill. Read this for questions about pipes, ducts, cables and
equipment that go beyond counting.

A file can describe services in two independent ways. Say which one you used.

- **Systems** are named groups: "Supply Air 01" has these members.
- **Ports** are physical connections: this duct is joined to that elbow.

Functions in `ifcopenshell.util.system`: `get_system_elements(system)`,
`get_element_systems(element)`, `get_ports(element)`, `get_port_element(port)`,
`get_connected_port(port)`, `get_connected_to(element)`,
`get_connected_from(element)`. They work for IFC2X3 and IFC4.

**Common questions:**

| question | approach |
|---|---|
| What is in system X? | `get_system_elements`, then keep `is_a("IfcElement")`. Ports are members too: in one real model 1,912 members are 638 elements |
| What is connected to this? | for each of `get_ports(el)`, `get_connected_port`, then `get_port_element` |
| Is everything connected? | walk from element to element over connected ports in both directions and count the separate networks |
| Open ends | ports without a connected port, grouped by element class. Some are right: the outside of a unit, a terminal's room side |
| Elements in no system | loop over `IfcDistributionElement`, and over proxies that have ports, with `get_element_systems` |
| What does a valve shut off? | take it out and walk again. Only valid when nearly all ports are connected |

**Traps:**

- From IFC4 on, `by_type("IfcSystem")` also returns every `IfcZone`, a group of rooms.
- `get_connected_to` and `get_connected_from` follow the flow direction. Real files
  mix `SOURCE`, `SINK` and `SOURCEANDSINK`, so use `get_connected_port` when you
  want to know what is joined.
- A network is not a system. Supply, return, outside and exhaust air meet in the
  air handling unit, so a whole ventilation plant is one network with four
  systems. Stop at equipment (`IfcEnergyConversionDevice`,
  `IfcFlowMovingDevice`, air handling units) to separate them.
- Many files have systems and no ports. Then the model does not say what is
  connected. Do not guess from distances unless the user asks for it, and then
  call it a guess.
- IFC2X3 has only general classes such as `IfcFlowSegment` and `IfcFlowFitting`.
  Whether it is a duct or a pipe is in the type (`IfcDuctSegmentType`) or the
  system.
- System names carry project conventions ("ZUL", "AHU-2"). Ask what they mean
  instead of translating them.
- Sizes are often in vendor property sets, as text such as "200x100". Say which
  property you read. A plain number can be in another unit than the file: a Revit file in
  metres gives a 25 mm pipe the `Diameter` 0.082, in feet. Compare it with `Size` or the
  shape.

**Changing systems** is an edit (`change/editing.md`). `ifcopenshell.api.system` has
`add_system` (use `ifc_class="IfcDistributionSystem"`, or `IfcSystem` in IFC2X3),
`assign_system`, `add_port`, `connect_port(port1=, port2=, direction=)` and
`disconnect_port`. Place ports where the parts really meet, and check the walk
again afterwards.
