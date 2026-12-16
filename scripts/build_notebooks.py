"""Builds the ELB x Wikidata Colab notebooks. Usage: python build_nb.py OUTDIR"""
import sys, nbformat as nbf
from nbformat.v4 import new_notebook, new_markdown_cell as md, new_code_cell as code

OUT = sys.argv[1]

SETUP = r'''# --- Setup (same cell in every notebook) ---
import time, json, re, requests, pandas as pd
from pathlib import Path

# Where the data lives. On Colab: mount Drive and point to a shared folder.
try:
    from google.colab import drive
    drive.mount('/content/drive')
    DATA = Path('/content/drive/MyDrive/ELB_Wikidata')
except ImportError:  # local / Claude Code: repo's data/ folder
    DATA = Path('data') if Path('data').exists() else Path('../data')
DATA.mkdir(parents=True, exist_ok=True)
CSV = DATA / 'elb_entities.csv'   # ELB export, see README cell

UA = {'User-Agent': 'ELB-Wikidata-TNA/0.1 (IBL PAN; contact: CHANGE-ME@ibl.waw.pl)'}  # Wikimedia requires a real contact
SPARQL_URL = 'https://query.wikidata.org/sparql'
API_URL = 'https://www.wikidata.org/w/api.php'

def sparql(q):
    """Run a SPARQL query, return a DataFrame of plain string values."""
    for attempt in range(3):
        r = requests.get(SPARQL_URL, params={'query': q, 'format': 'json'}, headers=UA, timeout=120)
        if r.status_code == 429:
            time.sleep(int(r.headers.get('Retry-After', 30))); continue
        if r.status_code in (500, 502, 503, 504) and attempt < 2:   # WDQS timeout or overload
            time.sleep(10); continue
        r.raise_for_status()
        rows = r.json()['results']['bindings']
        return pd.DataFrame([{k: v['value'].rsplit('/', 1)[-1] if v['type'] == 'uri' and 'wikidata.org/entity/' in v['value'] else v['value']
                              for k, v in row.items()} for row in rows])
    raise RuntimeError('SPARQL: too many 429/5xx responses')

def api(**params):
    r = requests.get(API_URL, params={'format': 'json', **params}, headers=UA, timeout=60)
    r.raise_for_status()
    return r.json()

def get_json(url, **params):
    """GET returning parsed JSON, or None on 404. Used for BN and VIAF."""
    r = requests.get(url, params=params, headers={**UA, 'Accept': 'application/json'}, timeout=60)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()

def chunks(xs, n):
    xs = list(xs)
    for i in range(0, len(xs), n):
        yield xs[i:i + n]

def load_elb():
    df = pd.read_csv(CSV, dtype=str).fillna('')
    missing = {'elb_id', 'name', 'type', 'qid'} - set(df.columns)
    assert not missing, f'CSV is missing columns: {missing}'
    df['qid'] = df['qid'].str.strip().str.extract(r'(Q\d+)', expand=False).fillna('')
    return df
'''

README = '''## Input: `elb_entities.csv`
One row per ELB entity. Required columns:

| column | example | note |
|---|---|---|
| `elb_id` | `p12345` | ELB record id |
| `name` | `Szymborska, Wisława` | preferred name/label |
| `type` | `person` | one of `person`, `place`, `corporate`, `journal`, `event` |
| `qid` | `Q…` or empty | Wikidata link, if ELB has one |

Optional columns are kept and passed through (e.g. `viaf_id`, `nkc_id`, `nukat_id`, `elb_url`). `scripts/harvest_elb.py` produces this file from the ELB API. On Colab put it in `MyDrive/ELB_Wikidata/`; locally in `data/`.'''

IDS = r'''# Identifier properties checked per entity type. Edit freely.
ID_PROPS = {
    'P214': 'VIAF', 'P213': 'ISNI', 'P496': 'ORCID', 'P1207': 'NUKAT', 'P7293': 'PLWABN (BN)',
    'P691': 'NKC (CZ)', 'P227': 'GND', 'P244': 'LoC', 'P950': 'BNE', 'P1607': 'Dialnet author',
    'P1566': 'GeoNames',
}
BY_TYPE = {
    'person':    ['P214', 'P213', 'P496', 'P1207', 'P7293', 'P691', 'P227', 'P244', 'P950', 'P1607'],
    'corporate': ['P214', 'P213', 'P1207', 'P7293', 'P691', 'P227', 'P244', 'P950'],
    'journal':   ['P214', 'P1207', 'P7293', 'P227'],
    'place':     ['P1566', 'P214', 'P7293', 'P227'],
    'event':     ['P214', 'P7293', 'P227'],
}
# Sanity check: print the labels Wikidata has for these property ids.
labels = sparql('SELECT ?p ?l WHERE { VALUES ?p { %s } ?p rdfs:label ?l FILTER(lang(?l)="en") }'
                % ' '.join('wd:' + p for p in ID_PROPS))
print(labels.sort_values('p').to_string(index=False))'''


def save(name, cells):
    nb = new_notebook(cells=cells, metadata={
        'kernelspec': {'name': 'python3', 'display_name': 'Python 3'},
        'colab': {'name': name, 'provenance': []}})
    nbf.write(nb, f'{OUT}/{name}')


