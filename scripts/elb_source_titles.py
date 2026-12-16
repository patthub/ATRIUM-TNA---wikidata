"""How ELB records cite each wrongly linked magazine: title as catalogued in the source, record count, sample records.

Sources, in this order (later ones fill only QIDs still missing):
  1. data/elb_entities.csv          local harvest (type 'journal'): title as catalogued in the records
     data/elb_magazines_page1_*.html  saved page of the ELB magazine list: exact record count; the title shown there is
                                    the label of the linked item, not the catalogued title
  2. --export FILE                  CSV: qid, elb_titles ('|'-separated), records, record_ids, optional source
  3. ELB API (read-only)            one request per QID; stops at the first block (HTTP 403/429 or a non-JSON answer)

Output: data/magazines/elb_source.csv (qid, elb_titles, records, record_ids, source). Re-running keeps rows already there,
so an interrupted API run continues where it stopped.

    python scripts/elb_source_titles.py                     # local data only
    python scripts/elb_source_titles.py --api 5              # + API for at most 5 QIDs (test first)
    python scripts/elb_source_titles.py --export elb.csv
"""
import argparse, csv, re, time
from html import unescape
from collections import Counter
from pathlib import Path
import requests

D = Path('data')
OUT = D / 'magazines' / 'elb_source.csv'
COLS = ['qid', 'elb_titles', 'records', 'record_ids', 'source']
API = 'https://literarybibliography.eu/pl/api/biblio'
UA = {'User-Agent': 'ELB-Wikidata-TNA/0.1 (IBL PAN; https://patthub.github.io/ATRIUM-TNA---wikidata/)'}
DELAY = 1.0


class Blocked(Exception):
    pass


def from_api(qid):
    r = requests.get(API, headers=UA, timeout=60, params={
        'lookfor': '', 'limit': 20, 'resultSize': 'extended', 'withFacets': 'with_roles_wiki',
        'useFacet': f'with_roles_wiki:"{qid}|sourceMagazine"'})
    if r.status_code in (403, 429) or 'json' not in r.headers.get('Content-Type', ''):
        raise Blocked(f'{r.status_code} {r.headers.get("Content-Type", "")}')
    r.raise_for_status()
    d = r.json()
    titles = Counter(t for doc in d.get('docs', [])
                     if (t := ((doc.get('relations', {}).get('magazines', {}).get('all', {}).get(qid)) or {}).get('title')))
    return {'qid': qid, 'elb_titles': '|'.join(t for t, _ in titles.most_common()), 'records': d.get('totalResults', ''),
            'record_ids': '|'.join(doc.get('id', '') for doc in d.get('docs', [])[:5]), 'source': 'ELB records (API ' + time.strftime('%Y-%m-%d') + '): catalogued title'}


def main(api=0, export=None):
    rows = {r['qid']: r for r in csv.DictReader(OUT.open(encoding='utf-8'))} if OUT.exists() else {}
    with (D / 'magazines' / 'magazines_evaluated.csv').open(encoding='utf-8') as f:
        wrong = [r['qid'] for r in csv.DictReader(f) if r['verdict'] != 'ok']
    if (D / 'elb_entities.csv').exists():
        for e in csv.DictReader((D / 'elb_entities.csv').open(encoding='utf-8')):
            if e['type'] == 'journal' and e['qid'] in wrong and e['qid'] not in rows:
                rows[e['qid']] = {'qid': e['qid'], 'elb_titles': e['name'], 'records': e['records'] + ' in the sample',
                                  'record_ids': '|'.join(e['record_ids'].split('|')[:5]), 'source': 'ELB records (local harvest): catalogued title'}
    for page in sorted(D.glob('elb_magazines_page*.html')):
        for box in page.read_text(encoding='utf-8').split('class="result-box magazines-result')[1:]:
            q = re.search(r'id="magazines_(Q\d+)"', box)
            t, n = re.search(r'<h4>(.*?)</h4>', box, re.S), re.search(r'title="([\d.]+) as source magazine"', box)
            if q and q.group(1) in wrong and q.group(1) not in rows:
                rows[q.group(1)] = {'qid': q.group(1), 'elb_titles': ' '.join(unescape(re.sub(r'<[^>]+>', ' ', t.group(1))).split()) if t else '',
                                    'records': n.group(1).replace('.', '') if n else '', 'record_ids': '',
                                    'source': 'ELB magazine list (' + page.stem.rsplit('_', 1)[-1] + '): label of the linked item, exact record count'}
    if export:
        for e in csv.DictReader(Path(export).open(encoding='utf-8-sig')):
            if e['qid'] in wrong and e['qid'] not in rows:
                rows[e['qid']] = {**{c: e.get(c, '') for c in COLS}, 'source': e.get('source') or 'ELB export ' + Path(export).name}
    todo = [q for q in wrong if q not in rows][:api]
    try:
        for i, q in enumerate(todo):
            rows[q] = from_api(q)
            print(i + 1, q, rows[q]['elb_titles'], rows[q]['records'], flush=True)
            time.sleep(DELAY)
    except Blocked as e:
        print('ELB blocked the request, stopped:', e)
    finally:
        with OUT.open('w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, COLS)
            w.writeheader(); w.writerows(rows[q] for q in wrong if q in rows)
    print(f'{sum(q in rows for q in wrong)} of {len(wrong)} wrong links have an ELB value -> {OUT}')


if __name__ == '__main__':
    a = argparse.ArgumentParser()
    a.add_argument('--api', type=int, default=0, help='max number of API requests')
    a.add_argument('--export')
    x = a.parse_args()
    main(x.api, x.export)
