---
name: viewer
description: The IFC Viewer extension in the editor, which shares what the user selected and highlights elements. Read when the folder .ifc-skills/viewer/ exists, or when the user wants to see something in the viewer.
---

# IFC Viewer in the editor

The viewer is an extension for VS Code and editors built on it, such as Cursor. You and the
viewer talk through files in `.ifc-skills/viewer/` at the root of the folder that is open in
the editor (walk up from the current directory to find it). The viewer makes that folder when
the user connects it. Never create it, and change nothing in it except as described here. The
viewer shows; the file answers: never read numbers off the viewer.

## Steps

1. **Is it connected?** `state.json` has `"open": true` and a `heartbeatAt` (ISO 8601, UTC) no
   older than 3 times `heartbeatSeconds` (default 10). If a read fails, retry after about
   50 ms. If it is not connected, ignore the rest of `state.json`, and ask if there are several
   `.ifc` files. Mention the viewer only when the user wants to see something: "Open the model
   in the IFC Viewer in your editor, click Agent in the status bar, then Connect to agent."
2. **Read what the user means.** `state.json` holds `models` (each with a `path` relative to
   that folder, and `active`), `selection` (at most one entry per open model, with `model`,
   `globalId`, `ifcClass` and `name`) and `highlights`. For "this" or "the selected wall",
   query that GlobalId instead of asking for one. If a model has `"dirty": true`, the user
   changed it and has not saved: ask them to save, or say that your answer comes from the saved
   file.
3. **Send a command.** Write JSON to `inbox/<id>.json.tmp`, then `os.replace` it to
   `inbox/<id>.json`. Fields:
   - `protocol: 1`; `id` (letters, digits, `.`, `_`, `-`, unique, for example `hl-` plus a
     uuid); `createdAt` in epoch milliseconds (commands older than 60 s are refused)
   - `op`: `open`, `reload`, `select`, `highlight`, `isolate`, `fit` or `clear`
   - `model`: the path relative to the folder, with forward slashes
   - `globalIds`, at most 50,000; `label` and `color` for highlights, where the same label
     replaces its group; `what` for clear: `highlight`, `isolate`, `selection` or `all`
4. **Read the answer** from `outbox/<id>.json`, every 100 to 200 ms for up to 60 s (`open`
   waits for the model to load), and delete it. It has `ok`, `requested`, `applied`, `missing`
   and, on failure, `error`. Branch on `ok`, never on the error text; `ok` with some `missing`
   is a normal partial success. If no answer comes, delete your inbox file.
5. **Report** "highlighted `applied` of `requested`", and name the `missing` ids.

Offer to highlight after a query that returns elements. After an edit, highlight the changed
GlobalIds in the edited copy with the label "changed by agent"; the viewer opens it by itself.

## Pitfalls

- Storeys, buildings, curtain walls and stairs expand to everything below them: send the
  storey, not tens of thousands of ids. Types, property sets, zones and systems do not
  resolve: expand them to elements first.
