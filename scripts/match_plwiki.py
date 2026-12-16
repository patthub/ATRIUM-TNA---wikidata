"""Proposals for wrong magazine links from Polish Wikipedia.

Reads data/magazines/magazines_evaluated.csv (verdict != ok = wrong link), fetches the articles of
Kategoria:Czasopisma w języku polskim (and its subcategories) with their Wikidata items (pageprops.wikibase_item)
and matches the English (instances.csv) or Polish label of the wrongly linked item to the article title, without the
part in parentheses. Polish labels are read from Wikidata (wbgetentities, read-only).
A wrong link whose label matches one or more Polish periodicals is treated as a Polish magazine.

Output (data/magazines/):
  plwiki_periodicals.json   the category members (cache; delete it to fetch again)
  pl_labels.json            Polish labels of the wrongly linked items (cache)
  plwiki_matches.csv        one row per wrong link with a match: proposed QID when exactly one article matches
  magazine_fix_candidates.csv  the matches added as repair candidates (earlier Polish Wikipedia rows replaced),
                            read by scripts/build_dashboard.py and backend/app.py
Read-only: nothing is written to Wikipedia, Wikidata or ELB.

Usage: python scripts/match_plwiki.py
"""
import csv, json, re, sys, time, unicodedata
from pathlib import Path
import requests

OUT = Path('data/magazines')
CATEGORY = 'Kategoria:Czasopisma w języku polskim'
API = 'https://pl.wikipedia.org/w/api.php'
UA = {'User-Agent': 'ELB-Wikidata-TNA/0.1 (https://patthub.github.io/ATRIUM-TNA---wikidata/)'}


def norm(s):
    s = re.sub(r'\s*\(.*?\)\s*$', '', s)                      # "Akcent (kwartalnik)" -> "Akcent"
    s = ''.join(c for c in unicodedata.normalize('NFKD', s.replace('ł', 'l').replace('Ł', 'L')) if not unicodedata.combining(c))
    return re.sub(r'[\W_]+', ' ', s).strip().casefold()


def members(category):
    """Articles of the category and its subcategories: [{title, qid, category}]."""
    pages, todo, seen = [], [category], set()
    while todo:
        cat = todo.pop()
        seen.add(cat)
        params = {'action': 'query', 'format': 'json', 'generator': 'categorymembers', 'gcmtitle': cat,
                  'gcmtype': 'page|subcat', 'gcmlimit': 500, 'prop': 'pageprops', 'ppprop': 'wikibase_item'}
        while True:
            r = requests.get(API, params=params, headers=UA, timeout=60)
            r.raise_for_status()
            d = r.json()
            for p in d.get('query', {}).get('pages', {}).values():
                if p['ns'] == 14:
                    if p['title'] not in seen: todo.append(p['title'])
                elif p['ns'] == 0:
                    pages.append({'title': p['title'], 'qid': p.get('pageprops', {}).get('wikibase_item', ''), 'category': cat})
            if 'continue' not in d:
                break
            params.update(d['continue'])
            time.sleep(0.5)
        print(cat, len(pages), file=sys.stderr)
    return list({p['title']: p for p in pages}.values())


def pl_labels(qids):
    out = {}
    for i in range(0, len(qids), 50):
        r = requests.get('https://www.wikidata.org/w/api.php', headers=UA, timeout=60, params={
            'action': 'wbgetentities', 'ids': '|'.join(qids[i:i + 50]), 'props': 'labels', 'languages': 'pl', 'format': 'json'})
        r.raise_for_status()
        out.update({q: e.get('labels', {}).get('pl', {}).get('value', '') for q, e in r.json()['entities'].items()})
        time.sleep(0.5)
    return out


def match(wrong, pages):
    """wrong: [{qid, wd_label, ...}] -> rows with all matching articles and a proposal when exactly one has a QID."""
    by_name = {}
    for p in pages:
        by_name.setdefault(norm(p['title']), []).append(p)
    rows = []
    for m in wrong:
        names = {norm(m['wd_label']), norm(m.get('pl_label', ''))} - {''}
        hits = list({p['title']: p for n in names for p in by_name.get(n, []) if p['qid'] and p['qid'] != m['qid']}.values())
        if hits:
            rows.append({'qid': m['qid'], 'wd_label': m['wd_label'], 'pl_label': m.get('pl_label', ''), 'verdict': m['verdict'], 'classes': m['classes'],
                         'n_matches': len(hits), 'proposed_qid': hits[0]['qid'] if len(hits) == 1 else '',
                         'plwiki_titles': '|'.join(p['title'] for p in hits), 'plwiki_qids': '|'.join(p['qid'] for p in hits)})
    return rows


def main():
    cache = OUT / 'plwiki_periodicals.json'
    if not cache.exists():
        cache.write_text(json.dumps(members(CATEGORY), ensure_ascii=False), encoding='utf-8')
    pages = json.loads(cache.read_text(encoding='utf-8'))
    with (OUT / 'magazines_evaluated.csv').open(encoding='utf-8') as f:
        wrong = [r for r in csv.DictReader(f) if r['verdict'] != 'ok']
    cache = OUT / 'pl_labels.json'
    if not cache.exists():
        cache.write_text(json.dumps(pl_labels([r['qid'] for r in wrong]), ensure_ascii=False), encoding='utf-8')
    pl = json.loads(cache.read_text(encoding='utf-8'))
    for r in wrong:
        r['pl_label'] = pl.get(r['qid'], '')
    rows = match(wrong, pages)
    with (OUT / 'plwiki_matches.csv').open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, ['qid', 'wd_label', 'pl_label', 'verdict', 'classes', 'n_matches', 'proposed_qid', 'plwiki_titles', 'plwiki_qids'])
        w.writeheader(); w.writerows(rows)
    cand_path, src = OUT / 'magazine_fix_candidates.csv', 'Polish Wikipedia: '
    cols = ['qid', 'cand_qid', 'cand_label', 'cand_desc', 'lang_match', 'title_similarity']
    old = [c for c in csv.DictReader(cand_path.open(encoding='utf-8'))] if cand_path.exists() else []
    new = [{'qid': r['qid'], 'cand_qid': q, 'cand_label': re.sub(r'\s*\(.*?\)\s*$', '', t), 'cand_desc': src + t,
            'lang_match': 'True', 'title_similarity': '1.0'}
           for r in rows for t, q in zip(r['plwiki_titles'].split('|'), r['plwiki_qids'].split('|'))]
    with cand_path.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, cols, extrasaction='ignore')
        w.writeheader(); w.writerows([c for c in old if not c.get('cand_desc', '').startswith(src)] + new)
    print(f'{len(pages)} articles in the category; {len(wrong)} wrong links; {len(rows)} match a Polish periodical, '
          f'{sum(1 for r in rows if r["proposed_qid"])} with exactly one match')
    return rows


if __name__ == '__main__':
    assert norm('Akcent (kwartalnik)') == norm('AKCENT') == 'akcent' and norm('Życie Literackie') == 'zycie literackie'
    assert match([{'qid': 'Q1', 'wd_label': 'Poland', 'pl_label': 'Polska', 'verdict': '', 'classes': ''}],
                 [{'title': 'Polska (miesięcznik)', 'qid': 'Q3'}])[0]['proposed_qid'] == 'Q3'
    assert match([{'qid': 'Q1', 'wd_label': 'Akcent', 'verdict': 'wrong class: organization', 'classes': 'musical group'}],
                 [{'title': 'Akcent (kwartalnik)', 'qid': 'Q2'}, {'title': 'Akcent (zespół)', 'qid': ''}])[0]['proposed_qid'] == 'Q2'
    main()