# ---------------------------------------------------------------- 01 baseline
save('01_baseline_ELB_Wikidata.ipynb', [
    md('# 01 · Baseline: ELB entities in Wikidata\n'
       'Day 2 of the ATRIUM TNA visit. Measures coverage (QIDs), identifier gaps, duplicates and constraint '
       'violations for ELB entities. **Run again on day 5**: every run saves a dated snapshot that notebook 04 compares.'),
    md(README),
    code(SETUP),
    code("elb = load_elb()\n"
         "print(len(elb), 'entities')\n"
         "cov = (elb.assign(linked=elb.qid != '').groupby('type')['linked']\n"
         "       .agg(total='size', linked='sum'))\n"
         "cov['coverage_%'] = (100 * cov.linked / cov.total).round(1)\n"
         "cov"),
    md('## Identifier properties'),
    code(IDS),
    md('## Fetch identifiers, redirects and P31 for every linked QID\n'
       'Batches of 200 QIDs per query. `GROUP_CONCAT` keeps multiple values (e.g. two VIAF ids) visible.'),
    code(r'''def fetch_ids(qids):
    sel = ' '.join(f'(GROUP_CONCAT(DISTINCT ?v_{p}; separator="|") AS ?{p})' for p in ID_PROPS)
    opt = ' '.join(f'OPTIONAL {{ ?item wdt:{p} ?v_{p} }}' for p in ID_PROPS)
    out = []
    for batch in chunks(qids, 200):
        q = f"""SELECT ?item ?redirect (GROUP_CONCAT(DISTINCT ?c; separator="|") AS ?P31) {sel} WHERE {{
          VALUES ?item {{ {' '.join('wd:' + x for x in batch)} }}
          OPTIONAL {{ ?item owl:sameAs ?redirect }}
          OPTIONAL {{ ?item wdt:P31 ?c }} {opt}
        }} GROUP BY ?item ?redirect"""
        out.append(sparql(q)); time.sleep(1)
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()

linked = elb[elb.qid != '']
wd = fetch_ids(linked.qid.unique())
df = linked.merge(wd, left_on='qid', right_on='item', how='left')
for p in ID_PROPS:
    if p not in df: df[p] = ''
df = df.fillna('')
print(len(df), 'rows; QIDs not found in Wikidata (deleted?):', (df.item == '').sum())'''),
    md('## Identifier gaps per type (only identifiers relevant to that type)'),
    code(r'''gaps = []
for t, props in BY_TYPE.items():
    sub = df[df.type == t]
    for p in props:
        gaps.append({'type': t, 'identifier': ID_PROPS[p], 'prop': p, 'items': len(sub),
                     'missing': int((sub[p] == '').sum()),
                     'multiple': int(sub[p].str.contains('|', regex=False).sum())})
gaps = pd.DataFrame(gaps)
gaps['missing_%'] = (100 * gaps.missing / gaps['items'].where(gaps['items'] > 0)).round(1)
gaps.pivot(index='identifier', columns='type', values='missing_%')'''),
    md('## Duplicates and broken links'),
    code(r'''dup_qid = df[df.duplicated('qid', keep=False)].sort_values('qid')            # one QID -> several ELB records
redirects = df[df.redirect != '']                                              # QID merged into another item
deleted = df[df.item == '']                                                    # QID no longer exists
v = df.drop_duplicates('qid')[['qid', 'P214']].pipe(lambda d: d.assign(P214=d.P214.str.split('|'))).explode('P214')
dup_viaf = v[(v.P214 != '') & v.duplicated('P214', keep=False)].sort_values('P214')  # one VIAF -> several QIDs
print('QIDs shared by several ELB records:', dup_qid.qid.nunique())
print('Redirected QIDs:', len(redirects), '| deleted QIDs:', len(deleted))
print('VIAF ids on several QIDs (possible Wikidata duplicates):', dup_viaf.P214.nunique())
dup_viaf.head(20)'''),
    md('## Suspicious links: ELB VIAF differs from Wikidata VIAF\n'
       'If ELB holds a VIAF for an entity and the linked Wikidata item has a *different* VIAF, the QID is probably wrong '
       '(e.g. ELB journal *Konteksty* linked to Q96721958, labelled *Konteksty Społeczne*).'),
    code(r'''if 'viaf_id' in df:
    has = (df.viaf_id != '') & (df.P214 != '')
    mism = df[has & ~df.apply(lambda r: r.viaf_id in r.P214.split('|'), axis=1)]
else:
    mism = df.iloc[0:0]
print('ELB VIAF != Wikidata VIAF:', len(mism))
mism[['elb_id', 'name', 'type', 'qid'] + [c for c in ['viaf_id'] if c in mism] + ['P214']].head(30)'''),
    md('## Constraint violations (Wikidata\'s own checker, `wbcheckconstraints`)\n'
       'Only identifier properties are checked; 50 items per call. Slow for large sets: start with a sample.'),
    code(r'''SAMPLE = None   # e.g. 500 to test; None = all

def violations(qids):
    rows = []
    for batch in chunks(qids, 50):
        res = api(action='wbcheckconstraints', id='|'.join(batch), constraintstatus='violation|warning')
        for qid, ent in res.get('wbcheckconstraints', {}).items():
            for prop, claims in ent.get('claims', {}).items():
                if prop not in ID_PROPS: continue
                for c in claims:
                    for r in c.get('mainsnak', {}).get('results', []):
                        rows.append({'qid': qid, 'prop': prop, 'identifier': ID_PROPS[prop], 'status': r.get('status'),
                                     'constraint': r.get('constraint', {}).get('typeLabel', '')})
        time.sleep(0.5)
    return pd.DataFrame(rows, columns=['qid', 'prop', 'identifier', 'status', 'constraint'])

qids = df.item[df.item != ''].unique()
viol = violations(qids[:SAMPLE] if SAMPLE else qids)
viol.groupby(['identifier', 'constraint', 'status']).size().sort_values(ascending=False).head(30)'''),
    md('## Save snapshot'),
    code(r'''stamp = time.strftime('%Y-%m-%d_%H%M')
snap = DATA / f'snapshot_{stamp}'
snap.mkdir()
df.to_csv(snap / 'entities.csv', index=False)
gaps.to_csv(snap / 'gaps.csv', index=False)
viol.to_csv(snap / 'violations.csv', index=False)
for name, t in [('viaf_mismatch', mism), ('dup_qid', dup_qid), ('dup_viaf', dup_viaf), ('redirects', redirects), ('deleted', deleted)]:
    t.to_csv(snap / f'{name}.csv', index=False)
metrics = {
    'date': stamp, 'entities': len(elb),
    'coverage_%': cov['coverage_%'].to_dict(),
    'missing_ids': int(gaps.missing.sum()), 'multiple_ids': int(gaps.multiple.sum()),
    'dup_qid': int(dup_qid.qid.nunique()), 'dup_viaf': int(dup_viaf.P214.nunique()),
    'redirects': len(redirects), 'deleted': len(deleted), 'viaf_mismatch': len(mism),
    'violations': int((viol.status == 'violation').sum()), 'warnings': int((viol.status == 'warning').sum()),
}
(snap / 'metrics.json').write_text(json.dumps(metrics, indent=2, ensure_ascii=False))
print(snap); metrics'''),
    code(r'''import matplotlib.pyplot as plt
ax = cov['coverage_%'].sort_values().plot.barh(xlim=(0, 100), title='ELB entities linked to Wikidata (%)')
ax.bar_label(ax.containers[0], fmt='%.0f%%'); plt.show()'''),
])

# ---------------------------------------------------------------- 02 matching
save('02_matching_and_enrichment.ipynb', [
    md('# 02 · Matching unlinked ELB entities and enriching identifiers\n'
       'Day 3. (a) Find Wikidata candidates for ELB entities without a QID and export them for review '
       '(here or in OpenRefine). (b) Turn reviewed matches and ELB-held identifiers into QuickStatements.\n\n'
       '**Nothing is written to Wikidata from this notebook.** It only produces QuickStatements text to check and paste.'),
    code(SETUP),
    code("elb = load_elb()\n"
         "todo = elb[elb.qid == '']\n"
         "todo.type.value_counts()"),
    md('## (a) Candidates via `wbsearchentities`\n'
       'Start with the weakest types (corporate, event, journal). Names like `Szymborska, Wisława` are flipped to '
       '`Wisława Szymborska` for persons.'),
    code(r'''TYPES = ['corporate', 'journal', 'event']   # what to match in this run
LIMIT = 300                                    # rows per run; raise when happy with the output

def query_name(row):
    n = row['name']
    if row['type'] == 'person' and ',' in n:
        last, first = [s.strip() for s in n.split(',', 1)]
        n = f'{first} {last}'
    return n

def candidates(row, k=3):
    res = api(action='wbsearchentities', search=query_name(row), language='pl', uselang='en', type='item', limit=k)
    return [{'elb_id': row['elb_id'], 'name': row['name'], 'type': row['type'], 'rank': i + 1,
             'cand_qid': c['id'], 'cand_label': c.get('label', ''), 'cand_desc': c.get('description', ''),
             'exact': c.get('label', '').casefold() == query_name(row).casefold()}
            for i, c in enumerate(res.get('search', []))]

rows = []
for _, r in todo[todo.type.isin(TYPES)].head(LIMIT).iterrows():
    rows += candidates(r); time.sleep(0.2)
cand = pd.DataFrame(rows)
print(len(cand), 'candidates for', cand.elb_id.nunique() if len(cand) else 0, 'entities')'''),
    md('Add the class (P31) of each candidate so the reviewer sees *journal* vs *publisher* vs *person* at a glance.'),
    code(r'''if len(cand):
    p31 = pd.concat([sparql(f"""SELECT ?item (GROUP_CONCAT(DISTINCT ?cl; separator="; ") AS ?classes) WHERE {{
        VALUES ?item {{ {' '.join('wd:' + q for q in b)} }}
        ?item wdt:P31 ?c . ?c rdfs:label ?cl FILTER(lang(?cl)="en") }} GROUP BY ?item""")
        for b in chunks(cand.cand_qid.unique(), 200)], ignore_index=True)
    cand = cand.merge(p31.rename(columns={'item': 'cand_qid'}), on='cand_qid', how='left').fillna('')
cand['accept'] = ''   # reviewer writes 1 next to the right candidate
out = DATA / 'candidates_for_review.csv'
cand.to_csv(out, index=False); print('Review this file (Sheets/OpenRefine), mark accept=1, save as matches_reviewed.csv:', out)
cand.head(20)'''),
    md('> **OpenRefine alternative:** load `elb_entities.csv`, *Reconcile → Wikidata (en)*, choose the type '
       '(e.g. Q5 human, Q1002697 periodical), add properties such as birth year to improve scores. '
       'Export `elb_id, qid` as `matches_reviewed.csv` with an `accept` column = 1.'),
    md('## (b) QuickStatements from reviewed matches\n'
       'Two outputs: a CSV of new ELB→QID links to load back into ELB, and QuickStatements for identifiers '
       'that ELB holds but Wikidata lacks (optional columns in the export, e.g. `nukat_id`). Each statement gets a '
       'reference to the ELB record (`S854` reference URL) when `elb_url` is present.'),
    code(r'''# Map optional ELB columns -> Wikidata property. Only columns present in the export are used.
ELB_ID_COLUMNS = {'viaf_id': 'P214', 'nkc_id': 'P691', 'isni': 'P213', 'nukat_id': 'P1207', 'bn_id': 'P7293', 'gnd_id': 'P227'}

rev_path = DATA / 'matches_reviewed.csv'
rev = pd.read_csv(rev_path, dtype=str).fillna('') if rev_path.exists() else pd.DataFrame(columns=['elb_id', 'cand_qid', 'accept'])
rev = rev[rev.accept.str.strip() == '1'].rename(columns={'cand_qid': 'qid'})[['elb_id', 'qid']]
assert not rev.elb_id.duplicated().any(), 'one ELB record accepted twice'
rev.to_csv(DATA / 'new_links_for_ELB.csv', index=False)
print(len(rev), 'new ELB->QID links (for the ELB import)')

elb2 = load_elb()
elb2.loc[elb2.elb_id.isin(rev.elb_id), 'qid'] = elb2.elb_id.map(dict(zip(rev.elb_id, rev.qid)))
linked = elb2[elb2.qid != '']
cols = {c: p for c, p in ELB_ID_COLUMNS.items() if c in linked}
print('ELB identifier columns found:', cols or 'none')'''),
    code(r'''def existing(qids, props):
    """{(qid, prop): set(values)} already in Wikidata."""
    have = {}
    for b in chunks(qids, 200):
        r = sparql(f"""SELECT ?item ?p ?v WHERE {{ VALUES ?item {{ {' '.join('wd:' + q for q in b)} }}
                      VALUES ?p {{ {' '.join('wdt:' + p for p in props)} }} ?item ?p ?v }}""")
        for _, x in r.iterrows():
            have.setdefault((x['item'], x['p'].rsplit('/', 1)[-1]), set()).add(x['v'])
    return have

def qs_lines(df, cols, have):
    lines, conflicts = [], []
    for _, r in df.iterrows():
        for col, p in cols.items():
            val = r[col].strip()
            if not val: continue
            cur = have.get((r['qid'], p), set())
            if val in cur: continue
            if cur: conflicts.append({'qid': r['qid'], 'prop': p, 'elb': val, 'wikidata': '|'.join(sorted(cur))}); continue
            ref = f'\tS854\t"{r["elb_url"]}"' if r.get('elb_url') else ''
            lines.append(f'{r["qid"]}\t{p}\t"{val}"{ref}')
    return lines, pd.DataFrame(conflicts)

if cols:
    have = existing(linked.qid.unique(), cols.values())
    lines, conflicts = qs_lines(linked, cols, have)
    (DATA / 'quickstatements.txt').write_text('\n'.join(lines))
    conflicts.to_csv(DATA / 'id_conflicts.csv', index=False)
    print(len(lines), 'statements ->', DATA / 'quickstatements.txt')
    print(len(conflicts), 'conflicts (ELB and Wikidata disagree) -> id_conflicts.csv, review by hand')
    print('\n'.join(lines[:10]))'''),
    md('**Before pasting into QuickStatements:** run a batch of ~20 first, check the edits, then the rest. '
       'Large or recurring runs → bot account with a bot flag (Ángel). VIAF/BNE/Dialnet cross-matching: '
       'Ángel\'s own scripts plug in here, writing to the same `quickstatements.txt` format.'),
])

