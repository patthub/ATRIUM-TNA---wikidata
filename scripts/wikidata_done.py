"""Magazine links corrected in Wikidata outside the app (decision file with the QIDs used) -> dashboard table.

Input:  decision file, ';'-separated, Spanish headers (default: revistas_decisiones_con_Q.csv):
        Q actual; Etiqueta actual; Título real en ELB; ISSN en ELB; Años en ELB; Registros; Acción; Q propuesto;
        Confianza; Fichero QuickStatements; Notas
Output: data/magazines/wikidata_done.csv        one row per wrongly linked magazine
        data/magazines/wikidata_done_items.csv  the target items as they are in Wikidata now (one SPARQL request)
Nothing is written to Wikidata or ELB.

    python scripts/wikidata_done.py [revistas_decisiones_con_Q.csv]
"""
import csv, re, sys
from pathlib import Path
import requests

D = Path('data') / 'magazines'
WDQS = 'https://query.wikidata.org/sparql'
UA = {'User-Agent': 'ELB-Wikidata-TNA/0.1 (IBL PAN; https://patthub.github.io/ATRIUM-TNA---wikidata/)'}
QID = re.compile(r'\bQ[1-9]\d*\b')
ACTION = {'Relink (creado)': 'relink to new item', 'Relink': 'relink to existing item', 'No crear': 'no item',
          'Corregir: separar': 'split'}
CONFIDENCE = {'Verificada en catálogo': 'verified in ISSN catalogue', 'Alta': 'high', 'Solo datos de ELB': 'ELB data only',
              'Parcial': 'partial'}
COLS = ['qid', 'wd_label', 'elb_title', 'elb_issn', 'elb_years', 'records', 'action', 'new_qids', 'new_qids_text',
        'confidence', 'qs_file', 'notes']
ITEM_COLS = ['qid', 'label', 'description', 'classes', 'issn', 'inception', 'exists']


def rows(path):
    out = []
    for r in csv.DictReader(open(path, encoding='utf-8-sig'), delimiter=';'):
        conf = r['Confianza'].strip()
        notes = r['Notas'].strip()
        if conf and conf not in CONFIDENCE:   # free text in the confidence column: keep it as a note
            notes, conf = f'{conf} {notes}'.strip(), ''
        out.append({'qid': r['Q actual'].strip(), 'wd_label': r['Etiqueta actual'].strip(), 'elb_title': r['Título real en ELB'].strip(),
                    'elb_issn': r['ISSN en ELB'].strip(), 'elb_years': r['Años en ELB'].strip(), 'records': r['Registros'].strip(),
                    'action': ACTION.get(r['Acción'].strip(), r['Acción'].strip()),
                    'new_qids': '|'.join(dict.fromkeys(QID.findall(r['Q propuesto']))), 'new_qids_text': r['Q propuesto'].strip(),
                    'confidence': CONFIDENCE.get(conf, conf), 'qs_file': r['Fichero QuickStatements'].strip(), 'notes': notes})
    return out


def items(qids):
    q = 'SELECT ?item ?label ?desc (GROUP_CONCAT(DISTINCT ?cl; separator="; ") AS ?classes) ' \
        '(GROUP_CONCAT(DISTINCT ?issn; separator="; ") AS ?issns) (MIN(?inc) AS ?inception) WHERE {\n' \
        f'  VALUES ?item {{ {" ".join("wd:" + x for x in sorted(qids))} }}\n' \
        '  OPTIONAL { ?item rdfs:label ?label . FILTER(LANG(?label) IN ("mul", "pl", "cs", "fi", "en")) }\n' \
        '  OPTIONAL { ?item schema:description ?desc . FILTER(LANG(?desc) = "en") }\n' \
        '  OPTIONAL { ?item wdt:P31 ?c . ?c rdfs:label ?cl . FILTER(LANG(?cl) = "en") }\n' \
        '  OPTIONAL { ?item wdt:P236 ?issn }\n' \
        '  OPTIONAL { ?item wdt:P571 ?inc }\n' \
        '} GROUP BY ?item ?label ?desc'
    r = requests.post(WDQS, data={'query': q, 'format': 'json'}, headers=UA, timeout=120)
    r.raise_for_status()
    found = {}
    for b in r.json()['results']['bindings']:
        qid = b['item']['value'].rsplit('/', 1)[1]
        v = lambda k: b.get(k, {}).get('value', '')
        if qid not in found or (v('label') and not found[qid]['label']):   # one row per item; any label language
            found[qid] = {'qid': qid, 'label': v('label'), 'description': v('desc'), 'classes': v('classes'),
                          'issn': v('issns'), 'inception': v('inception')[:10].lstrip('+'), 'exists': 'yes' if v('classes') or v('label') else 'no'}
    return [found.get(x, {'qid': x, 'exists': 'no'}) for x in sorted(qids)]


def main(path='revistas_decisiones_con_Q.csv'):
    data = rows(path)
    targets = items({x for r in data for x in r['new_qids'].split('|') if x})
    for name, cols, rs in [('wikidata_done.csv', COLS, data), ('wikidata_done_items.csv', ITEM_COLS, targets)]:
        with (D / name).open('w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, cols, extrasaction='ignore')
            w.writeheader(); w.writerows(rs)
    missing = [t['qid'] for t in targets if t.get('exists') != 'yes']
    print(f'{len(data)} magazines, {len(targets)} target items, not found in Wikidata: {", ".join(missing) or "none"} -> {D}')


if __name__ == '__main__':
    main(*sys.argv[1:])
