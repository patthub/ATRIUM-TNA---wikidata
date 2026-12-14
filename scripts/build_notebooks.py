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
        r.raise_for_status()
        rows = r.json()['results']['bindings']
        return pd.DataFrame([{k: v['value'].rsplit('/', 1)[-1] if v['type'] == 'uri' and 'wikidata.org/entity/' in v['value'] else v['value']
                              for k, v in row.items()} for row in rows])
    raise RuntimeError('SPARQL: too many 429 responses')

def api(**params):
    r = requests.get(API_URL, params={'format': 'json', **params}, headers=UA, timeout=60)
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
print('built')
