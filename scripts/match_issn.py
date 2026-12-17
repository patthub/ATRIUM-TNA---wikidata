"""Wrong magazine links -> Wikidata items with the ISSN that ELB's own records give for the magazine.

Input:  data/magazines/elb_source.csv (elb_issn, from scripts/elb_source_titles.py --api)
Output: data/magazines/issn_candidates.csv, one row per (linked QID, ISSN, candidate item):
        qid, elb_title, elb_issn, candidate, candidate_label, candidate_classes, is_current
A candidate is the item that has the ISSN in P236 (ISSN) or P7363 (ISSN-L). No candidate -> one row with candidate empty.
One SPARQL request to Wikidata for all ISSNs; nothing is written to Wikidata.

    python scripts/match_issn.py
"""
import csv, re
from pathlib import Path
import requests

D = Path('data') / 'magazines'
WDQS = 'https://query.wikidata.org/sparql'
UA = {'User-Agent': 'ELB-Wikidata-TNA/0.1 (IBL PAN; https://patthub.github.io/ATRIUM-TNA---wikidata/)'}
COLS = ['qid', 'elb_title', 'elb_issn', 'candidate', 'candidate_label', 'candidate_classes', 'is_current']
ISSN = re.compile(r'\b(\d{4}-\d{3}[\dXx])\b')


def lookup(issns):
    q = 'SELECT ?issn ?item ?itemLabel (GROUP_CONCAT(DISTINCT ?cl; separator="; ") AS ?classes) WHERE {\n' \
        f'  VALUES ?issn {{ {" ".join(f"{chr(34)}{i}{chr(34)}" for i in sorted(issns))} }}\n' \
        '  { ?item wdt:P236 ?issn } UNION { ?item wdt:P7363 ?issn }\n' \
        '  OPTIONAL { ?item wdt:P31 ?c . ?c rdfs:label ?cl . FILTER(LANG(?cl) = "en") }\n' \
        '  SERVICE wikibase:label { bd:serviceParam wikibase:language "pl,en,cs,fi,es,mul". }\n' \
        '} GROUP BY ?issn ?item ?itemLabel'
    r = requests.post(WDQS, data={'query': q, 'format': 'json'}, headers=UA, timeout=120)
    r.raise_for_status()
    out = {}
    for b in r.json()['results']['bindings']:
        out.setdefault(b['issn']['value'], []).append((b['item']['value'].rsplit('/', 1)[1], b['itemLabel']['value'], b.get('classes', {}).get('value', '')))
    return out


def main():
    src = [r for r in csv.DictReader((D / 'elb_source.csv').open(encoding='utf-8')) if r.get('elb_issn')]
    # elb_issn: 'ISSN (n)|ISSN (n)'
    pairs = [(r, i.upper()) for r in src for i in dict.fromkeys(ISSN.findall(r['elb_issn']))]
    found = lookup({i for _, i in pairs}) if pairs else {}
    rows = []
    for r, i in pairs:
        title = r['elb_titles'].split('|')[0]
        for item, label, classes in found.get(i) or [('', '', '')]:
            rows.append({'qid': r['qid'], 'elb_title': title, 'elb_issn': i, 'candidate': item, 'candidate_label': label,
                         'candidate_classes': classes, 'is_current': 'yes' if item == r['qid'] else ''})
    with (D / 'issn_candidates.csv').open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, COLS)
        w.writeheader(); w.writerows(rows)
    hit = {r['qid'] for r in rows if r['candidate'] and not r['is_current']}
    print(f'{len(src)} wrong links with an ELB ISSN; {len(hit)} have another item with that ISSN -> {D / "issn_candidates.csv"}')


if __name__ == '__main__':
    main()
