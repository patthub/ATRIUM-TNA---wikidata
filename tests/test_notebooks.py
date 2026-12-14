"""Runs all four notebooks offline with mocked Wikidata responses. Run from repo root: python tests/test_notebooks.py"""
import os, shutil, tempfile, time as _t
from pathlib import Path
import nbformat, pandas as pd
import matplotlib; matplotlib.use('Agg')

ROOT = Path(__file__).resolve().parents[1]

def mock_sparql(q):
    if 'rdfs:label ?l' in q: return pd.DataFrame({'p': ['P214'], 'l': ['VIAF ID']})
    if 'GROUP BY ?item ?redirect' in q:
        return pd.DataFrame([{'item': 'Q1', 'redirect': '', 'P31': 'x', 'P214': '111', 'P1207': 'n1'},
                             {'item': 'Q2', 'redirect': '', 'P31': 'x', 'P214': '111|222'},
                             {'item': 'Q3', 'redirect': 'Q30', 'P31': 'x', 'P214': '999'}])
    if '?item ?p ?v' in q:
        return pd.DataFrame([{'item': 'Q1', 'p': 'http://www.wikidata.org/prop/direct/P1207', 'v': 'n1'},
                             {'item': 'Q2', 'p': 'http://www.wikidata.org/prop/direct/P1207', 'v': 'nX'}])
    if 'classes' in q: return pd.DataFrame([{'item': 'Q9', 'classes': 'publisher'}])
    if 'wikibase:rank' in q:
        R = 'http://wikiba.se/ontology#'
        return pd.DataFrame([dict(item='Q1', prop='P569', st='s1', rank=R + 'NormalRank', val='1923', truthy='true'),
                             dict(item='Q1', prop='P569', st='s2', rank=R + 'NormalRank', val='1924', truthy='true'),
                             dict(item='Q2', prop='P569', st='s3', rank=R + 'PreferredRank', val='1911', truthy='true'),
                             dict(item='Q2', prop='P569', st='s4', rank=R + 'NormalRank', val='1910', truthy='false'),
                             dict(item='Q3', prop='P18', st='s5', rank=R + 'DeprecatedRank', val='x.jpg', truthy='false')])
    if 'has_pl' in q: return pd.DataFrame([dict(item='Q1', has_pl='true', has_en='false')])
    return pd.DataFrame()

def mock_api(**p):
    if p['action'] == 'wbcheckconstraints':
        return {'wbcheckconstraints': {'Q1': {'claims': {'P214': [{'mainsnak': {'results': [
            {'status': 'violation', 'constraint': {'typeLabel': 'single value'}}]}}]}}}}
    return {'search': [{'id': 'Q9', 'label': 'Wydawnictwo X', 'description': 'publisher'}]}

def run(nb_name):
    nb = nbformat.read(ROOT / 'notebooks' / nb_name, 4)
    g = {'display': lambda *a: None}
    for i, c in enumerate(c for c in nb.cells if c.cell_type == 'code'):
        exec(c.source, g)
        if i == 0:
            g['sparql'], g['api'] = mock_sparql, mock_api
            g['time'].sleep = lambda s: None
    return g

with tempfile.TemporaryDirectory() as d:
    os.chdir(d); (Path(d) / 'data').mkdir()
    (Path(d) / 'data/elb_entities.csv').write_text(
        'elb_id,name,type,qid,viaf_id,nukat_id,elb_url\n'
        'p1,"Szymborska, Wisława",person,Q1,111,n1,https://elb/p1\n'
        'p2,"Miłosz, Czesław",person,Q2,,n2,https://elb/p2\n'
        'p3,Duplikat,person,Q2,,,\n'
        'c1,Wydawnictwo X,corporate,,,n9,\n'
        'j1,Konteksty,journal,Q3,555,,\n'
        'pl1,Poznań,place,Q4,,,\n', encoding='utf-8')
    (Path(d) / 'data/matches_reviewed.csv').write_text('elb_id,cand_qid,accept\nc1,Q9,1\n')
    _sleep = _t.sleep
    g = run('01_baseline_ELB_Wikidata.ipynb')
    assert len(g['mism']) == 1 and g['mism'].iloc[0].qid == 'Q3', 'Konteksty-style mismatch found'
    assert g['dup_viaf'].P214.nunique() == 1 and len(g['redirects']) == 1 and len(g['deleted']) == 1
    g = run('02_matching_and_enrichment.ipynb')
    assert (Path(d) / 'data/quickstatements.txt').read_text().splitlines().count('Q9\tP1207\t"n9"') == 1
    g = run('03_how_ELB_reads_Wikidata.ipynb')
    assert {k: len(v) for k, v in g['cases'].items()} == dict.fromkeys(g['cases'], 1)
    _sleep(61)  # snapshot names are per-minute
    run('01_baseline_ELB_Wikidata.ipynb'); run('04_before_after.ipynb')
    os.chdir(ROOT)
print('ok: all notebooks')
