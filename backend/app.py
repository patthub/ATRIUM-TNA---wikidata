"""Review backend for wrongly linked ELB entities: validation results in, reviewer decisions, exports out.

Times are UTC. Nothing is written to ELB or Wikidata. Exports are files for a human to apply: a link-fix table (old QID -> new QID)
and QuickStatements drafts for items to create.

    python backend/app.py import data/magazines      # load notebook 06 output (re-import keeps decisions)
    python backend/app.py import-decisions decisions.csv   # merge decisions saved in browsers (dashboard export)
    python backend/app.py serve [--port 8000]        # JSON API on 127.0.0.1, dashboard at /

API
    GET  /api/stats                         counts by verdict and by current decision
    GET  /api/issues?verdict=&action=&q=    entities whose verdict is not 'ok' (action=none: undecided)
    GET  /api/issues/{qid}                  entity, candidates, decision history
    POST /api/issues/{qid}/decision         {"action": "relink"|"create"|"keep", "new_qid", "title", "lang", "issn",
                                             "viaf", "country", "inception", "source_url", "dup_check", "note", "reviewer"}
                                            create needs source_url and dup_check (result of /api/duplicates)
    GET  /api/issues/{qid}/search?q=        read-only Wikidata search for periodicals (not called by import)
    GET  /api/duplicates?title=&lang=&issn=&viaf=   read-only check for existing items before 'create'
    GET  /api/export/link_fixes.csv         current relink/create decisions
    GET  /api/export/quickstatements.txt    CREATE blocks for current 'create' decisions

ponytail: no authentication; binds to 127.0.0.1. Put it behind a login before exposing it to a network.
"""
import csv, io, json, re, sqlite3, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

DB = Path('data/review.db')
DASHBOARD = Path('data/dashboard.html')
UA = {'User-Agent': 'ELB-Wikidata-TNA/0.1 (IBL PAN; contact: CHANGE-ME@ibl.waw.pl)'}
PERIODICAL = ['Q1002697', 'Q41298', 'Q11032', 'Q737498', 'Q5633421']
ACTIONS = {'relink', 'create', 'keep'}
QID = re.compile(r'Q[1-9]\d*')
LANG = re.compile(r'[a-z]{2,3}(-[a-z]+)?')
ISSN = re.compile(r'\d{4}-\d{3}[\dX]')
FIELDS = ['new_qid', 'title', 'lang', 'issn', 'viaf', 'country', 'inception', 'source_url', 'dup_check', 'note', 'reviewer']
# QuickStatements values for new periodicals: language of work (P407), description word per label language,
# country of origin (P495) with the English adjective for the English description
LANG_QID = {'pl': 'Q809', 'cs': 'Q9056', 'sk': 'Q9058', 'es': 'Q1321', 'ca': 'Q7026', 'eu': 'Q8752', 'gl': 'Q9307',
            'fi': 'Q1412', 'sv': 'Q9027', 'en': 'Q1860', 'de': 'Q188', 'fr': 'Q150', 'uk': 'Q8798', 'ru': 'Q7737'}
DESC = {'pl': 'czasopismo', 'cs': 'časopis', 'sk': 'časopis', 'es': 'revista', 'ca': 'revista', 'gl': 'revista',
        'eu': 'aldizkaria', 'fi': 'aikakauslehti', 'sv': 'tidskrift', 'de': 'Zeitschrift', 'fr': 'périodique',
        'uk': 'часопис', 'ru': 'журнал', 'en': 'periodical'}
COUNTRY = {'Q36': 'Polish', 'Q213': 'Czech', 'Q33946': 'Czechoslovak', 'Q214': 'Slovak', 'Q29': 'Spanish', 'Q33': 'Finnish',
           'Q34': 'Swedish', 'Q183': 'German', 'Q142': 'French', 'Q212': 'Ukrainian', 'Q159': 'Russian', 'Q145': 'British',
           'Q30': 'American', 'Q40': 'Austrian', 'Q28': 'Hungarian', 'Q37': 'Lithuanian', 'Q184': 'Belarusian'}

