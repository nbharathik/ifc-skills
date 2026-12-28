---
name: ifc-anonymise
description: Use before an IFC model leaves the team, for example for publication, research, a support ticket, a tender or a training dataset, to find and remove names of people and companies, addresses, coordinates, project names, e-mail addresses and file paths, and to prove that they are gone. Also for "anonymize", "scrub", "strip personal data", "GDPR" or "DSGVO" requests about .ifc files. Works on a copy and keeps shapes, types, materials and properties.
license: MIT
metadata:
  version: "0.2.0"
---

# Anonymising IFC models

IFC files say more than people expect: login names, office addresses, the exact
coordinates of the site, and file paths such as `C:\Users\...` in the name of a
schedule. This skill finds and removes them and then searches the new file for every
removed value.

**Be honest about the limit.** The shape itself can give a building away, and so can
room names, a rare product or a logo. This removes what can be found by field and by
word. It is not legal advice and no guarantee of anonymity; say that when the user
asks about data protection law.

Setup: Python 3.10+ and IfcOpenShell 0.8.4 or later, below 0.10. The script is
`scripts/anonymise.py` in this folder. It never changes the original.

## 1. Ask two things

- **Who gets it, and what must still work?** Partners who coordinate need the
  location and the GlobalIds. A public dataset needs neither.
- **What is secret here?** Client, address, project name, product, or only the
  people?

## 2. Scan

```text
python <this folder>/scripts/anonymise.py scan model.ifc --out .ifc-skills/findings.json
```

Show the user a short summary: how many findings per group, with one or two
examples, and the whole `you_decide` part. Do not paste every name into the
conversation.

`findings.json` is itself a list of everything personal. Keep it in `.ifc-skills/`,
which git ignores, and delete it when the job is done.

`clean_removes` goes away without further questions: people, organisations,
addresses, location, project names, and e-mail addresses, phone numbers and file
paths in any text. Companies that only made the software stay.

`you_decide` needs a person: room names ("Office Dr. Weber"), properties called
Client, Author or Bearbeiter, documents and schedules, web addresses, and shapes that
sit at real map coordinates.

## 3. Clean

```text
python <this folder>/scripts/anonymise.py clean model.ifc shared.ifc --term "Lindenhof=Building A" --property Client --new-ids
```

| option | effect |
|---|---|
| `--term "old=new"` | replaces a word everywhere, also inside longer texts; without `=` it becomes "removed". Repeat it |
| `--property NAME` | blanks every property with this name. Repeat it |
| `--keep a,b` | leaves groups alone: `people`, `organisations`, `addresses`, `location`, `project`, `texts` |
| `--new-ids` | new GlobalIds, so nobody can match the file with the original. Issues and schedules that refer to the old ids no longer fit |

Think of the words nobody put in a field: the client's short name, the street, the
project code, the architect's initials in type names. Ask for them and pass each as
a `--term`.

## 4. Read the proof

- `still_present` must be empty. If not, it says where each value was found; add a
  `--term` or a `--property` and clean again from the original.
- `inside_longer_words` lists values that survive inside other words, such as a
  street name made from a removed surname. Look at each one.
- `you_decide` is computed again from the new file. Go through it once more.
- `before` and `after` must match.

Then run `compare.py` from the `ifc` skill on both files. Only names, location and
the texts you replaced may differ.

## 5. Before it is sent

- The file name often contains the project. So do the folder, the zip archive and
  the pictures that go with it.
- With `--new-ids`, a file ending in `.ids.json` links the new ids to the old ones.
  It undoes the anonymisation: keep it inside, never send it along.
- Linked files (textures, documents, other models) are not cleaned.
- If the shapes sit at map coordinates, deleting the georeferencing does not hide
  the place. Move the model to the origin on the copy first (`cleaning.md` in the
  `ifc` skill).

## Things that do not work

- **Searching the file with a text editor.** IFC writes "Müller" as
  `M\X2\00FC\X0\ller`, so a search for the name finds nothing although it is there.
- **IfcPatch `PurgeData`.** It deletes all properties, types and materials, which
  makes the model useless, and leaves the author in the file header and the map
  coordinates in place.
- **Search and replace on the raw text.** It breaks references and encodings.
