"""Harvest ELB entities (persons, magazines, ... ) with their Wikidata QIDs from the ELB search API.

Writes data/elb_entities.csv in the format the notebooks expect:
    elb_id, name, type, qid, viaf_id, nkc_id, issn, best_label, records, record_ids
(record_ids: ELB record ids the entity occurs in, '|'-separated; target of the QID write-back)

bestLabel layout differs by group (seen 2026-12-14):
    persons:   'Name|dates|viaf|nkc|QID'
    magazines: 'Title||ISSN' (unlinked) or 'Label|Label|...' (5 label variants, linked)
    places/corporates/events: 'Name||' or label variants - no ids

Usage:
    python scripts/harvest_elb.py                      # PoC demo: 2000 PBL records (default)
    python scripts/harvest_elb.py --use-facet 'source_db_str:"Česká Literární Bibliografie"' --max-records 2000
Facet values seen (source_db_str): Česká Literární Bibliografie, Polska Bibliografia Literacka,
Biblioteca Nacional de España, Kansalliskirjasto.

API limits (https://literarybibliography.eu/pl/api): 100 records/page, page*limit < 99999 per query.
For more, split by facet (source_db_str, publishDate, ...) and run several times; results are merged by elb_id.
"""
import argparse, csv, re, sys, time
from collections import defaultdict
from pathlib import Path
import requests

API = 'https://literarybibliography.eu/pl/api/biblio'
UA = {'User-Agent': 'ELB-Wikidata-TNA/0.1 (IBL PAN)'}
TYPE = {'persons': 'person', 'magazines': 'journal', 'places': 'place', 'corporates': 'corporate',
        'corporate': 'corporate', 'events': 'event'}  # ponytail: group names beyond persons/magazines are guesses; unknown groups keep their own name


def parse_best_label(s):
    """'Name|dates|viaf|nkc|QID' -> dict. Seen in ELB: 'Trojan, Josef|(1905-1965)|306139112|jk01140192|Q12026678'."""
    p = (s or '').split('|') + [''] * 5
    return {'viaf': p[2].strip(), 'nkc': p[3].strip(), 'qid': p[4].strip() if p[4].strip().startswith('Q') else ''}


def entities(record):
    """Yield one dict per entity in a record's `relations` (extended result)."""
    rel = record.get('relations', record)
    for group, roles in rel.items():
        if not isinstance(roles, dict) or 'all' not in roles or not isinstance(roles['all'], dict):
            continue
        for key, e in roles['all'].items():
            if not isinstance(e, dict) or 'wikiQ' not in e:
                continue
            bl = parse_best_label(e.get('bestLabel', '')) if group == 'persons' else {'viaf': '', 'nkc': '', 'qid': ''}
            issn = (e.get('bestLabel') or '').split('|') + ['', '', '']
            issn = issn[2] if group == 'magazines' and re.fullmatch(r'\d{4}-\d{3}[\dX]', issn[2]) else ''
            ids = e.get('ids') if isinstance(e.get('ids'), dict) else {}
            qid = e.get('wikiQ') or bl['qid'] or ''
            yield {
                'elb_id': f'{group}:{key}',
                'name': e.get('name') or e.get('title') or '',
                'type': TYPE.get(group, group),
                'qid': qid,
                'viaf_id': e.get('viaf') or ids.get('viaf') or bl['viaf'],
                'nkc_id': bl['nkc'],
                'issn': issn,
                'best_label': e.get('bestLabel', ''),
            }


def harvest(params, max_records):
    seen, n, page = {}, 0, 1
    recs = defaultdict(set)
    while n < max_records and page * 100 < 99999:
        r = requests.get(API, params={**params, 'page': page, 'limit': 100, 'resultSize': 'extended'},
                         headers=UA, timeout=120)
        r.raise_for_status()
        docs = r.json().get('docs', [])
        if not docs:
            break
        for d in docs:
            for e in entities(d):
                seen.setdefault(e['elb_id'], e)
                recs[e['elb_id']].add(d.get('id', ''))
        n += len(docs); page += 1
        print(f'\r{n} records, {len(seen)} entities', end='', file=sys.stderr)
        time.sleep(0.5)
    print(file=sys.stderr)
    for k, e in seen.items():
        e['record_ids'] = '|'.join(sorted(recs[k] - {''}))
        e['records'] = len(recs[k])
    return seen


def merge_write(path, new):
    path = Path(path)
    rows = {}
    if path.exists():
        with path.open(encoding='utf-8') as f:
            rows = {r['elb_id']: r for r in csv.DictReader(f)}
    for k, e in new.items():
        old = rows.get(k)
        if old:
            ids = set(filter(None, (old.get('record_ids') or '').split('|') + e['record_ids'].split('|')))
            e = {**e, 'record_ids': '|'.join(sorted(ids)), 'records': len(ids) or int(old['records']) + e['records']}
        rows[k] = e
    fields = ['elb_id', 'name', 'type', 'qid', 'viaf_id', 'nkc_id', 'issn', 'best_label', 'records', 'record_ids']
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=fields); w.writeheader(); w.writerows(rows.values())
    return len(rows)


if __name__ == '__main__':
    a = argparse.ArgumentParser()
    a.add_argument('--lookfor', default='')
    a.add_argument('--type', default='allfields')
    a.add_argument('--use-facet', default='source_db_str:"Polska Bibliografia Literacka"')
    a.add_argument('--with-facets', default='')
    a.add_argument('--max-records', type=int, default=2000)
    a.add_argument('--out', default='data/elb_entities.csv')
    x = a.parse_args()
    params = {'lookfor': x.lookfor, 'type': x.type}
    if x.use_facet:
        params |= {'useFacet': x.use_facet, 'withFacets': x.with_facets or x.use_facet.split(':')[0]}
    total = merge_write(x.out, harvest(params, x.max_records))
    print(f'{total} entities in {x.out}')
