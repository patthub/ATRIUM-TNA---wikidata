# ELB × Wikidata – ATRIUM TNA PoC

The user is the host at IBL PAN (Polish Literary Bibliography, Poznań). Talk to them in **Polish**; code, notebooks and
comments stay in English (shared with a Spanish guest).

## What this is
A proof of concept for a 5-day ATRIUM TNA visit (4 h/day) of **Ángel Obregón Sierra** (UNIR / UI1 / UOC; Wikidata
admin-level editor, bots, QuickStatements, OpenRefine). Project: *Enhancing the Quality and Interoperability of European
Literary Bibliographic Data through Wikidata*. Application: `docs/ATRIUM_TNA_Angel_Obregon.pdf`.
Visit plan (Claude Doc): https://claude.ai/artifact/J68BZW3qsGJHgBi2Y4i4d7

Goal of the PoC: on a **demo sample** (not the full 4.8 M records) show the whole loop:
measure → find problems → propose fixes (QuickStatements, ELB link corrections) → measure again.

The host's job is technical support: ELB data model, ELB pipeline, data access. Ángel brings the Wikidata know-how.

## Layout
```
scripts/harvest_elb.py        ELB API -> data/elb_entities.csv (default: 2000 PBL records)
scripts/build_notebooks.py    SOURCE OF TRUTH for notebooks/*.ipynb -> edit here, then rebuild
notebooks/01_baseline...      day 2 (and day 5): coverage, ID gaps, duplicates, VIAF mismatches, constraint violations; saves data/snapshot_*
notebooks/02_matching...      day 3: candidates for unlinked entities, QuickStatements from reviewed matches (writes nothing to Wikidata)
notebooks/03_how_ELB_reads... day 4: ranks / multiple values / deprecated / missing pl labels -> edge-case catalogue
notebooks/04_before_after     day 5: compare first vs latest snapshot
notebooks/05_persons_to_wikidata  persons: BN + VIAF enrichment -> Wikidata lookup by id / name -> status per person,
                              qs_create.txt, qs_add_ids.txt, elb_writeback.csv, history.csv (data/persons/)
notebooks/06_magazines_links   magazines: ELB magazine list -> Wikidata class/labels/ids -> verdict per magazine,
                              repair candidates, qs_create_magazines.txt, magazine_link_fixes.csv (data/magazines/)
scripts/build_dashboard.py    data/persons + data/magazines -> data/dashboard.html (template: dashboard/template.html)
tests/test_harvest.py         offline, saved API response in tests/fixtures/
tests/test_notebooks.py       offline, runs all 6 notebooks with mocked Wikidata
data/                         git-ignored working data
```

## Commands
```bash
python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
python scripts/harvest_elb.py                 # demo sample -> data/elb_entities.csv
python scripts/build_notebooks.py notebooks   # after editing notebook code
python tests/test_harvest.py && python tests/test_notebooks.py   # test_notebooks waits ~60 s (per-minute snapshot names)
jupyter lab notebooks/
python scripts/build_dashboard.py data   # after notebooks 05 / 06
# GitHub Pages: branch gh-pages of patthub/ATRIUM-TNA---wikidata holds only index.html (= dashboard.html);
# https://patthub.github.io/ATRIUM-TNA---wikidata/  (currently: test run on 50 persons)
```
ELB magazine list (HTML, used by notebook 06): `/en/results/magazines/{page}/0/r/100/simplelist`, 843 linked magazines
(2026-12-16). Records per magazine via API: `useFacet=with_roles_wiki:"QID|sourceMagazine"` (+ `withFacets=with_roles_wiki`).
On 2026-12-16 the HTML list started returning 403 to scripted requests after ~25 min of harvesting; the API was not tested
after that. Ask the ELB team before bulk runs.
Notebooks run both on Colab (Drive folder `MyDrive/ELB_Wikidata`) and locally (`data/`).