# ---------------------------------------------------------------- 03 ELB reads Wikidata
save('03_how_ELB_reads_Wikidata.ipynb', [
    md('# 03 · How ELB reads Wikidata: edge cases\n'
       'Day 4. Finds ELB-linked items where a naive read (`wdt:` "truthy" values) and the full statements differ: '
       'several values, preferred/deprecated ranks, missing Polish labels. The result is a catalogue of real '
       'examples to walk through against the ELB import code.'),
    code(SETUP),
    code(r'''# Properties ELB displays. Edit to match the ELB import.
SHOWN = {'P569': 'date of birth', 'P570': 'date of death', 'P19': 'place of birth', 'P20': 'place of death',
         'P18': 'image', 'P625': 'coordinates', 'P571': 'inception', 'P576': 'dissolved', 'P1448': 'official name'}
elb = load_elb()
qids = elb.qid[elb.qid != ''].unique()
len(qids)'''),
    md('## All statements with rank, vs. truthy values'),
    code(r'''def statements(qids):
    out = []
    for b in chunks(qids, 100):
        q = f"""SELECT ?item ?prop ?st ?rank ?val ?truthy WHERE {{
          VALUES ?item {{ {' '.join('wd:' + x for x in b)} }}
          VALUES ?prop {{ {' '.join('wd:' + p for p in SHOWN)} }}
          ?prop wikibase:claim ?claim ; wikibase:statementProperty ?ps ; wikibase:directClaim ?wdt .
          ?item ?claim ?st . ?st ?ps ?val ; wikibase:rank ?rank .
          BIND(EXISTS {{ ?item ?wdt ?val }} AS ?truthy) }}"""
        out.append(sparql(q)); time.sleep(1)
    s = pd.concat(out, ignore_index=True)
    s['rank'] = s['rank'].str.replace('http://wikiba.se/ontology#', '').str.replace('Rank', '')
    return s

st = statements(qids)
st['label'] = st.prop.map(SHOWN)
st.groupby(['label', 'rank']).size().unstack(fill_value=0)'''),
    code(r'''g = st.groupby(['item', 'prop'])
per = g.agg(n=('val', 'size'), n_truthy=('truthy', lambda x: (x == 'true').sum()),
            ranks=('rank', lambda x: ','.join(sorted(set(x))))).reset_index()
per['label'] = per.prop.map(SHOWN)
cases = {
    'several truthy values (ELB must choose)': per[per.n_truthy > 1],
    'preferred rank hides other values':      per[per.ranks.str.contains('Preferred') & (per.n > per.n_truthy)],
    'only deprecated values (truthy is empty)': per[(per.n_truthy == 0)],
}
for name, t in cases.items():
    print(f'{name}: {len(t)}');
    print(t.groupby('label').size().sort_values(ascending=False).head(5).to_string(), '\n')'''),
    md('## Missing labels in Polish / English'),
    code(r'''lab = pd.concat([sparql(f"""SELECT ?item (BOUND(?pl) AS ?has_pl) (BOUND(?en) AS ?has_en) WHERE {{
    VALUES ?item {{ {' '.join('wd:' + x for x in b)} }}
    OPTIONAL {{ ?item rdfs:label ?pl FILTER(lang(?pl)="pl") }} OPTIONAL {{ ?item rdfs:label ?en FILTER(lang(?en)="en") }} }}""")
    for b in chunks(qids, 200)], ignore_index=True).drop_duplicates('item')
print('no Polish label:', (lab.has_pl == 'false').sum(), '| no English label:', (lab.has_en == 'false').sum())'''),
    md('## Catalogue for the walkthrough\n'
       'Up to 5 examples per case and property, with links. Open each, then check what the ELB page shows for the same record.'),
    code(r'''ex = []
for name, t in cases.items():
    for _, r in t.groupby('label').head(5).iterrows():
        vals = st[(st.item == r['item']) & (st.prop == r['prop'])]
        ex.append({'case': name, 'property': r['label'], 'qid': r['item'],
                   'values': ' | '.join(f"{v} [{k}]" for v, k in zip(vals.val, vals['rank'])),
                   'wikidata': f"https://www.wikidata.org/wiki/{r['item']}#{r['prop']}"})
ex = pd.DataFrame(ex).merge(elb[['elb_id', 'name', 'qid']], on='qid', how='left')
ex.to_csv(DATA / 'edge_cases_catalogue.csv', index=False)
ex'''),
    md('## Compare with what ELB shows (fill in with the ELB team)\n'
       'Replace the body of `elb_value` with a call to the ELB API/database. Then the table below shows, per case, '
       'whether ELB took the preferred value, the first one, or a deprecated one.'),
    code(r'''def elb_value(elb_id, prop):
    """Value ELB displays for this record and property. ELB team: connect to the ELB API/DB here."""
    return None

if elb_value('x', 'P569') is not None:
    ex['elb_shows'] = [elb_value(e, p) for e, p in zip(ex.elb_id, ex.wikidata.str.rsplit('#').str[-1])]
    ex[['case', 'property', 'qid', 'values', 'elb_shows']]'''),
    md('**Typical recommendation to check:** read `p:/ps:` with `wikibase:rank` and take *preferred*, else all *normal*, '
       'never *deprecated*; keep qualifiers (`pq:P580/P582` for start/end, `pq:P1932` "stated as") for names.'),
])