SCHEMA = '''
CREATE TABLE IF NOT EXISTS entity (
  qid TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT, wd_label TEXT, classes TEXT, verdict TEXT NOT NULL,
  records INTEGER, records_known INTEGER, external_class TEXT, viaf TEXT, issn TEXT, lang TEXT, record_id TEXT);
CREATE TABLE IF NOT EXISTS candidate (
  qid TEXT NOT NULL, cand_qid TEXT NOT NULL, label TEXT, description TEXT, lang_match INTEGER, similarity REAL,
  PRIMARY KEY (qid, cand_qid));
CREATE TABLE IF NOT EXISTS decision (
  id INTEGER PRIMARY KEY AUTOINCREMENT, qid TEXT NOT NULL REFERENCES entity(qid), action TEXT NOT NULL,
  new_qid TEXT, title TEXT, lang TEXT, issn TEXT, source_url TEXT, note TEXT, reviewer TEXT NOT NULL, created_at TEXT NOT NULL,
  viaf TEXT, country TEXT, inception TEXT, dup_check TEXT);
CREATE VIEW IF NOT EXISTS current_decision AS
  SELECT d.* FROM decision d WHERE d.id = (SELECT MAX(id) FROM decision WHERE qid = d.qid);
'''


def connect(path=None):
    con = sqlite3.connect(path or DB)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    have = {r[1] for r in con.execute('PRAGMA table_info(decision)')}
    for c in ['viaf', 'country', 'inception', 'dup_check']:      # databases created before these fields
        if c not in have:
            con.execute(f'ALTER TABLE decision ADD COLUMN {c} TEXT')
    return con


def import_dir(con, folder, kind='magazine'):
    """Load magazines_evaluated.csv (+ magazine_fix_candidates.csv). Entities and candidates are replaced; decisions stay."""
    folder = Path(folder)
    with (folder / 'magazines_evaluated.csv').open(encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    num = lambda v: int(float(v)) if v not in ('', None) else 0
    con.executemany('INSERT OR REPLACE INTO entity VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)', [(
        r['qid'], kind, r.get('elb_title', ''), r.get('wd_label', ''), r.get('classes', ''), r['verdict'],
        num(r.get('records')), int(r.get('records_known', 'True') != 'False'), r.get('external_class', ''),
        r.get('VIAF', ''), r.get('ISSN', ''), r.get('lang', ''), (r.get('record_ids') or '').split('|')[0]) for r in rows])
    cand_path = folder / 'magazine_fix_candidates.csv'
    if cand_path.exists():
        with cand_path.open(encoding='utf-8') as f:
            cands = list(csv.DictReader(f))
        con.execute('DELETE FROM candidate')
        con.executemany('INSERT OR REPLACE INTO candidate VALUES (?,?,?,?,?,?)', [(
            c['qid'], c['cand_qid'], c.get('cand_label', ''), c.get('cand_desc', ''), int(c.get('lang_match') == 'True'),
            float(c['title_similarity']) if c.get('title_similarity') else None) for c in cands])
    con.commit()
    return len(rows)


def validate(d):
    """Decision payload -> clean dict, or ValueError with a message for the reviewer."""
    a = d.get('action')
    if a not in ACTIONS:
        raise ValueError(f'action must be one of {sorted(ACTIONS)}')
    if not str(d.get('reviewer', '')).strip():
        raise ValueError('reviewer is required')
    out = {k: str(d.get(k) or '').strip() for k in FIELDS}
    out['action'] = a
    if a == 'relink' and not QID.fullmatch(out['new_qid']):
        raise ValueError('relink needs new_qid like Q123')
    if a == 'create':
        if not out['title'] or len(out['title']) > 400 or '"' in out['title'] or '\t' in out['title']:
            raise ValueError('create needs a title (no quotes or tabs, max 400 characters)')
        if not LANG.fullmatch(out['lang']):
            raise ValueError('create needs lang, an ISO code like pl, cs, es, fi')
        if not out['source_url']:
            raise ValueError('create needs source_url (reference for the new item)')
        if not out['dup_check']:
            raise ValueError('create needs a duplicate check (dup_check: "none found" or the QIDs reviewed)')
    if out['viaf'] and not re.fullmatch(r'[1-9]\d{0,21}', out['viaf']):
        raise ValueError('viaf must be the numeric VIAF id')
    if out['country'] and not QID.fullmatch(out['country']):
        raise ValueError('country must be a QID like Q36')
    if out['inception'] and not re.fullmatch(r'1[5-9]\d\d|20\d\d', out['inception']):
        raise ValueError('inception must be a year like 1957')
    if out['issn'] and not ISSN.fullmatch(out['issn']):
        raise ValueError('issn must look like 1234-567X')
    if out['source_url'] and not re.fullmatch(r'https?://[^\s"]+', out['source_url']):
        raise ValueError('source_url must be an http(s) URL')
    if a != 'relink':
        out['new_qid'] = ''
    return out


def insert_decision(con, qid, d, ts):
    cols = ['qid', 'action', *FIELDS, 'created_at']
    con.execute(f'INSERT INTO decision ({", ".join(cols)}) VALUES ({", ".join("?" * len(cols))})',
                [qid, d['action'], *(d[k] for k in FIELDS), ts])


def import_decisions(con, path):
    """Append decisions exported by the dashboard (decisions.csv). Rows already present (same qid, action, reviewer,
    created_at) are skipped, so the same file can be imported twice."""
    n = 0
    with Path(path).open(encoding='utf-8') as f:
        for r in csv.DictReader(f):
            d = validate(r)
            ts = r.get('created_at') or time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime())
            if not con.execute('SELECT 1 FROM entity WHERE qid = ?', (r['qid'],)).fetchone():
                raise LookupError(r['qid'])
            if con.execute('SELECT 1 FROM decision WHERE qid=? AND action=? AND reviewer=? AND created_at=?',
                           (r['qid'], d['action'], d['reviewer'], ts)).fetchone():
                continue
            insert_decision(con, r['qid'], d, ts)
            n += 1
    con.commit()
    return n


