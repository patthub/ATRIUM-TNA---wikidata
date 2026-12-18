"""Corporate bodies and events linked in ELB, classified by the kind of the linked Wikidata item -> data for the dashboard.

Input:  entidades_clasificadas.csv, eventos_clasificados.csv (';', one row per QID: section, classification, detail,
        P31 types, labels and descriptions in pl/en/cs/fi/es/mul, missing labels and descriptions, redirect target)
Output: data/classified/corporates.json, data/classified/events.json
No network requests; nothing is written to Wikidata or ELB.

    python scripts/classified.py [entidades_clasificadas.csv] [eventos_clasificados.csv]
"""
import json, sys
from pathlib import Path
import pandas as pd

D = Path('data') / 'classified'
LANGS = ['pl', 'en', 'cs', 'fi', 'es']
CLASSES = {   # first class = the expected kind of item
    'corporates': {'Entidad u organización': 'organization or institution', 'Revisar': 'to check: building or publication',
                   'Raro': 'unusual: not an organization', 'Problema técnico': 'technical problem'},
    'events': {'Evento, premio o certamen': 'event, award or competition', 'Raro': 'unusual: not an event',
               'Problema técnico': 'technical problem'},
}
DETAIL = {'Edificio o monumento': 'building or monument', 'Publicación o web': 'publication or website', 'Lugar': 'place',
          'Persona': 'person', 'Apellido': 'family name', 'Premio o evento': 'award or event', 'Otros': 'other',
          'Fusionado con otro elemento': 'merged into another item (redirect)', 'Sin tipo': 'no class (P31)',
          'Página de desambiguación': 'disambiguation page', 'Página interna de Wikimedia': 'Wikimedia internal page',
          'Elemento borrado': 'deleted item', 'Concepto u otro': 'concept or other',
          'Organización, editorial o institución': 'organization, publisher or institution', 'Publicación o medio': 'publication or media'}


def summary(d, classes):
    cls = list(classes.values())
    d['cls'] = d['Clasificación'].map(classes).fillna(d['Clasificación'])
    d['detail'] = d['Detalle'].map(DETAIL).fillna(d['Detalle'])
    d['label'] = d['Etiqueta en'].where(d['Etiqueta en'] != '', d['Etiqueta mul']).where(lambda s: s != '', d['Etiqueta pl'])
    miss = lambda col, l: int(d[col].str.split().apply(lambda x: l in x).sum())
    review = d[d.cls != cls[0]]
    return {
        'items': len(d), 'classes': cls, 'both': int((d['Sección'] == 'events + corporates').sum()),
        'counts': {c: int((d.cls == c).sum()) for c in cls},
        'details': [{'cls': c, 'detail': k, 'items': int(v)} for (c, k), v in d[d.detail != ''].groupby(['cls', 'detail']).size().sort_values(ascending=False).items()],
        'missing': {l: {'label': miss('Faltan etiquetas', l), 'description': miss('Faltan descripciones', l)} for l in LANGS},
        'types': [{'type': k, 'items': int(v)} for k, v in review['Tipos (nombre)'].str.split(' | ', regex=False).explode()
                  .loc[lambda s: s != ''].value_counts().head(15).items()],
        'review': [{'qid': r.Q, 'label': r.label, 'cls': r.cls, 'detail': r.detail, 'types': r['Tipos (nombre)'],
                    'redirect': r['Redirige a'], 'both': r['Sección'] == 'events + corporates'} for _, r in review.iterrows()],
    }


def main(corporates='entidades_clasificadas.csv', events='eventos_clasificados.csv'):
    D.mkdir(parents=True, exist_ok=True)
    for key, path in (('corporates', corporates), ('events', events)):
        out = summary(pd.read_csv(path, sep=';', dtype=str, encoding='utf-8-sig').fillna(''), CLASSES[key])
        (D / f'{key}.json').write_text(json.dumps(out, ensure_ascii=False), encoding='utf-8')
        print(f'{key}: {out["items"]} items, {len(out["review"])} to review -> {D / (key + ".json")}')


if __name__ == '__main__':
    main(*sys.argv[1:])
