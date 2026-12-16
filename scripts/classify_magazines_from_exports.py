"""Interim magazine check from Wikidata Query Service exports, without the full notebook 06 run.

Input: data/instances.csv (revista, revistaLabel, instancias), a Wikidata Query Service export of the classes (P31)
of every Wikidata item linked as a magazine in ELB. Record counts are not part of it.
Optional: data/viaf-issn.csv (revista, revistaLabel, VIAF, ISSN), identifiers of the same linked items (P214, P236).
Existing repair candidates (magazine_fix_candidates.csv, e.g. from scripts/match_plwiki.py) are kept.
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
    i['qid'] = i.revista.str.rsplit('/', n=1).str[-1]
    m = i.drop_duplicates('qid').rename(columns={'instancias': 'classes', 'revistaLabel': 'wd_label'})
    m['wd_label'] = m.wd_label.where(m.wd_label != m.qid, '')    # WDQS returns the QID when there is no label
    m['verdict'] = [verdict(q, c) for q, c in zip(m.qid, m.classes)]
    m = m.assign(elb_title=m.wd_label, records=0, records_known=False, title_checked=False, title_similarity='', lang='mul',
                 record_ids='', Dialnet='')
    ids = D / 'viaf-issn.csv'
    v = pd.read_csv(ids, dtype=str).fillna('') if ids.exists() else pd.DataFrame(columns=['revista', 'VIAF', 'ISSN'])
    v['qid'] = v.revista.str.rsplit('/', n=1).str[-1]
    m = m.merge(v[['qid', 'VIAF', 'ISSN']].drop_duplicates('qid'), on='qid', how='left').fillna({'VIAF': '', 'ISSN': ''})
    for c in ['VIAF', 'ISSN']:
        m[c] = m[c].str.replace(r'\s*,\s*', '|', regex=True)
        m['n_' + c.lower()] = m[c].map(lambda x: len(x.split('|')) if x else 0)

    OUT.mkdir(exist_ok=True)
    m.to_csv(OUT / 'magazines_evaluated.csv', index=False)
    if not (OUT / 'magazine_fix_candidates.csv').exists():
        pd.DataFrame(columns=['qid', 'cand_qid', 'cand_label', 'cand_desc', 'lang_match', 'title_similarity']).to_csv(
            OUT / 'magazine_fix_candidates.csv', index=False)
    bad = m[m.verdict != 'ok']
    pd.DataFrame([{'run': time.strftime('%Y-%m-%d %H:%M'), 'input': 'instances.csv' + (', viaf-issn.csv' if ids.exists() else ''), 'magazines': len(m),
                   'wrong links': len(bad), 'correct': len(m) - len(bad)}]).to_csv(OUT / 'history.csv', index=False)
    (OUT / 'meta.json').write_text(json.dumps({'elb_total': len(m), 'note': (
        f'Source: instances.csv ({time.strftime("%Y-%m-%d")}), the classes (P31) of all {len(m)} Wikidata items linked as '
        'magazines in ELB' + ('; viaf-issn.csv, their VIAF and ISSN identifiers.' if ids.exists() else '.') + ' Classification by class label; the full check of notebook 06 (class hierarchy, titles, repair '
        'candidates) has not been run on all magazines. Record counts are not part of the input.')}, ensure_ascii=False), encoding='utf-8')
    return m


if __name__ == '__main__':
    m = main()
    assert verdict('Q1', 'broadcaster, state-owned enterprise') == 'wrong class: organization'
    assert verdict('Q1', 'scientific journal') == 'ok' and verdict('Q1', 'village of Poland') == 'wrong class: place'
    print(m.verdict.value_counts().to_string())