def decide(con, qid, payload):
    if not con.execute('SELECT 1 FROM entity WHERE qid = ?', (qid,)).fetchone():
        raise LookupError(qid)
    d = validate(payload)
    insert_decision(con, qid, d, time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime()))
    con.commit()
    return d


def issues(con, verdict='', action='', q=''):
    sql = ('SELECT e.*, c.action, c.new_qid, c.reviewer, c.created_at AS decided_at, '
           '(SELECT COUNT(*) FROM candidate WHERE qid = e.qid) AS candidates '
           "FROM entity e LEFT JOIN current_decision c USING (qid) WHERE e.verdict != 'ok'")
    args = []
    if verdict:
        sql += ' AND e.verdict = ?'; args.append(verdict)
    if action == 'none':
        sql += ' AND c.action IS NULL'
    elif action:
        sql += ' AND c.action = ?'; args.append(action)
    if q:
        sql += ' AND (e.title LIKE ? OR e.wd_label LIKE ? OR e.qid = ?)'; args += [f'%{q}%', f'%{q}%', q]
    return [dict(r) for r in con.execute(sql + ' ORDER BY e.records DESC, e.qid', args)]


def detail(con, qid):
    e = con.execute('SELECT * FROM entity WHERE qid = ?', (qid,)).fetchone()
    if not e:
        raise LookupError(qid)
    return {'entity': dict(e),
            'candidates': [dict(r) for r in con.execute(
                'SELECT * FROM candidate WHERE qid = ? ORDER BY lang_match DESC, similarity DESC', (qid,))],
            'decisions': [dict(r) for r in con.execute('SELECT * FROM decision WHERE qid = ? ORDER BY id DESC', (qid,))]}


def stats(con):
    q = lambda sql: {r[0] or 'undecided': r[1] for r in con.execute(sql)}
    return {'by_verdict': q('SELECT verdict, COUNT(*) FROM entity GROUP BY verdict'),
            'by_decision': q("SELECT c.action, COUNT(*) FROM entity e LEFT JOIN current_decision c USING (qid) "
                             "WHERE e.verdict != 'ok' GROUP BY c.action")}


