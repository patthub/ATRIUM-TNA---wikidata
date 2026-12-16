"""Offline test of backend/app.py: import, decisions, exports, HTTP API. Run from repo root: python tests/test_backend.py"""
import json, sys, tempfile, threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import app

with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    (d / 'magazines_evaluated.csv').write_text(
        'qid,elb_title,wd_label,classes,verdict,records,records_known,external_class,VIAF,ISSN,lang,record_ids\n'
        'Q955544,Panorama,Panorama,municipality of Brazil,wrong class: place,5824,True,lugar,,,cs,cz.1|cz.2\n'
        'Q416934,Akcent,Akcent,musical group,wrong class: organization,4102,True,grupo musical,,,pl,\n'
        'Q17541796,Venkov,Venkov,newspaper,ok,82854,True,,,,cs,\n', encoding='utf-8')
    (d / 'magazine_fix_candidates.csv').write_text(
        'qid,cand_qid,cand_label,cand_desc,lang_match,title_similarity\nQ416934,Q9143240,Akcent,Polish periodical,True,1.0\n')
    db = d / 'review.db'
    con = app.connect(db)
    assert app.import_dir(con, d) == 3
    assert [i['qid'] for i in app.issues(con)] == ['Q955544', 'Q416934'], 'ok rows are not issues; sorted by records'
    assert app.detail(con, 'Q416934')['candidates'][0]['cand_qid'] == 'Q9143240'

    for bad in [{'action': 'relink', 'new_qid': 'X1', 'reviewer': 'a'}, {'action': 'relink', 'new_qid': 'Q1'},
                {'action': 'create', 'title': 'A "B"', 'lang': 'pl', 'reviewer': 'a'}, {'action': 'create', 'title': 'A', 'reviewer': 'a'},
                {'action': 'delete', 'reviewer': 'a'}, {'action': 'create', 'title': 'A', 'lang': 'pl', 'issn': '12', 'reviewer': 'a'},
                {'action': 'create', 'title': 'A', 'lang': 'pl', 'reviewer': 'a', 'dup_check': 'none found'},         # no source
                {'action': 'create', 'title': 'A', 'lang': 'pl', 'reviewer': 'a', 'source_url': 'https://x.org'},   # no dup check
                {'action': 'create', 'title': 'A', 'lang': 'pl', 'reviewer': 'a', 'source_url': 'https://x.org',
                 'dup_check': 'none found', 'country': 'Poland'}]:
        try:
            app.decide(con, 'Q416934', bad); raise AssertionError(f'accepted {bad}')
        except ValueError:
            pass
    app.decide(con, 'Q416934', {'action': 'create', 'title': 'Akcent', 'lang': 'pl', 'reviewer': 'p', 'source_url': 'https://x.org',
                                'dup_check': 'none found'})
    app.decide(con, 'Q416934', {'action': 'relink', 'new_qid': 'Q9143240', 'reviewer': 'p', 'note': 'Lublin quarterly'})
    app.decide(con, 'Q955544', {'action': 'create', 'title': 'Panorama', 'lang': 'cs', 'issn': '1234-567X', 'viaf': '123',
                                'country': 'Q33946', 'inception': '1957', 'dup_check': 'none found',
                                'source_url': 'https://literarybibliography.eu/x', 'reviewer': 'a'})
    assert len(app.detail(con, 'Q416934')['decisions']) == 2, 'history kept'
    assert app.stats(con)['by_decision'] == {'create': 1, 'relink': 1}
    assert app.import_dir(con, d) == 3 and app.stats(con)['by_decision'] == {'create': 1, 'relink': 1}, 're-import keeps decisions'

    (d / 'decisions.csv').write_text('qid,action,new_qid,title,lang,issn,source_url,note,reviewer,created_at\n'
                                     'Q416934,keep,,,,,,TV source,b,2026-12-16T12:00:00\n'
                                     'Q416934,relink,Q9143240,,,,,,b,2026-12-16T12:05:00\n')
    assert app.import_decisions(con, d / 'decisions.csv') == 2 and app.import_decisions(con, d / 'decisions.csv') == 0
    assert len(app.detail(con, 'Q416934')['decisions']) == 4
    fixes = app.export_link_fixes(con).splitlines()
    assert fixes[1].startswith('Q955544,create,,Panorama,5824') and fixes[2].startswith('Q416934,relink,Q9143240,Akcent,4102')
    ref = '\tS854\t"https://literarybibliography.eu/x"\tS813\t+2026-12-16T00:00:00Z/11'
    assert app.export_quickstatements(con, today='2026-12-16').splitlines() == [
        'CREATE', 'LAST\tLcs\t"Panorama"', 'LAST\tLen\t"Panorama"', 'LAST\tDcs\t"časopis"', 'LAST\tDen\t"Czechoslovak periodical"',
        'LAST\tP31\tQ1002697' + ref, 'LAST\tP1476\tcs:"Panorama"' + ref, 'LAST\tP407\tQ9056' + ref, 'LAST\tP495\tQ33946' + ref,
        'LAST\tP571\t+1957-00-00T00:00:00Z/9' + ref, 'LAST\tP236\t"1234-567X"' + ref, 'LAST\tP214\t"123"' + ref]

    # duplicate check: ISSN/VIAF via haswbstatement, title via search_wikidata; network mocked
    from unittest import mock
    resp = mock.Mock(raise_for_status=lambda: None, json=lambda: {'query': {'search': [{'title': 'Q77'}]}})
    with mock.patch('requests.get', return_value=resp) as g, \
         mock.patch.object(app, 'search_wikidata', return_value=[{'qid': 'Q77', 'label': 'Panorama', 'description': ''},
                                                                 {'qid': 'Q88', 'label': 'Panorama', 'description': 'weekly'}]):
        dups = app.find_duplicates('Panorama', 'cs', issn='1234-567X')
    assert [(x['qid'], x['by']) for x in dups] == [('Q77', 'P236 1234-567X'), ('Q88', 'title')]
    assert g.call_args.kwargs['params']['srsearch'] == 'haswbstatement:P236=1234-567X'
    con.close()

    # HTTP round trip, search mocked (no Wikidata request)
    app.Handler.db = db
    app.Handler.search = staticmethod(lambda text, lang: [{'qid': 'Q1', 'label': text, 'description': lang}])
    app.Handler.duplicates = staticmethod(lambda title, lang, issn, viaf: [{'qid': 'Q2', 'by': f'{title}|{lang}|{issn}|{viaf}'}])
    srv = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{srv.server_address[1]}'
    get = lambda p: json.loads(urlopen(base + p).read())
    assert len(get('/api/issues')) == 2 and len(get('/api/issues?action=relink')) == 1 and get('/api/issues?q=Panorama')[0]['qid'] == 'Q955544'
    assert get('/api/duplicates?title=Panorama&lang=cs&issn=1234-567X') == [{'qid': 'Q2', 'by': 'Panorama|cs|1234-567X|'}]
    assert get('/api/issues/Q955544/search') == [{'qid': 'Q1', 'label': 'Panorama', 'description': 'cs'}]
    post = lambda qid, body: urlopen(Request(f'{base}/api/issues/{qid}/decision', json.dumps(body).encode(), method='POST'))
    assert post('Q955544', {'action': 'keep', 'reviewer': 'a'}).status == 201
    for qid, body, code in [('Q955544', {'action': 'relink', 'reviewer': 'a'}, 400), ('Q999', {'action': 'keep', 'reviewer': 'a'}, 404)]:
        try:
            post(qid, body); raise AssertionError('expected error')
        except HTTPError as e:
            assert e.code == code, (e.code, e.read())
    assert get('/api/stats')['by_decision'] == {'keep': 1, 'relink': 1}
    assert urlopen(base + '/api/export/quickstatements.txt').read() == b'', "'keep' replaced the create decision"
    srv.shutdown()
print('ok')
