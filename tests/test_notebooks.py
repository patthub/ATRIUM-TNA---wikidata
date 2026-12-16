"""Runs all four notebooks offline with mocked Wikidata responses. Run from repo root: python tests/test_notebooks.py"""
import os, re, sys, shutil, tempfile, time as _t
from unittest import mock
from pathlib import Path
import nbformat, pandas as pd
import matplotlib; matplotlib.use('Agg')

ROOT = Path(__file__).resolve().parents[1]
_sleep = _t.sleep  # notebooks patch time.sleep; keep the real one

MAGS = {'Q10': ('Konteksty', 'Konteksty Społeczne', 'true', 'false'), 'Q20': ('Panorama', 'Panorama', 'false', 'true'),
        'Q30': ('Venkov', 'Venkov', 'true', 'false')}   # qid: catalogued title, Wikidata label, periodical, place

def mock_sparql(q):
    if 'AS ?periodical' in q:
        return pd.DataFrame([{'item': k, 'classes': 'x', 'n_p31': '1', 'periodical': v[2], 'human': 'false', 'place': v[3],
                              'organization': 'false'} for k, v in MAGS.items()])
    if 'AS ?Dialnet' in q: return pd.DataFrame([{'item': 'Q10', 'VIAF': '1|2', 'ISSN': '', 'Dialnet': ''}])
    if 'AS ?wd_labels' in q: return pd.DataFrame([{'item': k, 'wd_labels': v[1], 'wd_label': v[1]} for k, v in MAGS.items()])
    if 'AS ?cand_issn' in q:
        return pd.DataFrame([{'item': 'Q11', 'cand_issn': '', 'cand_lang': 'pl', 'cand_country': 'PL'}]) if 'wd:Q11' in q else pd.DataFrame()
    if 'wdt:P1793' in q: return pd.DataFrame({'p': ['P214', 'P7293'], 'fmt': [r'[1-9]\d+', r'98[0-9]{10}5606']})
    if 'VALUES (?p ?v)' in q:
        return pd.DataFrame([{'item': 'Q1', 'p': 'http://www.wikidata.org/prop/direct/P214', 'v': '111'}])
    if 'wdt:P31 wd:Q5' in q: return pd.DataFrame(columns=['item', 'cand_birth', 'cand_death'])  # no human candidates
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
    if p.get('search') == 'Konteksty': return {'search': [{'id': 'Q11', 'label': 'Konteksty', 'description': 'journal'}]}
    if p['action'] == 'wbcheckconstraints':
        return {'wbcheckconstraints': {'Q1': {'claims': {'P214': [{'mainsnak': {'results': [
            {'status': 'violation', 'constraint': {'typeLabel': 'single value'}}]}}]}}}}
    return {'search': [{'id': 'Q9', 'label': 'Wydawnictwo X', 'description': 'publisher'}]}

BN_HIT = {'kind': 'person', 'occupation': 'Pisarze', 'marc': {'fields': [
    {'100': {'subfields': [{'a': 'Nowak, Jan'}, {'d': '(1950- )'}]}}, {'009': '9812345678905606'},
    {'024': {'subfields': [{'a': 'http://viaf.org/viaf/444'}, {'2': 'viaf'}]}}, {'375': {'subfields': [{'a': '1'}]}}]}}

def mock_get_json(url, **p):
    if url.endswith('/api/biblio'):
        q = re.search(r'"(Q\d+)\|', p['useFacet']).group(1)
        return {'docs': [{'id': 'pl.pl1', 'relations': {'magazines': {'all': {q: {'title': MAGS[q][0]}}}}}]} if q in MAGS else {'docs': []}
    if 'data.bn.org.pl' in url:
        return {'authorities': [BN_HIT] if p['name'] == 'Nowak, Jan' else []}
    src = {'111': ['WKP|Q1', 'NKC|jo111'], '444': ['NKC|jo444'], '777': ['WKP|Q77']}.get(url.rsplit('/', 1)[-1])
    return {'ns1:VIAFCluster': {'ns1:sources': {'ns1:source': [{'content': c} for c in src]},
                                'ns1:birthDate': '1950-01-01', 'ns1:deathDate': '0'}} if src else None