def export_link_fixes(con):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(['qid', 'action', 'new_qid', 'title', 'records', 'reviewer', 'decided_at', 'note'])
    for r in con.execute("SELECT c.*, e.records, e.title AS elb_title FROM current_decision c JOIN entity e USING (qid) "
                         "WHERE c.action IN ('relink', 'create') ORDER BY e.records DESC"):
        w.writerow([r['qid'], r['action'], r['new_qid'], r['title'] or r['elb_title'], r['records'], r['reviewer'],
                    r['created_at'], r['note']])
    return out.getvalue()


def quickstatements(d, today):
    """One CREATE block for a 'create' decision (dict with the FIELDS). Every statement carries the reference."""
    lang, title = d['lang'], d['title']
    ref = f'\tS854\t"{d["source_url"]}"\tS813\t+{today}T00:00:00Z/11'
    adj = COUNTRY.get(d['country'], '')
    out = ['CREATE', f'LAST\tL{lang}\t"{title}"']
    if lang != 'en':
        out.append(f'LAST\tLen\t"{title}"')
    if lang in DESC and lang != 'en':
        out.append(f'LAST\tD{lang}\t"{DESC[lang]}"')
    out.append(f'LAST\tDen\t"{(adj + " periodical") if adj else "periodical"}"')
    out += [f'LAST\tP31\tQ1002697{ref}', f'LAST\tP1476\t{lang}:"{title}"{ref}']
    if lang in LANG_QID:
        out.append(f'LAST\tP407\t{LANG_QID[lang]}{ref}')
    if d['country']:
        out.append(f'LAST\tP495\t{d["country"]}{ref}')
    if d['inception']:
        out.append(f'LAST\tP571\t+{d["inception"]}-00-00T00:00:00Z/9{ref}')
    if d['issn']:
        out.append(f'LAST\tP236\t"{d["issn"]}"{ref}')
    if d['viaf']:
        out.append(f'LAST\tP214\t"{d["viaf"]}"{ref}')
    return out


def export_quickstatements(con, today=None):
    """CREATE blocks for current 'create' decisions. Draft only: review, then run with QuickStatements."""
    today = today or time.strftime('%Y-%m-%d')
    lines = []
    for r in con.execute("SELECT * FROM current_decision WHERE action = 'create' ORDER BY qid"):
        lines += quickstatements({k: r[k] or '' for k in FIELDS}, today)
    return '\n'.join(lines) + ('\n' if lines else '')


def find_duplicates(title, lang='en', issn='', viaf=''):
    """Read-only: existing items with the ISSN or VIAF id, and periodicals with the title. [{qid, label, description, by}]"""
    import requests
    found = {}
    for prop, val in [('P236', issn), ('P214', viaf)]:
        if val:
            r = requests.get('https://www.wikidata.org/w/api.php', headers=UA, timeout=60, params={
                'action': 'query', 'list': 'search', 'srsearch': f'haswbstatement:{prop}={val}', 'format': 'json'})
            r.raise_for_status()
            for h in r.json().get('query', {}).get('search', []):
                found.setdefault(h['title'], {'qid': h['title'], 'label': '', 'description': '', 'by': f'{prop} {val}'})
    for h in search_wikidata(title, lang) if title else []:
        found.setdefault(h['qid'], {**h, 'by': 'title'})
    return list(found.values())


def search_wikidata(text, lang='en', limit=7):
    """Read-only: wbsearchentities, then keep periodicals (P31/P279*). Returns [{qid, label, description}]."""
    import requests
    r = requests.get('https://www.wikidata.org/w/api.php', headers=UA, timeout=60, params={
        'action': 'wbsearchentities', 'search': text, 'language': lang, 'uselang': 'en', 'type': 'item',
        'limit': limit, 'format': 'json'})
    r.raise_for_status()
    hits = {h['id']: h for h in r.json().get('search', [])}
    if not hits:
        return []
    q = (f"SELECT ?item WHERE {{ VALUES ?item {{ {' '.join('wd:' + x for x in hits)} }} "
         f"FILTER EXISTS {{ VALUES ?k {{ {' '.join('wd:' + k for k in PERIODICAL)} }} ?item wdt:P31/wdt:P279* ?k }} }}")
    r = requests.get('https://query.wikidata.org/sparql', params={'query': q, 'format': 'json'}, headers=UA, timeout=120)
    r.raise_for_status()
    ok = {b['item']['value'].rsplit('/', 1)[-1] for b in r.json()['results']['bindings']}
    return [{'qid': k, 'label': h.get('label', ''), 'description': h.get('description', '')} for k, h in hits.items() if k in ok]


