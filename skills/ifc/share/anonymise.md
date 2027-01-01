---
name: anonymise
description: Removing names, companies, addresses, coordinates and project data, with a proof that they are gone. Read before a model leaves the team, for example for publication, research, a support ticket, a tender or a training dataset.
---

# Anonymising a model

**Be honest about the limit.** The shape itself can give a building away, and so can room
names, a rare product or a logo. The program removes what can be found by field and by word,
and lists what it is not sure about. That is not legal advice and no guarantee of anonymity:
say so when the user asks about data protection law.

## Steps

1. **Ask two things.** Who gets the model, and what must still work? Partners who coordinate
   need the location and the GlobalIds, a public dataset needs neither. And what is secret:
   client, address, project name, product, or only the people?

2. **Scan.** The program writes a cleaned copy and never changes the original, so you do not
   need `change/editing.md` here:

   ```text
   python <skill folder>/scripts/anonymise.py scan model.ifc --out .ifc-skills/findings.json
   ```

   - `clean_removes` goes without further questions: people, organisations, addresses,
     location, project names, and e-mail addresses, phone numbers and file paths in any text.
     A removed name also goes wherever else it appears.
   - `you_decide` needs a person: room names ("Office Dr. Weber"), descriptions, documents,
     shapes at real map coordinates, and short names, postal codes and single words of a
     longer name, which could damage the model if they were replaced everywhere.
   - `names_of_other_text_properties` lists every other property that holds text. Nobody can
     tell from a name such as Comments or Bemerkung what someone typed in: read the values in
     the model, and pass what has to go as `--property`.

   Show the user the number of findings per group with one or two examples, and what
   `you_decide` asks. Do not paste every name into the conversation. The printed report
   shortens long lists: read the room names in `findings.json`. That file is itself a list of
   everything personal: leave it in `.ifc-skills/`, and delete it when the job is done.

3. **Ask for the words that stand in no field**: the client's short name, the street, the
   project code, the architect's initials in type names, and a name that is only in the file
   name or in the description of the project.

4. **Clean:**

   ```text
   python <skill folder>/scripts/anonymise.py clean model.ifc shared.ifc --term "Lindenhof=Building A" --property Client --new-ids
   ```

   | option | effect |
   |---|---|
   | `--term "old=new"` | replaces a word everywhere, also inside longer texts; without `=` it becomes "removed". Repeat it |
   | `--property NAME` | blanks every property with this name. Repeat it |
   | `--keep a,b` | leaves groups alone: `people`, `organisations`, `addresses`, `location`, `project`, `texts` |
   | `--new-ids` | new GlobalIds, so nobody can match the elements by their id. Issues and schedules that refer to the old ones no longer fit. The element numbers that Revit writes into tags and names stay |

5. **Read the proof.**
   - `result` says what is left to do. Exit code 0 only means that every name that was removed
     is gone. It says nothing about names that nobody looked for.
   - `still_present` must be empty. Otherwise add a `--term` or `--property` and clean again
     from the original, with `--replace`. If it says `header.name`, the word is in the name of
     the new file: choose another name.
   - `also_replaced_elsewhere` shows names that were replaced in other texts. If one is an
     ordinary word, as in the colour "Weiß" after a person called Weiß, clean again with
     `--term "Weiß=Weiß"`, which leaves it alone.
   - `inside_longer_words` shows words in which a removed name survives, such as a street named
     after a person. Names of fewer than four letters are not listed: search for them yourself.
   - `you_decide` is computed again from the new file: go through it once more.
   - `before` and `after` must match. Only an IFC2X3 file loses the properties of its map sets.

6. **Compare** both files with `scripts/compare.py`: only names, location and the texts you
   replaced may differ. With `--new-ids`, compare a copy that was cleaned without it.

7. **Before it is sent**, check the names of the file, the folder and the archive, and the
   pictures that go with it. Linked files (textures, documents, other models) are not cleaned.
   After `--new-ids`, a file ending in `.ids.json` next to the copy links the new ids to the
   old ones: never send it along. It is the only way back, so ask the user whether to keep it.

## Pitfalls

- If the shapes sit at map coordinates, deleting the georeferencing does not hide the place.
  Move the model to the origin first (`change/cleaning.md`) and clean the result.
- Do not search or replace in a text editor. IFC writes "Müller" as `M\X2\00FC\X0\ller`, so a
  search for the name finds nothing although it is there.
- Do not use `PurgeData` of IfcPatch. It deletes all properties, types and materials, and
  leaves the author and the map coordinates in place.
