"""Builds a self-contained HTML dashboard from the output of notebooks 05 (persons) and 06 (magazines).

Usage: python scripts/build_dashboard.py [data]  ->  data/dashboard.html
Reads data/persons/ and data/magazines/; a part without data is left out.
data/magazines/wikidata_done*.csv (optional, scripts/wikidata_done.py): corrections already made in Wikidata;
wikidata_done_notes.csv (optional): qid, notes_en, notes_pl, translations of the notes.
data/places/places.json (optional, scripts/places_classified.py): classified places.
data/classified/{corporates,events}.json (optional, scripts/classified.py): classified corporate bodies and events.
data/labels/coverage.json (optional, scripts/label_coverage.py): labels and descriptions of all linked items.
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
CAND_COLS = ['qid', 'cand_qid', 'cand_label', 'cand_desc', 'lang_match', 'title_similarity', 'by_issn']
SRC_COLS = ['qid', 'elb_titles', 'records', 'record_ids', 'source', 'bibliographies', 'elb_issn', 'years']
SAMPLE_COLS = ['qid', 'record_id', 'bibliography', 'title', 'author', 'year', 'part', 'url']
DONE_COLS = ['qid', 'wd_label', 'elb_title', 'elb_issn', 'elb_years', 'records', 'action', 'new_qids', 'new_qids_text',
             'confidence', 'qs_file', 'notes']
DONE_ITEM_COLS = ['qid', 'label', 'description', 'classes', 'issn', 'inception', 'exists']


def table(path, cols):
    df = pd.read_csv(path, dtype=str).fillna('')
    return df.reindex(columns=cols, fill_value='')


def records(df):
    return json.loads(df.to_json(orient='records'))


def done(m):
    """Corrections made in Wikidata; notes_en / notes_pl from wikidata_done_notes.csv (translations of the Spanish notes)."""
    d = table(m / 'wikidata_done.csv', DONE_COLS)
    n = m / 'wikidata_done_notes.csv'
    if n.exists():
        d = d.merge(table(n, ['qid', 'notes_en', 'notes_pl']), on='qid', how='left').fillna('')
    return d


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
        if (m / 'issn_candidates.csv').exists():   # items with the ISSN that ELB's own records give (scripts/match_issn.py)
            issn = pd.read_csv(m / 'issn_candidates.csv', dtype=str).fillna('')
            issn = issn[(issn.candidate != '') & (issn.is_current != 'yes')]
            key = cand.qid + ' ' + cand.cand_qid
            for r in issn.itertuples():
                hit = key == r.qid + ' ' + r.candidate
                if hit.any():
                    cand.loc[hit, 'by_issn'] = r.elb_issn
                else:
                    cand.loc[len(cand)] = {'qid': r.qid, 'cand_qid': r.candidate, 'cand_label': r.candidate_label,
                                           'cand_desc': r.candidate_classes, 'lang_match': False, 'title_similarity': '', 'by_issn': r.elb_issn}
                    key = cand.qid + ' ' + cand.cand_qid
            cand = cand.sort_values('by_issn', ascending=False, kind='stable')   # ISSN match first: prefilled in the form
        src, smp = m / 'elb_source.csv', m / 'elb_records.csv'
        samples = table(smp, SAMPLE_COLS).groupby(['qid', 'bibliography']).head(3) if smp.exists() else None
        data['magazines'] = {'magazines': records(mag), 'candidates': records(cand),
                             'elb_source': records(table(src, SRC_COLS)) if src.exists() else [],
                             'samples': records(samples) if samples is not None else [],
                             'history': records(pd.read_csv(m / 'history.csv')),
                             # corrections made in Wikidata outside the app (scripts/wikidata_done.py)
                             'done': records(done(m)) if (m / 'wikidata_done.csv').exists() else [],
                             'done_items': records(table(m / 'wikidata_done_items.csv', DONE_ITEM_COLS)) if (m / 'wikidata_done_items.csv').exists() else [],
                             **(json.loads((m / 'meta.json').read_text(encoding='utf-8')) if (m / 'meta.json').exists() else {})}
    lab = root / 'labels' / 'coverage.json'   # scripts/label_coverage.py
    data['labels'] = json.loads(lab.read_text(encoding='utf-8')) if lab.exists() else None
    pl = root / 'places' / 'places.json'   # scripts/places_classified.py
    data['places'] = json.loads(pl.read_text(encoding='utf-8')) if pl.exists() else None
    # country borders for the places map: Natural Earth 1:110m (public domain), flat [lon, lat, lon, lat, ...] rings
    data['borders'] = json.loads((Path(__file__).resolve().parents[1] / 'dashboard' / 'borders_ne110m.json').read_text())['rings'] if data['places'] else None
    cl = root / 'classified'   # scripts/classified.py
    data['classified'] = {k: json.loads((cl / f'{k}.json').read_text(encoding='utf-8')) for k in ('corporates', 'events') if (cl / f'{k}.json').exists()}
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