def run(nb_name):
    nb = nbformat.read(ROOT / 'notebooks' / nb_name, 4)
    g = {'display': lambda *a: None}
    for i, c in enumerate(c for c in nb.cells if c.cell_type == 'code'):
        exec(c.source, g)
        if i == 0:
            g['sparql'], g['api'], g['get_json'] = mock_sparql, mock_api, mock_get_json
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
        'pl1,Poznań,place,Q4,,,\n'
        'p4,"Nowak, Jan",person,,,,\n'
        'p5,"Kowalski, Adam",person,,777,,\n'
        'p6,"Bez, Danych",person,,,,\n', encoding='utf-8')
    (Path(d) / 'data/matches_reviewed.csv').write_text('elb_id,cand_qid,accept\nc1,Q9,1\n')
    g = run('05_persons_to_wikidata.ipynb')
    st = dict(zip(g['p'].elb_id, g['p'].status))
    assert st == {'p1': 'linked, confirmed', 'p2': 'linked, unconfirmed', 'p3': 'linked, unconfirmed',
                  'p4': 'to create', 'p5': 'found by identifier', 'p6': 'insufficient data'}, st
    out = Path(d) / 'data/persons'
    qs = (out / 'qs_create.txt').read_text()
    assert qs.startswith('CREATE\nLAST\tLpl\t"Jan Nowak"') and 'LAST\tP7293\t"9812345678905606"\tS248\tQ54919' in qs
    assert 'LAST\tP569\t+1950-00-00T00:00:00Z/9' in qs and 'LAST\tP21\tQ6581097\tS248\tQ856423' in qs
    ref = '\tS813\t+' + g['TODAY'] + 'T00:00:00Z/11'   # mocked Wikidata has no P214/P691 on Q1, Q77
    assert (out / 'qs_add_ids.txt').read_text().splitlines() == [
        'Q1\tP214\t"111"\tS248\tQ54919\tS214\t"111"' + ref, 'Q1\tP691\t"jo111"\tS248\tQ54919\tS214\t"111"' + ref,
        'Q77\tP214\t"777"\tS248\tQ54919\tS214\t"777"' + ref]
    assert pd.read_csv(out / 'elb_writeback.csv', dtype=str)[['elb_id', 'qid']].values.tolist() == [['p5', 'Q77']]

    page = ''.join(f'<div class="result-box magazines-result " id="magazines_{k}"><h4><a><span lang="en">{v[1]}</span></a></h4>'
                   f'<a title="1.234 as source magazine">' for k, v in MAGS.items())
    pages = [page, '']
    resp = mock.Mock(raise_for_status=lambda: None)
    type(resp).text = mock.PropertyMock(side_effect=lambda: pages.pop(0))
    (Path(d) / 'data/revistas_mal_enlazadas.csv').write_text(
        '\ufeffQ actual;Nombre en Wikidata;Es en realidad;Registros en ELB (aprox.)\r\nQ20;Panorama;lugar;5800\r\nQ99;Gone;lugar;7\r\n',
        encoding='utf-8')
    (Path(d) / 'data/instances.csv').write_text('revista,revistaLabel,instancias\n'
        'http://www.wikidata.org/entity/Q30,Venkov,newspaper\nhttp://www.wikidata.org/entity/Q50,Q50,\n')
    with mock.patch('requests.get', return_value=resp):
        g = run('06_magazines_links.ipynb')
    assert dict(zip(g['mag'].qid, g['mag'].verdict)) == {'Q10': 'title differs', 'Q20': 'wrong class: place', 'Q30': 'ok',
                                                         'Q99': 'deleted or empty', 'Q50': 'deleted or empty'}
    assert g['mag'].records.tolist() == [1234] * 3 + [7, 0] and g['mag'].n_viaf.tolist() == [2, 0, 0, 0, 0]
    assert g['mag'].external_class.tolist() == ['', 'lugar', '', 'lugar', '']
    assert g['mag'].records_known.tolist() == [True] * 4 + [False] and g['mag'].title_checked.tolist() == [True] * 4 + [False]
    c = pd.read_csv(Path(d) / 'data/magazines/magazine_fix_candidates.csv', dtype=str)
    assert c[['qid', 'cand_qid', 'lang_match']].values.tolist() == [['Q10', 'Q11', 'True']]
    assert 'LAST\tLpl\t"Panorama"' in (Path(d) / 'data/magazines/qs_create_magazines.txt').read_text()

    sys.path.insert(0, str(ROOT / 'scripts')); import build_dashboard
    html = build_dashboard.build(Path(d) / 'data').read_text()
    assert '/*__DATA__*/' not in html and '"Nowak, Jan"' in html and '"Konteksty Społeczne"' in html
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