# ---------------------------------------------------------------- 04 compare
save('04_before_after.ipynb', [
    md('# 04 · Before / after\n'
       'Day 5. Re-run notebook 01 first, then compare the first and the latest snapshot.'),
    code(SETUP),
    code(r'''snaps = sorted(DATA.glob('snapshot_*'))
assert len(snaps) >= 2, 'run notebook 01 at least twice'
a, b = snaps[0], snaps[-1]          # change to pick other snapshots
ma, mb = (json.loads((s / 'metrics.json').read_text()) for s in (a, b))
print(a.name, '->', b.name)'''),
    code(r'''keys = ['viaf_mismatch', 'missing_ids', 'multiple_ids', 'dup_qid', 'dup_viaf', 'redirects', 'deleted', 'violations', 'warnings']
cmp = pd.DataFrame({'before': [ma.get(k) for k in keys], 'after': [mb.get(k) for k in keys]}, index=keys)
cmp['change'] = cmp.after - cmp.before
cov = pd.DataFrame({'before': ma['coverage_%'], 'after': mb['coverage_%']})
cov['change_pp'] = (cov.after - cov.before).round(1)
display(cmp); display(cov)'''),
    code(r'''import matplotlib.pyplot as plt
ax = cov[['before', 'after']].plot.barh(xlim=(0, 100), title='ELB entities linked to Wikidata (%)')
for c in ax.containers: ax.bar_label(c, fmt='%.0f%%')
plt.show()
ga, gb = (pd.read_csv(s / 'gaps.csv') for s in (a, b))
g = ga.merge(gb, on=['type', 'identifier'], suffixes=('_before', '_after'))
g['fixed'] = g.missing_before - g.missing_after
g[g.fixed != 0].sort_values('fixed', ascending=False)[['type', 'identifier', 'missing_before', 'missing_after', 'fixed']]'''),
    code(r'''# Short summary for the report
print(f"Between {ma['date']} and {mb['date']}:")
for t in cov.index:
    print(f"  {t}: {cov.before[t]}% -> {cov.after[t]}% linked")
print(f"  missing identifiers: {ma['missing_ids']} -> {mb['missing_ids']}")
print(f"  constraint violations: {ma['violations']} -> {mb['violations']}")'''),
])
# ---------------------------------------------------------------- 05 persons
save('05_persons_to_wikidata.ipynb', [
    md('# 05 · Persons: enrichment, Wikidata matching, item creation, write-back\n'
       'Pipeline for person entities of one dataset (ELB demo sample or a partner dataset):\n\n'
       '1. Load persons and parse life dates.\n'
       '2. Enrich from the National Library of Poland authority file (`data.bn.org.pl`): name match → BN MMS id, VIAF, gender, occupation.\n'
       '3. Enrich from VIAF clusters: identifiers of other national libraries and the Wikidata QID known to VIAF.\n'
       '4. Look up Wikidata by every identifier collected (VIAF, BN, NKC, ISNI, GND, LC, BNE).\n'
       '5. Search Wikidata by name for persons still unmatched; candidates go to manual review.\n'
       '6. Classify every person (see status table below).\n'
       '7. Output: QuickStatements for new items and for missing identifiers on existing items; '
       'a write-back table `elb_id → QID` with the ELB record ids to update.\n\n'
       'Nothing is written to Wikidata. QuickStatements output is reviewed and run by a Wikidata editor '
       '(bot account for large batches). After a batch has been run, re-running this notebook finds the new items '
       'through step 4 and moves them to the write-back table.\n\n'
       '| status | meaning | output |\n|---|---|---|\n'
       '| `linked, confirmed` | ELB QID equals the QID found by identifier | identifiers added to the item |\n'
       '| `linked, unconfirmed` | ELB QID, no identifier evidence either way | identifiers added to the item |\n'
       '| `linked, conflict` | ELB QID differs from the QID found by identifier | `link_conflicts.csv`, manual review |\n'
       '| `found by identifier` | no ELB QID, exactly one item found by identifier | write-back, identifiers added |\n'
       '| `several items by identifier` | identifiers point to more than one item (possible Wikidata duplicates) | `link_conflicts.csv` |\n'
       '| `matched by review` | accepted in `name_candidates_reviewed.csv` | write-back, identifiers added |\n'
       '| `name candidate` | Wikidata has a human with the same name and compatible dates | `name_candidates.csv`, manual review |\n'
       '| `to create` | not in Wikidata, at least one authority identifier (VIAF or BN) | `qs_create.txt` |\n'
       '| `insufficient data` | not in Wikidata, no authority identifier | none |'),
    code(SETUP),
    md('## Parameters\n'
       'Input columns: `elb_id` (unique id in the source), `name` (`Surname, Given names`). Optional: `qid`, `viaf_id`, '
       '`birth_year`, `death_year`, `best_label` (ELB format, dates are parsed from it), `record_ids` (`|`-separated), '
       '`type` (only `person` rows are used).'),
    code(r'''INPUT = CSV                     # e.g. DATA / 'partner_dataset.csv'
OUT = DATA / 'persons'
OUT.mkdir(exist_ok=True)
LIMIT = None                    # e.g. 100 for a test run
RECORD_URL = 'https://literarybibliography.eu/pl/results/biblio/record/{}'   # reference URL for ELB-derived statements
TODAY = time.strftime('%Y-%m-%d')
RETRIEVED = f'S813\t+{TODAY}T00:00:00Z/11'
DELAY = 0.5                     # seconds between requests to BN and VIAF'''),
    md('## 1. Persons'),
    code(r'''import unicodedata

def norm(s):
    """Casefold, drop diacritics and punctuation: 'Czyżewski, Krzysztof' == 'Czyzewski Krzysztof'."""
    s = ''.join(c for c in unicodedata.normalize('NFKD', s.replace('ł', 'l').replace('Ł', 'L')) if not unicodedata.combining(c))
    return re.sub(r'[\W_]+', ' ', s).strip().casefold()

def years(s):
    """'(1909-1937)', '1942-', '(1942- ).' -> ('1909', '1937'), ('1942', '')"""
    m = re.search(r'(\d{3,4})?\s*-\s*(\d{3,4})?', s or '')
    return (m.group(1) or '', m.group(2) or '') if m else ('', '')

p = pd.read_csv(INPUT, dtype=str).fillna('')
if 'type' in p:
    p = p[p.type == 'person']
for c in ['qid', 'viaf_id', 'birth_year', 'death_year', 'best_label', 'record_ids', 'records']:
    if c not in p:
        p[c] = ''
p['qid'] = p.qid.str.extract(r'(Q\d+)', expand=False).fillna('')
p['viaf_id'] = p.viaf_id.str.replace(r'\D', '', regex=True)
ys = p.best_label.str.split('|').str[1].fillna('').map(years)
p['birth_year'] = p.birth_year.where(p.birth_year != '', ys.str[0])
p['death_year'] = p.death_year.where(p.death_year != '', ys.str[1])
p = (p.head(LIMIT) if LIMIT else p).reset_index(drop=True)
print(len(p), 'persons |', (p.qid != '').sum(), 'with QID |', (p.viaf_id != '').sum(), 'with VIAF |',
      (p.birth_year != '').sum(), 'with birth year')'''),
    md('## 2. National Library of Poland (BN) authority file\n'
       'Search by name; keep only personal-name records (MARC 100 without `$t`) whose normalised name is identical. '
       'If the source has a birth year, BN records with a different birth year are dropped. '
       'A result is used only when exactly one record remains (preferring a record with the same birth year).'),
    code(r'''BN_URL = 'https://data.bn.org.pl/api/institutions/authorities.json'

def marc(a, tag):
    return [f[tag] for f in a.get('marc', {}).get('fields', []) if tag in f]

def sub(field, code):
    return [v for s in (field or {}).get('subfields', []) for k, v in s.items() if k == code]

def bn_lookup(name, birth):
    res = get_json(BN_URL, name=name, limit=50) or {}
    hits = []
    for a in res.get('authorities', []):
        h = (marc(a, '100') or [{}])[0]
        if a.get('kind') != 'person' or sub(h, 't') or norm(' '.join(sub(h, 'a'))) != norm(name):
            continue
        b, d = years(' '.join(sub(h, 'd')))
        if birth and b and b != birth:
            continue
        viaf = next((re.sub(r'\D', '', ' '.join(sub(f, 'a'))) for f in marc(a, '024') if 'viaf' in sub(f, '2')), '')
        sex = next(iter(sub((marc(a, '375') or [{}])[0], 'a')), '')
        hits.append({'bn_id': str((marc(a, '009') or [''])[0]), 'bn_viaf': viaf, 'bn_birth': b, 'bn_death': d,
                     'bn_gender': {'1': 'male', '2': 'female'}.get(sex, ''),
                     'bn_occupation': '; '.join(x for x in [a.get('occupation', ''), a.get('fieldOfActivity', '')] if x)})
    same = [x for x in hits if birth and x['bn_birth'] == birth]
    pick = same or hits
    if len(pick) == 1:
        return {**pick[0], 'bn_status': 'matched'}
    return {'bn_status': 'ambiguous' if pick else 'not found'}

bn = []
for i, r in p.iterrows():
    bn.append(bn_lookup(r['name'], r['birth_year'])); time.sleep(DELAY)
    if i % 100 == 99: print(i + 1, end=' ')
p = pd.concat([p, pd.DataFrame(bn, index=p.index)], axis=1).fillna('')
for c in ['bn_id', 'bn_viaf', 'bn_birth', 'bn_death', 'bn_gender', 'bn_occupation']:
    if c not in p: p[c] = ''
p.bn_status.value_counts()'''),
    md('## 3. VIAF clusters\n'
       'VIAF id: from the source, else from BN. Rows where source and BN give different VIAF ids are flagged '
       '(`viaf_source_vs_bn`) and use the source value.'),
    code(r'''VIAF_SRC = {'WKP': 'viaf_qid', 'PLWABN': 'plwabn', 'NKC': 'nkc', 'ISNI': 'isni', 'DNB': 'gnd', 'LC': 'lc',
            'BNE': 'bne', 'NUKAT': 'nukat'}

def listify(x):
    return x if isinstance(x, list) else [x] if x else []

def viaf_cluster(vid):
    res = get_json(f'https://viaf.org/viaf/{vid}')
    c = (res or {}).get('ns1:VIAFCluster')
    if not c:
        return {'viaf_status': 'not found' if res is None else 'redirected or abandoned'}
    out = {'viaf_status': 'ok'}
    for s in listify(c.get('ns1:sources', {}).get('ns1:source')):
        lib, _, val = str(s.get('content', '')).partition('|')
        if lib in VIAF_SRC:
            out.setdefault(VIAF_SRC[lib], val.replace(' ', ''))
    out['viaf_birth'], out['viaf_death'] = (re.match(r'-?(\d*)', str(c.get(k, ''))).group(1).lstrip('0')[:4]
                                            for k in ('ns1:birthDate', 'ns1:deathDate'))
    out['viaf_gender'] = {'a': 'female', 'b': 'male'}.get(c.get('ns1:fixed', {}).get('ns1:gender'), '')
    return out

p['viaf'] = p.viaf_id.where(p.viaf_id != '', p.bn_viaf)
p['viaf_source_vs_bn'] = (p.viaf_id != '') & (p.bn_viaf != '') & (p.viaf_id != p.bn_viaf)
vc = {}
for i, v in enumerate(p.viaf[p.viaf != ''].unique()):
    vc[v] = viaf_cluster(v); time.sleep(DELAY)
    if i % 100 == 99: print(i + 1, end=' ')
p = pd.concat([p, pd.DataFrame([vc.get(v, {}) for v in p.viaf], index=p.index)], axis=1)
for c in list(VIAF_SRC.values()) + ['viaf_status', 'viaf_birth', 'viaf_death', 'viaf_gender']:
    if c not in p: p[c] = ''
p = p.fillna('')
p['plwabn'] = p.plwabn.where(p.plwabn != '', p.bn_id)    # VIAF first, BN as fallback
print('VIAF and BN disagree:', p.viaf_source_vs_bn.sum())
p.viaf_status.value_counts()'''),
    md('## 4. Wikidata lookup by identifier\n'
       'Values are checked against the format regex of each property (P1793) before use.'),
    code(r'''WD_PROPS = {'viaf': 'P214', 'plwabn': 'P7293', 'nkc': 'P691', 'isni': 'P213', 'gnd': 'P227', 'lc': 'P244',
            'bne': 'P950', 'nukat': 'P1207'}
fmt = sparql('SELECT ?p ?fmt WHERE { VALUES ?p { %s } ?p wdt:P1793 ?fmt }' % ' '.join('wd:' + x for x in WD_PROPS.values()))
FMT = dict(zip(fmt.get('p', []), fmt.get('fmt', [])))

def valid(prop, v):
    return bool(v) and (prop not in FMT or re.fullmatch(FMT[prop], v) is not None)

pairs = sorted({(prop, r[c]) for _, r in p.iterrows() for c, prop in WD_PROPS.items() if valid(prop, r[c])})
found = {}
for b in chunks(pairs, 150):
    vals = ' '.join(f'(wdt:{prop} "{v}")' for prop, v in b)
    res = sparql(f'SELECT ?item ?p ?v WHERE {{ VALUES (?p ?v) {{ {vals} }} ?item ?p ?v }}')
    for _, x in res.iterrows():
        found.setdefault((x['p'].rsplit('/', 1)[-1], x['v']), set()).add(x['item'])
    time.sleep(1)

def by_id(r):
    q = set().union(*[found.get((prop, r[c]), set()) for c, prop in WD_PROPS.items()])
    return '|'.join(sorted(q | ({r['viaf_qid']} if r['viaf_qid'] else set())))

p['qid_by_id'] = p.apply(by_id, axis=1)
print(len(pairs), 'identifier values looked up |', (p.qid_by_id != '').sum(), 'persons with an item found by identifier')'''),
    md('## 5. Status before name search; reviewed matches'),
    code(r'''def id_status(r):
    ev = set(filter(None, r['qid_by_id'].split('|')))
    if r['qid']:
        return 'linked, unconfirmed' if not ev else 'linked, confirmed' if r['qid'] in ev else 'linked, conflict'
    return '' if not ev else 'found by identifier' if len(ev) == 1 else 'several items by identifier'

p['status'] = p.apply(id_status, axis=1)
p['qid_final'] = p.qid.where(p.qid != '', p.qid_by_id.where(p.status == 'found by identifier', ''))

rev_path = OUT / 'name_candidates_reviewed.csv'      # name_candidates.csv with accept=1 on the right row
if rev_path.exists():
    rev = pd.read_csv(rev_path, dtype=str).fillna('')
    rev = rev[rev.accept.str.strip() == '1'].drop_duplicates('elb_id').set_index('elb_id').cand_qid
    m = (p.status == '') & p.elb_id.isin(rev.index)
    p.loc[m, 'qid_final'] = p.loc[m, 'elb_id'].map(rev)
    p.loc[m, 'status'] = 'matched by review'
p.status.value_counts()'''),
    md('## 6. Wikidata name search for the remaining persons\n'
       'Query: `Given names Surname`. Candidates are kept if they are instances of human (Q5), their birth/death '
       'years do not contradict the known years (from source, BN or VIAF), and the matched label or alias is identical '
       'to the query or the years match.'),
    code(r'''def query_name(n):
    last, _, first = n.partition(',')
    return f'{first.strip()} {last.strip()}'.strip()

todo = p[p.status == '']
cand = []
for _, r in todo.iterrows():
    res = api(action='wbsearchentities', search=query_name(r['name']), language='pl', uselang='pl', type='item', limit=5)
    cand += [{'elb_id': r['elb_id'], 'name': r['name'], 'cand_qid': c['id'], 'cand_label': c.get('label', ''),
              'cand_desc': c.get('description', ''),
              'exact_label': norm(c.get('match', {}).get('text', c.get('label', ''))) == norm(query_name(r['name']))}
             for c in res.get('search', [])]
    time.sleep(0.2)
cand = pd.DataFrame(cand, columns=['elb_id', 'name', 'cand_qid', 'cand_label', 'cand_desc', 'exact_label'])

info = pd.concat([sparql(f"""SELECT ?item (SAMPLE(YEAR(?b)) AS ?cand_birth) (SAMPLE(YEAR(?d)) AS ?cand_death) WHERE {{
    VALUES ?item {{ {' '.join('wd:' + q for q in b)} }} ?item wdt:P31 wd:Q5 .
    OPTIONAL {{ ?item wdt:P569 ?b }} OPTIONAL {{ ?item wdt:P570 ?d }} }} GROUP BY ?item""")
    for b in chunks(cand.cand_qid.unique(), 200)] or [pd.DataFrame()], ignore_index=True)
info = info.rename(columns={'item': 'cand_qid'}) if len(info) else pd.DataFrame(columns=['cand_qid', 'cand_birth', 'cand_death'])
cand = cand.merge(info, on='cand_qid').fillna('')     # inner join: humans only

known = p.set_index('elb_id').apply(lambda r: (r['birth_year'] or r['bn_birth'] or r['viaf_birth'],
                                               r['death_year'] or r['bn_death'] or r['viaf_death']), axis=1)
def compatible(r):
    b, d = known[r['elb_id']]
    return not ((b and r['cand_birth'] and b != r['cand_birth']) or (d and r['cand_death'] and d != r['cand_death']))
def same_years(r):
    b, d = known[r['elb_id']]
    return bool(b) and b == r['cand_birth'] and (not d or d == r['cand_death'])

cand = cand[cand.apply(compatible, axis=1)] if len(cand) else cand
cand['years_match'] = cand.apply(same_years, axis=1) if len(cand) else []
cand = cand[cand.exact_label | cand.years_match]     # prefix hits ('Gaweł' -> 'Gawełczyk') only with matching years
cand['accept'] = ''
cand = cand.sort_values(['elb_id', 'years_match', 'exact_label'], ascending=[True, False, False])
cand.to_csv(OUT / 'name_candidates.csv', index=False)

has_authority = (p.viaf != '') | (p.plwabn != '')
p.loc[(p.status == '') & p.elb_id.isin(cand.elb_id), 'status'] = 'name candidate'
p.loc[(p.status == '') & has_authority, 'status'] = 'to create'
p.loc[p.status == '', 'status'] = 'insufficient data'
print(len(cand), 'candidates for', cand.elb_id.nunique(), 'persons ->', OUT / 'name_candidates.csv')
p.status.value_counts()'''),
    md('## 7a. QuickStatements: new items\n'
       'Statements: P31 Q5, labels (pl, en: `Given names Surname`), identifiers, P569/P570 (year precision), P21. '
       'Identifiers and gender from VIAF are referenced with `stated in` VIAF (Q54919) + VIAF id; values from BN with '
       '`stated in` National Library of Poland (Q856423) + BN id; values from the source with its record URL. '
       'No description is generated: add one per item during review, or in a second batch.'),
    code(r'''GENDER = {'male': 'Q6581097', 'female': 'Q6581072'}

def refs(r):
    rec = r['record_ids'].split('|')[0]
    return {'viaf': f'\tS248\tQ54919\tS214\t"{r["viaf"]}"\t{RETRIEVED}' if r['viaf_status'] == 'ok' else '',
            'bn': f'\tS248\tQ856423\tS7293\t"{r["bn_id"]}"\t{RETRIEVED}' if r['bn_id'] else '',
            'src': f'\tS854\t"{RECORD_URL.format(rec)}"\t{RETRIEVED}' if rec else ''}

def year(y):
    return f'+{int(y):04d}-00-00T00:00:00Z/9'

def create_block(r):
    ref = refs(r)
    any_ref = ref['src'] or ref['viaf'] or ref['bn']
    label = query_name(r['name']).replace('"', '')
    out = ['CREATE', f'LAST\tLpl\t"{label}"', f'LAST\tLen\t"{label}"', f'LAST\tP31\tQ5{any_ref}']
    for c, prop in WD_PROPS.items():
        if valid(prop, r[c]):
            out.append(f'LAST\t{prop}\t"{r[c]}"{ref["viaf"] or ref["bn"]}')
    for prop, src_col, bn_col, viaf_col in [('P569', 'birth_year', 'bn_birth', 'viaf_birth'), ('P570', 'death_year', 'bn_death', 'viaf_death')]:
        for col, rf in [(src_col, ref['src']), (bn_col, ref['bn']), (viaf_col, ref['viaf'])]:
            if r[col]:
                out.append(f'LAST\t{prop}\t{year(r[col])}{rf}'); break
    g = r['bn_gender'] or r['viaf_gender']
    if g:
        out.append(f'LAST\tP21\t{GENDER[g]}{ref["bn"] if r["bn_gender"] else ref["viaf"]}')
    return out

new = p[p.status == 'to create']
qs_create = [line for _, r in new.iterrows() for line in create_block(r)]
(OUT / 'qs_create.txt').write_text('\n'.join(qs_create), encoding='utf-8')
new[['elb_id', 'name', 'birth_year', 'death_year', 'viaf', 'plwabn', 'bn_occupation', 'record_ids']].to_csv(OUT / 'to_create.csv', index=False)
print(len(new), 'items,', len(qs_create), 'lines ->', OUT / 'qs_create.txt')
print('\n'.join(qs_create[:12]))'''),
    md('## 7b. QuickStatements: identifiers missing on existing items\n'
       'Only for persons whose QID is not in conflict. A value is added only if the item has no value for that property; '
       'a different existing value goes to `id_conflicts.csv`.'),
    code(r'''ok = p[p.status.isin(['linked, confirmed', 'linked, unconfirmed', 'found by identifier', 'matched by review'])]
have = {}
for b in chunks(ok.qid_final.unique(), 150):
    res = sparql(f"""SELECT ?item ?p ?v WHERE {{ VALUES ?item {{ {' '.join('wd:' + q for q in b)} }}
                    VALUES ?p {{ {' '.join('wdt:' + x for x in WD_PROPS.values())} }} ?item ?p ?v }}""")
    for _, x in res.iterrows():
        have.setdefault((x['item'], x['p'].rsplit('/', 1)[-1]), set()).add(x['v'])
    time.sleep(1)

qs_ids, id_conf = [], []
for _, r in ok.iterrows():
    ref = refs(r)
    for c, prop in WD_PROPS.items():
        v, cur = r[c], have.get((r['qid_final'], prop), set())
        if not valid(prop, v) or v in cur:
            continue
        if cur:
            id_conf.append({'elb_id': r['elb_id'], 'name': r['name'], 'qid': r['qid_final'], 'prop': prop, 'value': v,
                            'wikidata': '|'.join(sorted(cur))})
            continue
        qs_ids.append(f'{r["qid_final"]}\t{prop}\t"{v}"{ref["viaf"] or ref["bn"] or ref["src"]}')
(OUT / 'qs_add_ids.txt').write_text('\n'.join(qs_ids), encoding='utf-8')
id_conf = pd.DataFrame(id_conf, columns=['elb_id', 'name', 'qid', 'prop', 'value', 'wikidata'])
id_conf.to_csv(OUT / 'id_conflicts.csv', index=False)
print(len(qs_ids), 'statements ->', OUT / 'qs_add_ids.txt', '|', len(id_conf), 'identifier conflicts')
pd.Series([l.split('\t')[1] for l in qs_ids], dtype=str).value_counts()'''),
    md('## 8. Write-back to the source, conflicts, run summary\n'
       '`elb_writeback.csv`: one row per person with a new QID (not present in the source), with the record ids that '
       'contain the person. `link_conflicts.csv`: source QIDs contradicted by identifiers, and identifiers shared by '
       'several items. `history.csv` gets one row per run; the dashboard reads it.'),
    code(r'''wb = p[p.status.isin(['found by identifier', 'matched by review'])]
wb = wb.assign(method=wb.status)[['elb_id', 'name', 'qid_final', 'method', 'record_ids']].rename(columns={'qid_final': 'qid'})
wb.to_csv(OUT / 'elb_writeback.csv', index=False)
conf = p[p.status.isin(['linked, conflict', 'several items by identifier'])]
conf[['elb_id', 'name', 'status', 'qid', 'qid_by_id', 'viaf', 'plwabn', 'record_ids']].to_csv(OUT / 'link_conflicts.csv', index=False)
p.to_csv(OUT / 'persons_enriched.csv', index=False)

run = {'run': time.strftime('%Y-%m-%d %H:%M'), 'input': Path(INPUT).name, 'persons': len(p),
       **{f'status: {k}': int(v) for k, v in p.status.value_counts().items()},
       'bn matched': int((p.bn_status == 'matched').sum()), 'viaf clusters': int((p.viaf_status == 'ok').sum()),
       'viaf source vs bn': int(p.viaf_source_vs_bn.sum()), 'qs new items': len(new), 'qs id statements': len(qs_ids),
       'id conflicts': len(id_conf), 'name candidates': len(cand), 'write-back rows': len(wb),
       'with qid': int((p.qid_final != '').sum())}
hist_path = OUT / 'history.csv'
hist = pd.concat([pd.read_csv(hist_path) if hist_path.exists() else pd.DataFrame(), pd.DataFrame([run])], ignore_index=True)
hist.to_csv(hist_path, index=False)
print(len(wb), 'write-back rows |', len(conf), 'link conflicts')
print('Dashboard: python scripts/build_dashboard.py', DATA)
pd.Series(run)'''),
])

