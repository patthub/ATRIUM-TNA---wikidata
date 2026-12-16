"""Offline check of scripts/harvest_elb.py against a saved API response. Run: python tests/test_harvest.py"""
import json, sys, tempfile, csv
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
import harvest_elb as h

fx = json.loads((Path(__file__).parent / 'fixtures/api_extended_sample.json').read_text(encoding='utf-8'))
assert h.parse_best_label('Trojan, Josef|(1905-1965)|306139112|jk01140192|Q12026678') == {'viaf': '306139112', 'nkc': 'jk01140192', 'qid': 'Q12026678'}
assert h.parse_best_label('Suplement||')['qid'] == ''

ents = [e for d in fx['docs'] for e in h.entities(d)]
by = {e['elb_id']: e for e in ents}
assert by['persons:Q452371']['viaf_id'] == '84215934', 'VIAF taken from bestLabel when the viaf field is empty'
assert by['persons:e38d2eee']['qid'] == '' and by['persons:e38d2eee']['type'] == 'person'
assert by['magazines:Q96721958']['name'] == 'Konteksty' and by['magazines:Q96721958']['type'] == 'journal'
assert by['magazines:Q96721958']['viaf_id'] == '', 'magazine bestLabel holds label variants, not VIAF'
m = next(h.entities({'magazines': {'all': {'x': {'wikiQ': None, 'title': 'Teatr Lalek', 'bestLabel': 'Teatr Lalek||0239-667X'}}}}))
assert m['issn'] == '0239-667X' and m['viaf_id'] == ''

pages = [fx, {'docs': []}]
resp = mock.Mock(); resp.raise_for_status = lambda: None; resp.json = lambda: pages.pop(0)
with mock.patch.object(h.requests, 'get', return_value=resp), mock.patch.object(h.time, 'sleep'):
    seen = h.harvest({'lookfor': ''}, 1000)
assert seen['persons:Q890749']['records'] == 2 and seen['persons:Q890749']['record_ids'].count('|') == 1
with tempfile.TemporaryDirectory() as d:
    out = Path(d) / 'e.csv'
    assert h.merge_write(out, seen) == 6
    rows = list(csv.DictReader(out.open(encoding='utf-8')))
    assert {'elb_id', 'name', 'type', 'qid', 'record_ids'} <= set(rows[0])
    assert h.merge_write(out, seen) == 6  # same harvest again: record_ids are a set, counts must not double
    assert next(r for r in csv.DictReader(out.open(encoding='utf-8')) if r['elb_id'] == 'persons:Q890749')['records'] == '2'
print('ok')
