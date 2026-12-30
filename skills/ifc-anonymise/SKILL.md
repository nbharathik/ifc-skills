---
name: ifc-anonymise
description: Use before an IFC model leaves the team, for example for publication, research, a support ticket, a tender or a training dataset, to find and remove names of people and companies, addresses, coordinates, project names, e-mail addresses and file paths, and to prove that they are gone. Also for "anonymize", "scrub", "strip personal data", "GDPR" or "DSGVO" requests about .ifc files.
license: MIT
metadata:
  version: "0.2.0"
---

# Anonymising IFC models

**Be honest about the limit.** The shape itself can give a building away, and so can
room names, a rare product or a logo. The program removes what can be found by field
and by word, and lists what it is not sure about. It is not legal advice and no
guarantee of anonymity; say that when the user asks about data protection law.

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
examples, and the `you_decide` part. The printed report stops at 40 values per list:
`different_values` is the real number, and `findings.json` has them all, so read the
room names there. Do not paste every name into the conversation.

`findings.json` is itself a list of everything personal. Keep it in `.ifc-skills/`,
which the program sets up so that git ignores it, and delete it when the job is done.

`clean_removes` goes away without further questions: people, organisations,
addresses, location, project names, properties of the project, the site and the
building that are called Client, Verfasser, Projektnummer and the like, and e-mail
addresses, phone numbers and file paths in any text. A bridge, a road or a railway
counts as a building. A removed name also goes wherever else it appears. A name that
stands only in the description of the project or in the file name is not known to the
program: pass it as `--term`. The software and the companies that only made it stay
(`software_stays`).

`you_decide` needs a person:

- properties of other elements with such names, also when they hold numbers, for
  example `Rechtswert = 312700.25`
- `parts of removed names in other texts`: short names, postal codes and single words
  of a longer name. Replacing them everywhere could damage the model
- room and zone names ("Office Dr. Weber"), descriptions, documents and schedules, web
  addresses, numbers that look like a phone number
- shapes that sit at real map coordinates

`names_of_other_text_properties` lists every other property that holds text. The
program knows German and English names only, and nobody can tell from the name what
someone typed into Bemerkung or Comments. Look into those, and pass what has to go as
`--property`.

## 3. Clean

```text
python <this folder>/scripts/anonymise.py clean model.ifc shared.ifc --term "Lindenhof=Building A" --property Client --new-ids
```

| option | effect |
|---|---|
| `--term "old=new"` | replaces a word everywhere, also inside longer texts; without `=` it becomes "removed". Repeat it |
| `--property NAME` | blanks every property with this name. Repeat it |
| `--keep a,b` | leaves groups alone: `people`, `organisations`, `addresses`, `location`, `project`, `texts`. The names of kept people, organisations and addresses are not replaced in other texts either. A person who is not kept also goes from a kept `project` |
| `--new-ids` | new GlobalIds, so nobody can match the elements by their id, also where a program repeats the id in a name, a tag or a property. Issues and schedules that refer to the old ids no longer fit. The element numbers that Revit writes into tags and names stay |

Think of the words nobody put in a field: the client's short name, the street, the
project code, the architect's initials in type names. Ask for them and pass each as
a `--term`. `not_listed` in the report says what the program does not show you.

## 4. Read the proof

- `result` says in one sentence what is left to do. Exit code 0 only means that
  `still_present` is empty: every name that was removed is gone. It says nothing about
  names that nobody looked for.
- If `still_present` is not empty, it says where each value was found; add a `--term`
  or a `--property` and clean again from the original, with `--replace` to write over
  the earlier copy.
- `also_replaced_elsewhere` shows names that were replaced in other texts. If one of
  them is an ordinary word, as in the colour "Weiß" after a person called Weiß, clean
  again with `--term "Weiß=Weiß"`: the same word on both sides leaves it alone.
- `inside_longer_words` shows the words in which a removed name survives, such as a
  street named after a person. Pass each word that has to go as a `--term`. Names of
  fewer than four letters are not listed: search the new file for them yourself.
- `you_decide` is computed again from the new file. Go through it once more.
- `before` and `after` must match.

Then run `compare.py` from the `ifc` skill on both files. Only names, location and
the texts you replaced may differ. With `--new-ids`, compare a copy that was cleaned
without it: what has a new name and a new id counts as deleted and added.

## 5. Before it is sent

- The file name often contains the project. So do the folder, the zip archive and
  the pictures that go with it.
- With `--new-ids`, a file ending in `.ids.json` next to the copy links the new ids to
  the old ones. It undoes the anonymisation, so never send it along. It is also the
  only way back to the old ids: ask the user whether to keep it, and where.
- Linked files (textures, documents, other models) are not cleaned.
- If the shapes sit at map coordinates, deleting the georeferencing does not hide
  the place. Move the model to the origin first (`cleaning.md` in the `ifc` skill) and
  clean the result.

## Things that do not work

- **Searching or replacing in a text editor.** IFC writes "Müller" as
  `M\X2\00FC\X0\ller`, so a search for the name finds nothing although it is there.
- **IfcPatch `PurgeData`.** It deletes all properties, types and materials, and
  leaves the author in the file header and the map coordinates in place.