# ---------------------------------------------------------------- 06 magazines
save('06_magazines_links.ipynb', [
    md('# 06 · Magazines: link evaluation, repair candidates, missing items\n'
       'Evaluates every magazine that ELB links to Wikidata and proposes repairs:\n\n'
       '1. Read the ELB magazine list (`/en/results/magazines/{page}/0/r/100/simplelist`): QID, displayed label, record count.\n'
       '2. For each QID, read up to 5 ELB records that use it as source magazine (API facet '
       '`with_roles_wiki:"QID|sourceMagazine"`): the title as catalogued in the source bibliography.\n'
       '3. Read the linked Wikidata items: class (P31), labels and aliases, VIAF (P214), ISSN (P236), Dialnet (P1609), redirects.\n'
       '4. Verdict per magazine (table below).\n'
       '5. For every magazine that is not `ok`: search Wikidata by the catalogued title, keep periodicals only → '
       '`magazine_fix_candidates.csv` for review.\n'
       '6. Wrong-class links without any periodical candidate → QuickStatements for new periodical items (`qs_create_magazines.txt`).\n'
       '7. Reviewed fixes (`magazine_fix_candidates_reviewed.csv`, `accept=1`) → `magazine_link_fixes.csv` for ELB.\n\n'
       'Nothing is written to Wikidata or ELB.\n\n'
       '| verdict | condition |\n|---|---|\n'
       '| `ok` | item is a periodical (P31/P279* periodical, magazine, newspaper, academic or scientific journal) and a label or alias matches the catalogued title |\n'
       '| `title differs` | item is a periodical; no label or alias matches the catalogued title (e.g. *Konteksty* → *Konteksty Społeczne*) |\n'
       '| `no label` | item is a periodical without any label or alias (ELB then shows its description or its own title) |\n'
       '| `wrong class: human / place / organization / other` | item is not a periodical |\n'
       '| `no class` | item has no P31 |\n'
       '| `redirected` | QID is a redirect; ELB should store the target |\n'
       '| `deleted or empty` | QID returns no data |'),
    code(SETUP),
    code(r'''OUT = DATA / 'magazines'
OUT.mkdir(exist_ok=True)
LIMIT = None                         # e.g. 30 for a test run
EXTERNAL = DATA / 'revistas_mal_enlazadas.csv'   # manual list of wrong links (';'-separated, Spanish headers); None to skip
QID_LIST = DATA / 'instances.csv'    # all linked magazine QIDs (column 'revista' or 'qid', entity URI or QID); None to skip
READ_ELB_LIST = True                 # False: no ELB list; record counts then come only from EXTERNAL
ELB = 'https://literarybibliography.eu'
DELAY = 0.5                          # seconds between ELB requests
TODAY = time.strftime('%Y-%m-%d')
LANG = {'pl': 'pl', 'cz': 'cs', 'es': 'es', 'fi': 'fi'}     # ELB record id prefix -> language of the source bibliography
PERIODICAL = ['Q1002697', 'Q41298', 'Q11032', 'Q737498', 'Q5633421']   # periodical, magazine, newspaper, academic journal, scientific journal

import unicodedata, difflib
from collections import Counter

def norm(s):
    s = ''.join(c for c in unicodedata.normalize('NFKD', s.replace('ł', 'l').replace('Ł', 'L')) if not unicodedata.combining(c))
    return re.sub(r'[\W_]+', ' ', s).strip().casefold()

def similarity(title, labels):
    """Best ratio between the catalogued title (subtitle dropped) and any label/alias."""
    t = norm(re.split(r'\s[:;=/]\s', title)[0])
    return max([difflib.SequenceMatcher(None, t, norm(l)).ratio() for l in labels if l] or [0.0])'''),
    md('## 1. ELB magazine list'),
    code(r'''def elb_html(path):
    r = requests.get(ELB + path, headers=UA, timeout=120)
    r.raise_for_status()
    return r.text

from html import unescape

def boxes(html):
    """One dict per magazine box on a list page."""
    for box in html.split('class="result-box magazines-result')[1:]:
        q = re.search(r'id="magazines_(Q\d+)"', box)
        if not q:
            continue
        f = lambda p: ' '.join(unescape(re.sub(r'<[^>]+>', ' ', m.group(1))).split()) if (m := re.search(p, box, re.S)) else ''
        n = f(r'title="([\d.]+) as source magazine"')
        yield {'qid': q.group(1), 'elb_label': f(r'<h4>(.*?)</h4>'), 'elb_desc': f(r'box-Desc">(.*?)</div>'),
               'records': int(n.replace('.', '') or 0)}

rows, page = [], 1
while READ_ELB_LIST:
    found = list(boxes(elb_html(f'/en/results/magazines/{page}/0/r/100/simplelist')))
    if not found:
        break
    rows += found
    page += 1; time.sleep(DELAY)
mag = pd.DataFrame(rows, columns=['qid', 'elb_label', 'elb_desc', 'records']).drop_duplicates('qid')
mag = mag.head(LIMIT) if LIMIT else mag
print(len(mag), 'linked magazines from the ELB list,', mag.records.sum(), 'records')'''),
    md('### External list of wrong links\n'
       'A manually compiled list (`Q actual`, `Nombre en Wikidata`, `Es en realidad`, `Registros en ELB (aprox.)`). '
       'QIDs not in the ELB list above are added with the approximate record count. Column `external_class` keeps '
       'the manual classification (lugar = place, persona = person, grupo musical = musical group) for comparison with the verdict.'),
    code(r'''EXT_COLS = {'Q actual': 'qid', 'Nombre en Wikidata': 'elb_label', 'Es en realidad': 'external_class',
            'Registros en ELB (aprox.)': 'records'}
mag['external_class'] = ''
if EXTERNAL and Path(EXTERNAL).exists():
    ext = pd.read_csv(EXTERNAL, sep=None, engine='python', encoding='utf-8-sig', dtype=str).fillna('').rename(columns=EXT_COLS)
    ext['records'] = pd.to_numeric(ext.records, errors='coerce').fillna(0).astype(int)
    mag['external_class'] = mag.qid.map(dict(zip(ext.qid, ext.external_class))).fillna('')
    mag = pd.concat([mag, ext[~ext.qid.isin(mag.qid)][['qid', 'elb_label', 'records', 'external_class']]], ignore_index=True).fillna('')
    print(len(ext), 'QIDs in the external list,', (mag.external_class != '').sum(), 'now in the table')
mag['in_external_list'] = mag.external_class != ''
mag['records_known'] = True
if QID_LIST and Path(QID_LIST).exists():
    ql = pd.read_csv(QID_LIST, dtype=str).fillna('')
    ql = ql[[c for c in ['revista', 'qid'] if c in ql][0]].str.extract(r'(Q\d+)$', expand=False).dropna()
    extra = pd.DataFrame({'qid': ql[~ql.isin(mag.qid)].unique()})
    mag = pd.concat([mag, extra.assign(elb_label='', records=0, external_class='', in_external_list=False, records_known=False)],
                    ignore_index=True).fillna('')
    print(len(ql), 'QIDs in', Path(QID_LIST).name, '|', len(extra), 'added (record count unknown)')
mag = mag.reset_index(drop=True)
print(len(mag), 'magazines,', mag.records.sum(), 'records')'''),
    md('## 2. Catalogued titles from ELB records'),
    code(r'''def catalogued(qid):
    res = get_json(ELB + '/pl/api/biblio', lookfor='', limit=5, resultSize='extended', withFacets='with_roles_wiki',
                   useFacet=f'with_roles_wiki:"{qid}|sourceMagazine"') or {}
    titles, recs = Counter(), []
    for d in res.get('docs', []):
        m = d.get('relations', {}).get('magazines', {}).get('all', {}).get(qid) or {}
        if m.get('title'):
            titles[m['title']] += 1
        recs.append(d.get('id', ''))
    return {'elb_title': titles.most_common(1)[0][0] if titles else '', 'elb_titles': ' | '.join(titles),
            'record_ids': '|'.join(recs), 'lang': LANG.get(recs[0].split('.')[0], 'mul') if recs else 'mul'}

cat = []
for i, q in enumerate(mag.qid):
    cat.append(catalogued(q)); time.sleep(DELAY)
    if i % 100 == 99: print(i + 1, end=' ')
mag = pd.concat([mag, pd.DataFrame(cat, index=mag.index)], axis=1)
mag['elb_title'] = mag.elb_title.where(mag.elb_title != '', mag.elb_label)
mag.lang.value_counts()'''),
    md('## 3. Wikidata: class, identifiers, labels'),
    code(r'''def wd_info(qids):
    out = []
    for b in chunks(qids, 25):
        vals = ' '.join('wd:' + q for q in b)
        a = sparql(f"""SELECT ?item ?redirect
          (GROUP_CONCAT(DISTINCT ?cl; separator="; ") AS ?classes) (COUNT(DISTINCT ?c) AS ?n_p31)
          (SAMPLE(?per) AS ?periodical) (SAMPLE(?hum) AS ?human) (SAMPLE(?pla) AS ?place) (SAMPLE(?org) AS ?organization)
          WHERE {{ VALUES ?item {{ {vals} }}
            OPTIONAL {{ ?item owl:sameAs ?redirect }}
            OPTIONAL {{ ?item wdt:P31 ?c . OPTIONAL {{ ?c rdfs:label ?cl FILTER(lang(?cl) = "en") }} }}
            BIND(EXISTS {{ VALUES ?k {{ {' '.join('wd:' + k for k in PERIODICAL)} }} ?item wdt:P31/wdt:P279* ?k }} AS ?per)
            BIND(EXISTS {{ ?item wdt:P31 wd:Q5 }} AS ?hum)
            BIND(EXISTS {{ ?item wdt:P625 ?coord }} AS ?pla)
            BIND(EXISTS {{ ?item wdt:P31/wdt:P279* wd:Q43229 }} AS ?org)
          }} GROUP BY ?item ?redirect""")
        ids = sparql(f"""SELECT ?item (GROUP_CONCAT(DISTINCT ?v; separator="|") AS ?VIAF)
          (GROUP_CONCAT(DISTINCT ?i; separator="|") AS ?ISSN) (GROUP_CONCAT(DISTINCT ?d; separator="|") AS ?Dialnet)
          WHERE {{ VALUES ?item {{ {vals} }} OPTIONAL {{ ?item wdt:P214 ?v }} OPTIONAL {{ ?item wdt:P236 ?i }}
                   OPTIONAL {{ ?item wdt:P1609 ?d }} }} GROUP BY ?item""")
        lab = sparql(f"""SELECT ?item (GROUP_CONCAT(DISTINCT ?l; separator="|") AS ?wd_labels) (SAMPLE(?en) AS ?wd_label)
          WHERE {{ VALUES ?item {{ {vals} }} ?item rdfs:label|skos:altLabel ?l .
                   OPTIONAL {{ ?item rdfs:label ?en FILTER(lang(?en) IN ("en", "mul")) }} }} GROUP BY ?item""")
        for t in (ids, lab):
            a = a.merge(t, on='item', how='left') if len(t) else a
        out.append(a); time.sleep(1)
    w = pd.concat(out, ignore_index=True).fillna('')
    for c in ['redirect', 'classes', 'wd_labels', 'wd_label', 'VIAF', 'ISSN', 'Dialnet']:
        if c not in w: w[c] = ''
    return w.rename(columns={'item': 'qid'}).drop_duplicates('qid')

mag = mag.merge(wd_info(mag.qid.unique()), on='qid', how='left').fillna('')
mag['title_checked'] = mag.elb_title != ''          # no title from ELB: only the class is checked
mag['elb_title'] = mag.elb_title.where(mag.title_checked, mag.wd_label)
mag['title_similarity'] = [round(similarity(t, l.split('|')), 2) if c else 1.0
                           for t, l, c in zip(mag.elb_title, mag.wd_labels, mag.title_checked)]'''),
    md('## 4. Verdict'),
    code(r'''MATCH = 0.85    # title similarity threshold

def verdict(r):
    if r['redirect']:
        return 'redirected'
    if not r['wd_labels'] and str(r['n_p31']) in ('', '0'):
        return 'deleted or empty'
    if r['periodical'] == 'true' and not r['wd_labels']:
        return 'no label'
    if r['periodical'] != 'true':
        if str(r['n_p31']) in ('', '0'):
            return 'no class'
        kind = 'human' if r['human'] == 'true' else 'place' if r['place'] == 'true' else \
               'organization' if r['organization'] == 'true' else 'other'
        return f'wrong class: {kind}'
    return 'ok' if r['title_similarity'] >= MATCH else 'title differs'

mag['verdict'] = mag.apply(verdict, axis=1)
mag['n_viaf'] = mag.VIAF.map(lambda v: len(v.split('|')) if v else 0)
mag['n_issn'] = mag.ISSN.map(lambda v: len(v.split('|')) if v else 0)
summary = mag.groupby('verdict').agg(magazines=('qid', 'size'), records=('records', 'sum')).sort_values('records', ascending=False)
summary['records_%'] = (100 * summary.records / mag.records.sum()).round(1)
summary'''),
    code(r'''cols = ['qid', 'elb_title', 'wd_label', 'classes', 'title_similarity', 'records']
mag[mag.verdict != 'ok'].sort_values('records', ascending=False)[['verdict'] + cols].head(30)'''),
    md('## 5. Repair candidates\n'
       'For every magazine with verdict `title differs`, `wrong class`, `no class` or `deleted or empty`: `wbsearchentities` with the catalogued title in the language of the source '
       'bibliography, then only periodicals other than the current QID are kept. `lang_match`: candidate language (P407) or '
       'country (P495) matches the source bibliography. `accept`: reviewer writes 1.'),
    code(r'''todo = mag[~mag.verdict.isin(['ok', 'no label', 'redirected'])]   # no label: item is a periodical; redirected: target known
cand = []
for _, r in todo.iterrows():
    t = re.split(r'\s[:;=/]\s', r['elb_title'])[0]
    res = api(action='wbsearchentities', search=t, language=r['lang'] if r['lang'] != 'mul' else 'en', uselang='en', type='item', limit=7)
    cand += [{'qid': r['qid'], 'elb_title': r['elb_title'], 'verdict': r['verdict'], 'records': r['records'],
              'cand_qid': c['id'], 'cand_label': c.get('label', ''), 'cand_desc': c.get('description', '')}
             for c in res.get('search', []) if c['id'] != r['qid']]
    time.sleep(0.2)
cand = pd.DataFrame(cand, columns=['qid', 'elb_title', 'verdict', 'records', 'cand_qid', 'cand_label', 'cand_desc'])
COUNTRY = {'pl': 'PL', 'cs': 'CZ', 'es': 'ES', 'fi': 'FI'}
per = pd.concat([sparql(f"""SELECT ?item (GROUP_CONCAT(DISTINCT ?i; separator="|") AS ?cand_issn)
    (GROUP_CONCAT(DISTINCT ?lc; separator="|") AS ?cand_lang) (GROUP_CONCAT(DISTINCT ?cc; separator="|") AS ?cand_country) WHERE {{
    VALUES ?item {{ {' '.join('wd:' + q for q in b)} }}
    FILTER EXISTS {{ VALUES ?k {{ {' '.join('wd:' + k for k in PERIODICAL)} }} ?item wdt:P31/wdt:P279* ?k }}
    OPTIONAL {{ ?item wdt:P236 ?i }} OPTIONAL {{ ?item wdt:P407/wdt:P218 ?lc }} OPTIONAL {{ ?item wdt:P495/wdt:P297 ?cc }}
    }} GROUP BY ?item""") for b in chunks(cand.cand_qid.unique(), 50)] or [pd.DataFrame()],
    ignore_index=True)
per = per.rename(columns={'item': 'cand_qid'}) if len(per) else pd.DataFrame(columns=['cand_qid', 'cand_issn', 'cand_lang', 'cand_country'])
for c in ['cand_issn', 'cand_lang', 'cand_country']:
    if c not in per: per[c] = ''
cand = cand.merge(per, on='cand_qid').fillna('')          # periodicals only
cand['title_similarity'] = [round(similarity(t, [l]), 2) for t, l in zip(cand.elb_title, cand.cand_label)]
lang = dict(zip(mag.qid, mag.lang))
cand['lang_match'] = [lang[q] in l.split('|') or COUNTRY.get(lang[q], '-') in c.split('|')
                      for q, l, c in zip(cand.qid, cand.cand_lang, cand.cand_country)]
cand = cand.sort_values(['records', 'qid', 'lang_match', 'title_similarity'], ascending=[False, True, False, False])
cand['accept'] = ''
cand.to_csv(OUT / 'magazine_fix_candidates.csv', index=False)
mag['has_candidate'] = mag.qid.isin(cand.qid)
print(len(cand), 'candidates for', cand.qid.nunique(), 'of', len(todo), 'magazines ->', OUT / 'magazine_fix_candidates.csv')
cand.head(20)'''),
    md('## 6. New periodical items\n'
       'Magazines with a wrong-class link, no class, or a deleted QID, and no periodical candidate. Statements: label and '
       'P1476 title in the language of the source bibliography, P31 periodical (Q1002697), reference to an ELB record. '
       'Review before running: the catalogued title may be abbreviated, and a better class (literary magazine, newspaper) '
       'may apply.'),
    code(r'''new = mag[mag.verdict.str.startswith('wrong class') | mag.verdict.isin(['no class', 'deleted or empty'])]
new = new[~new.has_candidate]
def create_block(r):
    t = re.split(r'\s[:;=/]\s', r['elb_title'])[0].replace('"', '')
    rec = r['record_ids'].split('|')[0]
    ref = f'\tS854\t"{ELB}/pl/results/biblio/record/{rec}"\tS813\t+{TODAY}T00:00:00Z/11' if rec else ''
    return ['CREATE', f'LAST\tL{r["lang"]}\t"{t}"', f'LAST\tP31\tQ1002697{ref}', f'LAST\tP1476\t{r["lang"]}:"{t}"{ref}']
qs = [l for _, r in new.iterrows() for l in create_block(r)]
(OUT / 'qs_create_magazines.txt').write_text('\n'.join(qs), encoding='utf-8')
new[['qid', 'elb_title', 'elb_titles', 'verdict', 'classes', 'records', 'record_ids']].to_csv(OUT / 'magazines_to_create.csv', index=False)
print(len(new), 'new items ->', OUT / 'qs_create_magazines.txt')'''),
    md('## 7. Reviewed fixes → ELB, history'),
    code(r'''rev_path = OUT / 'magazine_fix_candidates_reviewed.csv'
fixes = pd.DataFrame(columns=['qid', 'new_qid', 'elb_title', 'records'])
if rev_path.exists():
    rev = pd.read_csv(rev_path, dtype=str).fillna('')
    rev = rev[rev.accept.str.strip() == '1']
    assert not rev.qid.duplicated().any(), 'one magazine accepted twice'
    fixes = rev.rename(columns={'cand_qid': 'new_qid'})[['qid', 'new_qid', 'elb_title', 'records']]
red = mag[mag.verdict == 'redirected']
fixes = pd.concat([fixes, pd.DataFrame({'qid': red.qid, 'new_qid': red.redirect, 'elb_title': red.elb_title, 'records': red.records})])
fixes.to_csv(OUT / 'magazine_link_fixes.csv', index=False)
mag.to_csv(OUT / 'magazines_evaluated.csv', index=False)

run = {'run': time.strftime('%Y-%m-%d %H:%M'), 'magazines': len(mag), 'records': int(mag.records.sum()),
       **{f'verdict: {k}': int(v) for k, v in mag.verdict.value_counts().items()},
       'records with wrong link': int(mag.records[mag.verdict != 'ok'].sum()),
       'fix candidates': int(cand.qid.nunique()), 'qs new items': len(new), 'link fixes': len(fixes),
       'external list': int(mag.in_external_list.sum()),
       'external list not ok': int((mag.in_external_list & (mag.verdict != 'ok')).sum())}
hist_path = OUT / 'history.csv'
pd.concat([pd.read_csv(hist_path) if hist_path.exists() else pd.DataFrame(), pd.DataFrame([run])], ignore_index=True).to_csv(hist_path, index=False)
print('Dashboard: python scripts/build_dashboard.py', DATA)
pd.Series(run)'''),
])

print('built')
