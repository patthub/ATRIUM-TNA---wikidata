"""Places linked in ELB, classified by the kind of the linked Wikidata item -> data for the dashboard.

Input:  lugares_clasificados.csv (';', one row per place QID: classification, detail, P31 types, labels, descriptions,
        ELB coordinates, country P17, distance to the Wikidata coordinate, redirect, proposed QID, review note in Spanish)
        data/places/notes_translations.csv (es, en, pl): translations of the review notes
Output: data/places/places.json
One Wikidata API request for the labels of the most frequent countries; nothing is written to Wikidata or ELB.

    python scripts/places_classified.py [lugares_clasificados.csv]
"""
import csv, json, sys
from pathlib import Path
import pandas as pd
import requests

D = Path('data') / 'places'
UA = {'User-Agent': 'ELB-Wikidata-TNA/0.1 (IBL PAN; https://patthub.github.io/ATRIUM-TNA---wikidata/)'}
CLASSES = {'Localidad o división administrativa': 'locality or administrative unit',
           'País, región o entidad histórica': 'country, region or historical entity',
           'Accidente geográfico o espacio natural': 'landform or natural area',
           'Raro': 'unusual: not a place as such', 'Problema técnico': 'technical problem'}
DETAIL = {'Estación de tren o metro': 'railway or metro station', 'Fusionado con otro elemento': 'merged into another item (redirect)',
          'Castillo, palacio o fortaleza': 'castle, palace or fortress', 'Iglesia o monasterio': 'church or monastery',
          'Otros (monumento, yacimiento, edificio…)': 'other (monument, site, building)',
          'Museo, biblioteca o centro cultural': 'museum, library or cultural centre', 'Empresa u organización': 'company or organization',
          'Calle, puente u obra pública': 'street, bridge or public works', 'Universidad o centro educativo': 'university or school',
          'Página duplicada (cebuano)': 'duplicate page (Cebuano Wikipedia)', 'Campo de concentración': 'concentration camp'}
FAR_KM = 10   # ELB coordinate this far from the Wikidata coordinate: listed for review


def country_labels(qids):
    r = requests.get('https://www.wikidata.org/w/api.php', params={'action': 'wbgetentities', 'ids': '|'.join(qids), 'props': 'labels',
                     'languages': 'en', 'format': 'json'}, headers=UA, timeout=60)
    r.raise_for_status()
    return {q: e.get('labels', {}).get('en', {}).get('value', q) for q, e in r.json()['entities'].items()}


def main(path='lugares_clasificados.csv'):
    d = pd.read_csv(path, sep=';', dtype=str, encoding='utf-8-sig').fillna('')
    tr = {r['es']: r for r in csv.DictReader((D / 'notes_translations.csv').open(encoding='utf-8'))} if (D / 'notes_translations.csv').exists() else {}
    cls = list(CLASSES.values())
    d['cls'] = d['Clasificación'].map(CLASSES).fillna('other')
    d['detail'] = d['Detalle'].map(DETAIL).fillna(d['Detalle'])
    d['country'] = d['País (P17)'].str.split(' | ', regex=False).str[0]
    d['dist'] = pd.to_numeric(d['Distancia a coordenada Wikidata (km)'], errors='coerce').fillna(0)
    d['label'] = d['Etiqueta en'].where(d['Etiqueta en'] != '', d['Etiqueta mul']).where(lambda s: s != '', d['Etiqueta pl'])
    top = d.country[d.country != ''].value_counts().head(20)
    names = country_labels(list(top.index))

    review = d[d.cls.isin(cls[3:]) | (d['Q propuesto'] != '') | (d['Nota de revisión'] != '') | (d.dist >= FAR_KM)]
    out = {
        'items': len(d), 'classes': cls, 'far_km': FAR_KM,
        'counts': {c: int((d.cls == c).sum()) for c in cls},
        'details': [{'cls': c, 'detail': k, 'items': int(v)} for (c, k), v in d[d.detail != ''].groupby(['cls', 'detail']).size().sort_values(ascending=False).items()],
        'countries': [{'qid': q, 'label': names.get(q, q), **{c: int(((d.country == q) & (d.cls == c)).sum()) for c in cls}} for q in top.index],
        'distance': {'0': int((d.dist == 0).sum()), '0-10': int(((d.dist > 0) & (d.dist < 10)).sum()), '10-50': int(((d.dist >= 10) & (d.dist < 50)).sum()),
                     '50-100': int(((d.dist >= 50) & (d.dist < 100)).sum()), '100+': int((d.dist >= 100).sum())},
        # compact: [qid, label, class index, lat, lon]
        'points': [[r.Q, r.label, cls.index(r.cls) if r.cls in cls else 0, round(float(r['Latitud ELB']), 3), round(float(r['Longitud ELB']), 3)]
                   for _, r in d.iterrows() if r['Latitud ELB'] and r['Longitud ELB']],
        'review': [{'qid': r.Q, 'label': r.label, 'cls': r.cls, 'detail': r.detail, 'types': r['Tipos (nombre)'],
                    'country': names.get(r.country, r.country), 'dist': round(float(r.dist), 1), 'redirect': r['Redirige a'],
                    'proposed': r['Q propuesto'], 'note': r['Nota de revisión'],
                    'note_en': tr.get(r['Nota de revisión'], {}).get('en', ''), 'note_pl': tr.get(r['Nota de revisión'], {}).get('pl', '')}
                   for _, r in review.iterrows()],
    }
    (D / 'places.json').write_text(json.dumps(out, ensure_ascii=False), encoding='utf-8')
    print(f'{len(d)} places, {len(out["points"])} with coordinates, {len(out["review"])} to review -> {D / "places.json"}')


if __name__ == '__main__':
    main(*sys.argv[1:])