class Handler(BaseHTTPRequestHandler):
    db = None          # set by serve()
    search = staticmethod(search_wikidata)
    duplicates = staticmethod(find_duplicates)

    def send(self, code, body, ctype='application/json; charset=utf-8'):
        data = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)).encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def route(self, method):
        u = urlparse(self.path)
        args = {k: v[0] for k, v in parse_qs(u.query).items()}
        parts = [p for p in u.path.split('/') if p]
        con = connect(self.db)
        try:
            if method == 'GET' and not parts:
                return self.send(200, DASHBOARD.read_bytes(), 'text/html; charset=utf-8') if DASHBOARD.exists() \
                    else self.send(404, {'error': 'no dashboard built'})
            if parts[:1] != ['api']:
                return self.send(404, {'error': 'not found'})
            p = parts[1:]
            if method == 'GET' and p == ['stats']:
                return self.send(200, stats(con))
            if method == 'GET' and p == ['issues']:
                return self.send(200, issues(con, args.get('verdict', ''), args.get('action', ''), args.get('q', '')))
            if len(p) >= 2 and p[0] == 'issues' and QID.fullmatch(p[1]):
                if method == 'GET' and len(p) == 2:
                    return self.send(200, detail(con, p[1]))
                if method == 'POST' and p[2:] == ['decision']:
                    n = int(self.headers.get('Content-Length') or 0)
                    if n > 100_000:
                        return self.send(413, {'error': 'payload too large'})
                    return self.send(201, decide(con, p[1], json.loads(self.rfile.read(n) or b'{}')))
                if method == 'GET' and p[2:] == ['search']:
                    e = detail(con, p[1])['entity']
                    text = args.get('q') or e['title'] or e['wd_label']
                    return self.send(200, self.search(text, args.get('lang') or (e['lang'] if e['lang'] not in ('', 'mul') else 'en')))
            if method == 'GET' and p == ['duplicates']:
                return self.send(200, self.duplicates(args.get('title', ''), args.get('lang') or 'en', args.get('issn', ''), args.get('viaf', '')))
            if method == 'GET' and p == ['export', 'link_fixes.csv']:
                return self.send(200, export_link_fixes(con), 'text/csv; charset=utf-8')
            if method == 'GET' and p == ['export', 'quickstatements.txt']:
                return self.send(200, export_quickstatements(con), 'text/plain; charset=utf-8')
            return self.send(404, {'error': 'not found'})
        except LookupError as e:
            return self.send(404, {'error': f'unknown QID {e}'})
        except (ValueError, json.JSONDecodeError) as e:
            return self.send(400, {'error': str(e)})
        finally:
            con.close()

    def do_GET(self):
        self.route('GET')

    def do_POST(self):
        self.route('POST')


def serve(port=8000, db=None):
    Handler.db = db or DB
    srv = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    print(f'http://127.0.0.1:{port}/  (API under /api)')
    srv.serve_forever()


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    if cmd == 'import':
        with connect() as con:
            print(import_dir(con, sys.argv[2] if len(sys.argv) > 2 else 'data/magazines'), 'entities imported into', DB)
    elif cmd == 'import-decisions':
        with connect() as con:
            print(import_decisions(con, sys.argv[2]), 'decisions added to', DB)
    elif cmd == 'serve':
        serve(int(sys.argv[sys.argv.index('--port') + 1]) if '--port' in sys.argv else 8000)
    else:
        print(__doc__)
