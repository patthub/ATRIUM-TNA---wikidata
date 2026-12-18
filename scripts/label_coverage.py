"""Labels and descriptions of all Wikidata items linked in ELB -> aggregates for the dashboard.

Input:  elb_todas_secciones.csv (';', one row per QID: section(s), labels pl/en/cs/fi/es/mul, descriptions pl/en/cs/fi/es,
        missing labels, missing descriptions, redirect target)
        elb_todas_secciones_totales*.csv (optional: per section and language, with the number of deleted items)
Output: data/labels/coverage.json   aggregates and short lists embedded in the dashboard
        data/labels/mul_candidates.csv  items without a mul label whose labels are the same in every language present
No requests; nothing is written to Wikidata or ELB.

    python scripts/label_coverage.py [elb_todas_secciones.csv] [totals.csv]
"""
import glob, json, sys
from pathlib import Path
import pandas as pd

OUT = Path('data') / 'labels'
LANGS = ['pl', 'en', 'cs', 'fi', 'es']
SECTIONS = ['persons', 'corporates', 'places', 'magazines', 'events']


def deleted_counts(path):
    """Deleted items per section from the totals file (column 'Borrados'); {} without the file."""
    if not path:
        return {}
    t = pd.read_csv(path, dtype=str)
    t = t[t['Idioma'] == 'pl']
    return {r['Sección'].split(' ')[0].lower() if r['Sección'].startswith('TOTAL') else r['Sección']: int(r['Borrados']) for _, r in t.iterrows()}


def main(path='elb_todas_secciones.csv', totals=None):
    totals = totals or next(iter(glob.glob('elb_todas_secciones_totales*.csv')), None)
    d = pd.read_csv(path, sep=';', dtype=str, encoding='utf-8-sig').fillna('')
    d['sections'] = d['Sección'].str.split(' + ', regex=False)
    lab = {l: d[f'Etiqueta {l}'] != '' for l in LANGS + ['mul']}
    desc = {l: d[f'Descripción {l}'] != '' for l in LANGS}
    redirect = d['Redirige a'] != ''
    none = ~pd.concat(lab.values(), axis=1).any(axis=1) & ~redirect

    # section x language, an item linked in several sections counts in each
    cells = []
    for s in SECTIONS + ['all']:
        m = d.sections.apply(lambda x: s in x) if s != 'all' else pd.Series(True, index=d.index)
        n = int(m.sum())
        for l in LANGS:
            cells.append({'section': s, 'lang': l, 'items': n,
                          'no_label': int((m & ~lab[l]).sum()),
                          'no_label_no_mul': int((m & ~lab[l] & ~lab['mul']).sum()),
                          'no_description': int((m & ~desc[l]).sum()),
                          'neither': int((m & ~lab[l] & ~desc[l]).sum())})

    combos = d.loc[d.sections.str.len() > 1, 'Sección'].value_counts()
    label_of = lambda r: r['Etiqueta en'] or r['Etiqueta mul'] or r['Etiqueta pl'] or next((r[f'Etiqueta {l}'] for l in LANGS if r[f'Etiqueta {l}']), '')
    examples = {c: [f'{label_of(r)} ({r.Q})' for _, r in d[d['Sección'] == c].head(4).iterrows()] for c in combos.index}
    missing = d.loc[~redirect, 'Faltan etiquetas'].replace('', '(none)').value_counts()

    # same label in every language that has one, no mul: one mul label would cover all languages (names of persons, places)
    present = pd.DataFrame({l: d[f'Etiqueta {l}'] for l in LANGS})
    same = present.apply(lambda r: len({v for v in r if v}) == 1, axis=1)
    cand = d[same & ~lab['mul'] & ~redirect & present.eq('').any(axis=1)]
    OUT.mkdir(parents=True, exist_ok=True)
    cand.assign(label=cand.apply(label_of, axis=1))[['Q', 'Sección', 'label', 'Faltan etiquetas']].to_csv(OUT / 'mul_candidates.csv', index=False)

    row = lambda r: {'qid': r.Q, 'sections': r['Sección'], 'label': label_of(r)}
    out = {'items': len(d), 'deleted': deleted_counts(totals), 'cells': cells,
           'labels_present': {l: int(v.sum()) for l, v in lab.items()},
           'combos': [{'sections': c, 'items': int(n), 'examples': examples[c]} for c, n in combos.items()],
           'missing_patterns': [{'missing': k, 'items': int(v)} for k, v in missing.head(15).items()],
           'mul_candidates': {s: int(cand.Sección.str.contains(s).sum()) for s in SECTIONS} | {'all': len(cand)},
           'redirects': [{**row(r), 'target': r['Redirige a']} for _, r in d[redirect].iterrows()],
           'no_label': [row(r) for _, r in d[none].iterrows()]}
    (OUT / 'coverage.json').write_text(json.dumps(out, ensure_ascii=False), encoding='utf-8')
    print(f'{len(d)} items, {int(redirect.sum())} redirects, {int(none.sum())} without any label, '
          f'{len(cand)} mul candidates -> {OUT}')


if __name__ == '__main__':
    main(*sys.argv[1:])
