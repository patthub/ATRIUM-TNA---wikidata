"""Builds a self-contained HTML dashboard from the output of notebooks 05 (persons) and 06 (magazines).

Usage: python scripts/build_dashboard.py [data]  ->  data/dashboard.html
Reads data/persons/ and data/magazines/; a part without data is left out.
data/magazines/meta.json (optional): {"note": text shown above the magazine tiles, "elb_total": number of linked magazines in ELB}.
"""
import json, sys
from pathlib import Path
import pandas as pd

PERSON_COLS = ['elb_id', 'name', 'birth_year', 'death_year', 'status', 'qid', 'qid_by_id', 'qid_final', 'viaf_id', 'nkc_id',
               'viaf', 'plwabn', 'nkc', 'isni', 'gnd', 'lc', 'bne', 'nukat', 'bn_status', 'bn_birth', 'bn_death',
               'bn_occupation', 'viaf_status', 'viaf_birth', 'viaf_death', 'record_ids']
MAG_COLS = ['qid', 'elb_title', 'wd_label', 'classes', 'title_similarity', 'records', 'lang', 'verdict', 'VIAF', 'ISSN',
            'Dialnet', 'n_viaf', 'n_issn', 'record_ids', 'records_known', 'title_checked']
CAND_COLS = ['qid', 'cand_qid', 'cand_label', 'cand_desc', 'lang_match', 'title_similarity']


def table(path, cols):
    df = pd.read_csv(path, dtype=str).fillna('')
    return df.reindex(columns=cols, fill_value='')


def records(df):
    return json.loads(df.to_json(orient='records'))


def build(root):
    root = Path(root)
    data = {'persons': None, 'magazines': None}
    p = root / 'persons'
    if (p / 'persons_enriched.csv').exists():
        data['persons'] = {'persons': records(table(p / 'persons_enriched.csv', PERSON_COLS)),
                           'history': records(pd.read_csv(p / 'history.csv'))}
    m = root / 'magazines'
    if (m / 'magazines_evaluated.csv').exists():
        mag = table(m / 'magazines_evaluated.csv', MAG_COLS)
        for c in ['records', 'n_viaf', 'n_issn']:
            mag[c] = pd.to_numeric(mag[c], errors='coerce').fillna(0).astype(int)
        mag['record_id'] = mag.pop('record_ids').str.split('|').str[0]
        for c in ['records_known', 'title_checked']:
            mag[c] = mag[c] != 'False'   # absent column (older runs): True
        cand = table(m / 'magazine_fix_candidates.csv', CAND_COLS)
        cand['lang_match'] = cand.lang_match == 'True'
        src = m / 'elb_source.csv'
        data['magazines'] = {'magazines': records(mag), 'candidates': records(cand),
                             'elb_source': records(table(src, ['qid', 'elb_titles', 'records', 'record_ids', 'source'])) if src.exists() else [],
                             'history': records(pd.read_csv(m / 'history.csv')),
                             **(json.loads((m / 'meta.json').read_text(encoding='utf-8')) if (m / 'meta.json').exists() else {})}
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
    import app   # QuickStatements constants, shared with the review form
    data['qs'] = {'lang_qid': app.LANG_QID, 'desc': app.DESC, 'country': app.COUNTRY}
    assert data['persons'] or data['magazines'], f'no notebook output in {root}/persons or {root}/magazines'
    js = json.dumps(data, ensure_ascii=False).replace('</', '<\\/')
    tpl = (Path(__file__).resolve().parents[1] / 'dashboard' / 'template.html').read_text(encoding='utf-8')
    (root / 'dashboard.html').write_text(tpl.replace('/*__DATA__*/null', js), encoding='utf-8')
    return root / 'dashboard.html'


if __name__ == '__main__':
    print(build(sys.argv[1] if len(sys.argv) > 1 else 'data'))