## ELB API (verified 2026-12-12)
- Search: `GET https://literarybibliography.eu/pl/api/biblio?lookfor=&type=allfields|title|author&page=&limit=(1-100)&sort=&resultSize=small|extended&withFacets=&useFacet=`
- **page × limit < 99 999 per query.** Split larger pulls by facet (e.g. `publishDate`, `source_db_str`).
- Facets return **max 100 values** (top counts) – not usable for full entity lists.
- `useFacet` needs the field also in `withFacets`. Example PBL filter: `useFacet=source_db_str:"Polska Bibliografia Literacka"` (1 238 683 records).
- Single record: `https://literarybibliography.eu/pl/results/biblio/record/{id}.{json|json?elb|mrk|marcxml|rdf|ris|btx|mrc}`
- Bulk downloads (`/import/data/*.mrk`, listed on /pl/home/sources) are the **raw source MARC files**; they probably lack ELB's
  Wikidata enrichment – check before relying on them.
- Totals: 4 777 867 records (CZ 2 330 167, PL 1 238 683, ES 653 041, FI 555 974).

### Record structure (`resultSize=extended` → `docs[].relations`, same as `.json?elb`)
- `relations.wikiQ`: `{QID: {role: 1}}` for all linked entities in the record.
- Entity groups: `persons`, `magazines` seen; places/corporates/events exist in facets (`with_roles_wiki` has
  `publicationPlace`, `subjectPlace`) but their group names in `relations` are **not verified yet** – check one record with a place.
  Each group: `{role: {key: entity}, all: {key: entity}}`; key = QID, or an 8-hex hash when unlinked (`wikiQ: null`).
- Entity fields: `wikiQ, viaf, name|title, ids, role, roles, biblio_label, bestLabel, nameML, year_born, year_death`.
- `bestLabel` = `name|dates|viaf|nkc|QID` (e.g. `Trojan, Josef|(1905-1965)|306139112|jk01140192|Q12026678`).
  `nkc` = Czech National Library authority id (Wikidata **P691**).

## Data-quality findings already seen (good demo material)
1. `pl.pl000432825`: magazine **"Konteksty"** linked to **Q96721958**, whose label is *"Konteksty Społeczne"* – likely a wrong match
   (PBL's *Konteksty* is the folk-art/anthropology journal). Wrong-link detection = high-value check.
2. Same record: Andruchowycz (Q452371) has `viaf: ""` but `bestLabel` carries VIAF 84215934 – ELB fields disagree internally.
3. Facet sample: entities with VIAF/NKC but **no QID** (e.g. `Novák, Arne|(1880-1939)|51814129|jk01090346`) → can be linked
   automatically via Wikidata `haswbstatement:P691=…` / `P214=…`. Cheapest coverage win.
Baseline coverage from the application: persons 64 %, places 76 %, journals 37 %, events 11 %, corporates 10 %.

## Next steps (suggested order)
1. Run the harvester on the demo sample; inspect `data/elb_entities.csv`; verify group names for places/corporates/events.
2. Add to notebook 02 a "link by identifier" step: unlinked entities with `viaf_id`/`nkc_id` → QID via SPARQL
   (`?item wdt:P691 "jk01090346"`), no human review needed beyond spot checks.
3. Add a label-similarity check to notebook 01 (ELB name vs Wikidata label/aliases) to catch Konteksty-type mismatches without VIAF.
4. Notebook 03 `elb_value()`: connect to the ELB record JSON to compare what ELB shows vs Wikidata ranks.

## Rules
- Never write to Wikidata from code here. Output QuickStatements / CSV for human review; bot runs are Ángel's, with a bot flag.
- Set a real contact in the `UA` User-Agent (notebook setup cell + harvester) – Wikimedia requires it.
- Be gentle with ELB: ≥0.5 s between API pages; it's a research infrastructure, not a CDN.
- Edit notebooks via `scripts/build_notebooks.py`, rebuild, run `tests/test_notebooks.py`.
