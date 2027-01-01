---
name: issues
description: BCF files (.bcf, .bcfzip), in which viewers and coordination tools exchange issues. Read before writing or reading one.
---

# Issues in BCF

**One issue per problem, not per element.** "7 internal doors on level 2 have no fire
rating" is one issue with seven elements selected. Group by rule, then by storey, type or
discipline, and ask if you expect more than about 30. Do not use IfcTester's own BCF reporter:
it writes one issue for every failing element.

The `bcf` package comes with IfcTester; alone it is `bcf-client`.

## Writing

```python
import datetime, uuid
import numpy as np
import bcf.v2.bcfxml, bcf.v2.model  # BCF 2.1, which most programs read; bcf.v3 is 3.0
import ifcopenshell.geom, ifcopenshell.util.shape
from xsdata.models.datatype import XmlDateTime

settings = ifcopenshell.geom.settings()
settings.set("use-world-coords", True)
shape = ifcopenshell.geom.create_shape(settings, elements[0])
centre = ifcopenshell.util.shape.get_bbox_centroid(shape.geometry)  # metres

issues = bcf.v2.bcfxml.BcfXml.create_new("Fire safety check")
topic = issues.add_topic(
    title="Walls without a fire rating",
    description="2 of 9 walls have no Pset_WallCommon.FireRating on the wall or its type.",
    author="name@example.com", topic_type="Issue", topic_status="Open",
)
now = XmlDateTime.from_datetime(datetime.datetime.now(datetime.timezone.utc))
topic.topic.creation_date = now  # the library writes local time and does not say so
view = topic.add_viewpoint_from_point_and_guids(  # camera near the first, all selected
    np.array(centre), *[e.GlobalId for e in elements])
topic.comments = [*topic.comments, bcf.v2.model.Comment(
    guid=str(uuid.uuid4()), author="name@example.com", date=now,
    comment="Both use types without a rating.",
)]
issues.save("issues.bcfzip")
```

- The title says what is wrong and where, the description the rule, the count and the
  denominator. Ask for the author's e-mail address; never invent one.
- A picture makes an issue readable without the model. Draw it with
  `scripts/snapshot.py --mark` and attach it before saving:

  ```python
  view.snapshot = open("issue.png", "rb").read()
  topic.markup.viewpoints[0].snapshot = "snapshot.png"  # in 3.0: topic.topic.viewpoints.view_point[0]
  ```

- Load the file again, and compare the number of issues and of selected elements with what
  you meant to write.

## Reading

`bcf.bcfxml.load(path)` finds the version. `file.topics` maps ids to topics:
`topic.topic.title`, `topic_status`, `assigned_to`, `topic.comments`, and for each of
`topic.viewpoints.values()` the elements in `get_selected_guids()`. Look every GlobalId up
with `model.by_guid` inside a `try`, and report how many are missing: the issues may belong
to an older version of the model.

## Pitfalls

- `BcfXml.add_comment` does nothing and does not complain. Add comments as above.
- `add_viewpoint(element)` aims at the placement of the element. In real exports that is
  more than 10 m away from the shape for up to a quarter of the elements. Use the centre, in
  metres, as above.
- Files from before BCF 2.0 have no `bcf.version` entry and fail with a `KeyError`. Open the
  zip yourself and read each `markup.bcf` as XML.
