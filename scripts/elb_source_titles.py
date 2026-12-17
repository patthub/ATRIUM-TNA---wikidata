"""How ELB records cite each wrongly linked magazine: title as catalogued in the source, record count, sample records.

Sources, in this order (later ones fill only QIDs still missing):
  1. data/elb_entities.csv          local harvest (type 'journal'): title as catalogued in the records
     data/elb_magazines_page1_*.html  saved page of the ELB magazine list: exact record count; the title shown there is
                                    the label of the linked item, not the catalogued title
  2. --export FILE                  CSV: qid, elb_titles ('|'-separated), records, record_ids, optional source
  3. ELB API (read-only)            one request per QID; stops at the first block (HTTP 403/429 or a non-JSON answer)

Output: data/magazines/elb_source.csv (qid, elb_titles, records, record_ids, source, bibliographies, elb_issn, years) and, from
the API, data/magazines/elb_records.csv (up to 20 sample records per QID: bibliography, title, author, year, language,
country, ISSN, part of the magazine). Raw API answers are kept in data/magazines/elb_api/{QID}.json and reused, so a QID
is never requested twice. Re-running keeps rows already there, so an interrupted API run continues where it stopped.

    python scripts/elb_source_titles.py                     # local data only
    python scripts/elb_source_titles.py --api 5              # + API for at most 5 QIDs (test first)
    python scripts/elb_source_titles.py --export elb.csv
"""
import argparse, csv, json, re, time
from html import unescape
from collections import Counter
from pathlib import Path
import requests

D = Path('data')
OUT = D / 'magazines' / 'elb_source.csv'
COLS = ['qid', 'elb_titles', 'records', 'record_ids', 'source', 'bibliographies', 'elb_issn', 'years']
REC = D / 'magazines' / 'elb_records.csv'
REC_COLS = ['qid', 'record_id', 'bibliography', 'title', 'author', 'year', 'language', 'country', 'issn', 'magazine_title', 'part', 'url']
RAW = D / 'magazines' / 'elb_api'
API = 'https://literarybibliography.eu/pl/api/biblio'
UA = {'User-Agent': 'ELB-Wikidata-TNA/0.1 (IBL PAN; https://patthub.github.io/ATRIUM-TNA---wikidata/)'}
DELAY = 3.0


class Blocked(Exception):
    pass


def fetch(qid):
    """Raw API answer for one magazine QID; from RAW if already saved (no request), else one request."""
    f = RAW / f'{qid}.json'
    if f.exists():
        return json.loads(f.read_text(encoding='utf-8')), False
    r = requests.get(API, headers=UA, timeout=60, params={
        'lookfor': '', 'limit': 20, 'resultSize': 'extended', 'withFacets': 'with_roles_wiki',
        'useFacet': f'with_roles_wiki:"{qid}|sourceMagazine"'})
    if r.status_code in (403, 429) or 'json' not in r.headers.get('Content-Type', ''):
        raise Blocked(f'{r.status_code} {r.headers.get("Content-Type", "")}')
    r.raise_for_status()
    RAW.mkdir(parents=True, exist_ok=True)
    f.write_text(r.text, encoding='utf-8')
    return r.json(), True


def records(qid, d):
    """Sample records of one API answer, one dict per record."""
    out = []
    for doc in d.get('docs', []):
        rel = doc.get('relations', {})
        m = rel.get('magazines', {}).get('all', {}).get(qid) or {}
        lang = (rel.get('language') or {}).get('publication') or []
        out.append({'qid': qid, 'record_id': doc.get('id', ''), 'bibliography': (rel.get('sourceDB') or {}).get('name', ''),
                    'title': doc.get('title', ''), 'author': '; '.join(doc.get('author') or []),
                    'year': '|'.join(rel.get('publicationYear') or []), 'language': '|'.join(l.split('|')[0] for l in lang),
                    'country': (rel.get('publicationCountry') or {}).get('code', ''), 'issn': m.get('issn', '').rstrip(' .-:'),
                    'magazine_title': m.get('title', ''), 'part': m.get('relatedParts', ''),
                    'url': 'https://literarybibliography.eu/pl/results/biblio/record/' + doc.get('id', '')})
    return out


def summary(qid, d, recs):
    n = lambda xs: '|'.join(f'{k} ({v})' for k, v in Counter(x for x in xs if x).most_common())
    years = sorted(int(y) for r in recs for y in r['year'].split('|') if y.isdigit())
    return {'qid': qid, 'elb_titles': '|'.join(t for t, _ in Counter(r['magazine_title'] for r in recs if r['magazine_title']).most_common()),
            'records': d.get('totalResults', ''), 'record_ids': '|'.join(r['record_id'] for r in recs[:5]),
            'source': 'ELB records (API ' + time.strftime('%Y-%m-%d') + '): catalogued title',
            'bibliographies': n(r['bibliography'] for r in recs) + (' in the first 20 records' if recs else ''),
            'elb_issn': n(r['issn'] for r in recs), 'years': f'{years[0]}-{years[-1]}' if years else ''}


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
    recs = {}
    # saved raw answers first (no requests), then at most `api` new requests
    todo = [q for q in wrong if (RAW / f'{q}.json').exists()]
    todo += [q for q in wrong if not (RAW / f'{q}.json').exists()][:api]
    sent = 0
    try:
        for q in todo:
            d, new = fetch(q)
            recs[q] = records(q, d)
            rows[q] = {**rows.get(q, {}), **summary(q, d, recs[q])}
            print('API' if new else 'saved', q, rows[q]['elb_titles'], rows[q]['records'], rows[q]['bibliographies'], flush=True)
            if new:
                sent += 1
                time.sleep(DELAY)
    except Blocked as e:
        print('ELB blocked the request, stopped:', e)
    finally:
        with OUT.open('w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, COLS, restval='')
            w.writeheader(); w.writerows(rows[q] for q in wrong if q in rows)
        with REC.open('w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, REC_COLS)
            w.writeheader(); w.writerows(r for q in wrong for r in recs.get(q, []))
        print(f'{sent} API requests sent')
    print(f'{sum(q in rows for q in wrong)} of {len(wrong)} wrong links have an ELB value -> {OUT}')


if __name__ == '__main__':
    a = argparse.ArgumentParser()
    a.add_argument('--api', type=int, default=0, help='max number of API requests')
    a.add_argument('--export')
    x = a.parse_args()
    main(x.api, x.export)
