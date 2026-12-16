"""Interim magazine check from Wikidata Query Service exports, without the full notebook 06 run.

Inputs (data/): instances.csv (revista, revistaLabel, instancias), viaf-issn.csv (revista, revistaLabel, VIAF, ISSN),
revistas_mal_enlazadas.csv (manual list of wrong links), elb_magazines_page1_2026-12-16.html (ELB list page 1, record counts).
Output: data/magazines/ in the format scripts/build_dashboard.py reads.

ponytail: classification by class *label* keywords only; notebook 06 checks the P279* hierarchy, labels and redirects.
Usage: python scripts/classify_magazines_from_exports.py
"""
import json, re, time
from pathlib import Path
import pandas as pd

D = Path('data')
OUT = D / 'magazines'
PER = r'magazine|periodical|journal|newspaper|serial|gazette|review|bulletin|yearbook|annual|house publication|law report|newsletter'
ORG = (r'organi[sz]ation|business|enterprise|company|publish|broadcast|television|radio|university|school|society|association|'
       r'institut|corporation|website|web portal|news media|record label|party|band|musical group|ensemble|art group|denomination|'
       r'library|foundation')
PLACE = (r'municipalit|city|town|village|country|sovereign state|island|castle|settlement|voivodeship|district|province|capital|'
         r'hamlet|church|monastery|building|river|mountain|lake|street|square|cemetery|museum|community|valley|\bsea\b|mine\b|tomb')
REDIRECTS = {'Q96333704': 'Q13539124'}   # checked 2026-12-16


def verdict(qid, classes):
    if qid in REDIRECTS: return 'redirected'
    if not classes: return 'no class'
    if re.search(PER, classes, re.I): return 'ok'
    if re.search(r'\bhuman\b', classes): return 'wrong class: human'
    if re.search(ORG, classes, re.I): return 'wrong class: organization'
    if re.search(PLACE, classes, re.I): return 'wrong class: place'
    return 'wrong class: other'


def main():
    i = pd.read_csv(D / 'instances.csv', dtype=str).fillna('')
    v = pd.read_csv(D / 'viaf-issn.csv', dtype=str).fillna('')
    for d in (i, v): d['qid'] = d.revista.str.rsplit('/', n=1).str[-1]
    m = i.merge(v[['qid', 'VIAF', 'ISSN']], on='qid').rename(columns={'instancias': 'classes', 'revistaLabel': 'wd_label'})
    m['wd_label'] = m.wd_label.where(m.wd_label != m.qid, '')
    for c in ['VIAF', 'ISSN']:
        m[c] = m[c].str.replace(', ', '|')
        m['n_' + c.lower()] = m[c].map(lambda x: len(x.split('|')) if x else 0)
    m['verdict'] = [verdict(q, c) for q, c in zip(m.qid, m.classes)]

    html = (D / 'elb_magazines_page1_2026-12-16.html').read_text(encoding='utf-8')
    rec = {q: int(n.replace('.', '')) for q, n in re.findall(r'id="magazines_(Q\d+)".*?title="([\d.]+) as source magazine"', html, re.S)}
    ext = pd.read_csv(D / 'revistas_mal_enlazadas.csv', sep=';', encoding='utf-8-sig', dtype=str).fillna('')
    ext_rec = dict(zip(ext['Q actual'], pd.to_numeric(ext['Registros en ELB (aprox.)'], errors='coerce').fillna(0).astype(int)))
    m['records'] = [rec.get(q, ext_rec.get(q, 0)) for q in m.qid]
    m['records_known'] = m.qid.isin(rec) | m.qid.isin(ext_rec)
    m['external_class'] = m.qid.map(dict(zip(ext['Q actual'], ext['Es en realidad']))).fillna('')
    m = m.assign(elb_title=m.wd_label, title_checked=False, title_similarity='', lang='mul', record_ids='', Dialnet='')

    OUT.mkdir(exist_ok=True)
    m.to_csv(OUT / 'magazines_evaluated.csv', index=False)
    pd.DataFrame(columns=['qid', 'cand_qid', 'cand_label', 'cand_desc', 'lang_match', 'title_similarity']).to_csv(
        OUT / 'magazine_fix_candidates.csv', index=False)
    bad = m[m.verdict != 'ok']
    pd.DataFrame([{'run': time.strftime('%Y-%m-%d %H:%M'), 'magazines': len(m), 'records': int(m.records.sum()),
                   'records with wrong link': int(bad.records.sum()), 'fix candidates': 0,
                   'external list': int((m.external_class != '').sum()),
                   'external list not ok': int(((m.external_class != '') & (m.verdict != 'ok')).sum())}]).to_csv(OUT / 'history.csv', index=False)
    (OUT / 'meta.json').write_text(json.dumps({'elb_total': len(m), 'note': (
        f'Interim state ({time.strftime("%Y-%m-%d")}): all {len(m)} linked magazines, classified by the class (P31) labels of the '
        'linked Wikidata items (instances.csv, viaf-issn.csv: Wikidata Query Service exports). The full check of notebook 06 '
        '(class hierarchy, labels, redirects, repair candidates) has not been run on all magazines yet. Record counts: exact for '
        'the 100 largest magazines (ELB list, page 1), approximate for the manual list of wrong links (revistas_mal_enlazadas.csv), '
        'unknown otherwise.')}, ensure_ascii=False), encoding='utf-8')
    return m


if __name__ == '__main__':
    m = main()
    assert verdict('Q1', 'broadcaster, state-owned enterprise') == 'wrong class: organization'
    assert verdict('Q1', 'scientific journal') == 'ok' and verdict('Q1', 'village of Poland') == 'wrong class: place'
    print(m.verdict.value_counts().to_string())
