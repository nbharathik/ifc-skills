---
tags: [ifc, ids]
max_turns: 60
timeout_seconds: 1500
allowed_tools: [Read, Glob, Grep, Skill, Bash, Write, Edit]
---

Write rules.ids for our IFC4 models: every external wall must have a fire rating of F30,
F60 or F90, and every door must be at least 90 cm wide. You can test it on model.ifc.
