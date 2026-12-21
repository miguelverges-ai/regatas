#!/usr/bin/env python3
"""Lee el inventario de regatas de la hoja de Google, descarga los resultados de
cada URL (web de la Federación Balear de Vela / Sailti) y genera:

  r/<regata>.html    una página de descartes por regata y flota (plantilla tools/assets)
  index.html         la lista para elegir regata
  data/regatas.json  el estado de la última lectura

Hoja: columna A = nombre de la regata; B, C y D = hasta 3 URLs de resultados.
Si hay varias URLs se suman todas las pruebas en un único ranking.

Uso: python3 tools/update.py            (lee la hoja y las webs)
     python3 tools/update.py --offline  (solo regenera las páginas desde data/cache)
"""
import csv, datetime, html, io, json, os, re, subprocess, sys, tempfile, time, unicodedata
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = json.load(open(os.path.join(ROOT, 'config.json'), encoding='utf8'))
BUILD = os.path.join(ROOT, 'tools', 'scripts', 'build.py')
UA = 'Mozilla/5.0 (compatible; regatas-descartes/1.0; +https://github.com/miguelverges-ai/regatas)'
BASE = 'https://www.federacionbalearvela.org'
PENAL = {'DNC', 'DNS', 'DNF', 'RET', 'UFD', 'BFD', 'DSQ', 'OCS', 'DNE', 'DGM', 'NSC', 'RAF', 'TLE'}
NOW = datetime.datetime.now(ZoneInfo('Europe/Madrid'))
OFFLINE = '--offline' in sys.argv
CACHE = os.path.join(ROOT, 'data', 'cache')


# ---------- descarga ----------
def get(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept-Language': 'es'})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode('utf-8', 'replace')
        except Exception as e:  # noqa
            last = e
            time.sleep(3 * (i + 1))
    raise RuntimeError('No se pudo leer %s (%s)' % (url, last))


def read_sheet():
    url = 'https://docs.google.com/spreadsheets/d/%s/export?format=csv&gid=0' % CFG['sheet_id']
    try:
        txt = get(url, tries=1)
    except RuntimeError as e:
        if '401' in str(e) or '403' in str(e):
            raise RuntimeError('La hoja no es pública: en Google Sheets, Compartir > Acceso general > "Cualquier persona con el enlace" > Lector.')
        raise
    if txt.lstrip().startswith('<'):
        raise RuntimeError('La hoja no es pública: en Google Sheets, Compartir > "Cualquier persona con el enlace" > Lector.')
    out = []
    for i, row in enumerate(csv.reader(io.StringIO(txt))):
        if i == 0 or not row or not row[0].strip():
            continue
        urls = [u.strip() for u in row[1:4] if u.strip().startswith('http')]
        if urls:
            out.append({'name': re.sub(r'\s+', ' ', row[0]).strip(), 'urls': urls})
    return out


# ---------- lectura de una web de resultados ----------
def text(s):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', s))).strip()


def fleet_label(code):
    return ' '.join(w.upper() if len(w) == 1 else w.capitalize() for w in code.split('-'))


def read_event(url):
    if 'cyberaltura.org' in url:
        return read_cyberaltura(url)
    page = get(url)
    ifr = re.search(r'<iframe[^>]+src="([^"]*cyberaltura\.org[^"]*)"', page)
    if ifr:  # webs de club que incrustan la clasificación de cyberaltura (p. ej. Trofeo Ciutat de Palma)
        return read_cyberaltura(html.unescape(ifr.group(1)), url)
    title = text((re.search(r'<h1[^>]*>([\s\S]*?)</h1>', page) or [None, ''])[1])
    title = re.sub(r'^Events?\s+', '', title)
    plain = html.unescape(re.sub(r'<[^>]+>', ' ', page))
    upd = re.search(r'[ÚU]ltima actualizaci[oó]n:?\s*([\d/]+\s+[\d:]+)', plain, re.I)
    classes = {m.group(1): m.group(3) for m in re.finditer(r'id="mnResults(\d+)_(\d+)"[^>]*>\s*<div class="ico-sailclass ([\w-]+)', page)}
    pairs = re.findall(r"#mnResults(\d+)_\d+'\)\.click\(function \(\) \{[\s\S]*?url: '([^']*resultsajax[^']*)'", page)
    if not pairs:  # sin pestañas: una sola flota
        pairs = [('', u) for u in dict.fromkeys(re.findall(r"url: '([^']*resultsajax[^']*)'", page))]
    if not pairs:
        raise RuntimeError('No encuentro la tabla de resultados en %s' % url)
    fleets = []
    for cid, ajax in pairs:
        part = get(urllib.parse.urljoin(url, html.unescape(ajax)))  # mismo servidor que la página (Federación, RCNGC...)
        if not upd:
            upd = re.search(r'[ÚU]ltima actualizaci[oó]n:?\s*([\d/]+\s+[\d:]+)', html.unescape(re.sub(r'<[^>]+>', ' ', part)), re.I)
        f = parse_table(part)
        if not f['rows']:
            continue
        f['label'] = fleet_label(classes[cid]) if cid in classes else ('Optimist' if 'optimist' in (url + title).lower() else 'General')
        pdf = re.search(r'https://scoring\.sailti\.com[^"\']+', part)
        f['pdf'] = pdf.group(0) if pdf else ''
        fleets.append(f)
    return {'url': url, 'title': title, 'updated': upd.group(1) if upd else '', 'fleets': fleets}


FINAL_FLEETS = {'ORO', 'PLATA', 'BRONCE', 'ESMERALDA', 'GOLD', 'SILVER', 'BRONZE', 'EMERALD', 'DIAMANTE', 'DIAMOND'}


def read_cyberaltura(url, shown_url=None):
    url = re.sub(r'([?&])ln=\w+', r'\1ln=sp', url) if 'ln=' in url else url + ('&' if '?' in url else '?') + 'ln=sp'
    page = get(url)
    plain = text(page)
    title = re.search(r'\d{2}-\d{2}-\d{4} al \d{2}-\d{2}-\d{4}\s+(.+?)\s+(Finalizado|En curso|Provisional|Clasificaci)', plain)
    upd = re.search(r'Publicado el ([\d/]+) a las ([\d:]+)', plain)
    label = 'Optimist'
    opts = [text(o) for o in re.findall(r'''<option value=['"][A-Z0-9 _-]+['"][^>]*>([^<]+)</option>''', page)]
    if opts:
        label = opts[0].title()
    table = re.search(r'<table\b[\s\S]*?</table>', page)
    if not table:
        raise RuntimeError('No encuentro la tabla de resultados en %s' % url)
    t = table.group(0)
    head = [text(h).upper() for h in re.findall(r'<th\b[^>]*>([\s\S]*?)</th>', t)]
    ix = lambda name: next((i for i, h in enumerate(head) if h.startswith(name)), None)
    i_boat, i_club, i_cat, i_tot, i_net = ix('BARCO'), ix('CLUB'), ix('DIVISI'), ix('TOTAL'), ix('NETO')
    if i_tot is None:
        raise RuntimeError('La tabla de %s no tiene columna Total' % url)
    first = (ix('DIVISI') if ix('DIVISI') is not None else ix('CLUB')) + 1
    race_names = head[first:i_tot]
    rows, gnames = [], {}
    body = t.split('<tbody', 1)[-1]
    for tr in re.split(r'<tr\b[^>]*>', body)[1:]:
        tds = re.findall(r'<td\b([^>]*)>([\s\S]*?)</td>', tr)
        if len(tds) < len(head):
            continue
        g = re.search(r'''gr-dot['"]\s+data-g=['"](\d+)['"]\s+title=['"]([^'"]*)['"]''', tds[0][1])
        sail = re.search(r'''data-ord=['"]([^'"]*)['"]\s+data-patron=(?:'([^']*)'|"([^"]*)")''', tr)
        races, codes, struck = [], {}, []
        for k, (attr, cell) in enumerate(tds[first:i_tot]):
            v = text(re.sub(r'<span[^>]*sc-gp[^>]*></span>', '', cell))
            m = re.match(r'^\(?(\d+(?:[.,]\d+)?)\)?\s*([A-Z]{2,4})?', v)
            struck.append('descartada' in attr)
            if m:
                n = m.group(1).replace(',', '.')
                races.append(float(n) if '.' in n else int(n))
                if m.group(2):
                    codes[str(k)] = m.group(2)
            else:  # su flota no corrió esa prueba
                races.append(0)
                codes[str(k)] = '–'
        def num(c):  # None si la casilla no trae un número (p. ej. '***' mientras publican)
            m = re.search(r'\d+(?:\.\d+)?', text(c).replace(',', '.'))
            return (float(m.group(0)) if '.' in m.group(0) else int(m.group(0))) if m else None
        gi, gn = (int(g.group(1)), html.unescape(g.group(2))) if g else (0, '')
        if norm_txt(gn) not in FINAL_FLEETS:  # colores de la fase clasificatoria: no ordenan el ranking
            gi, gn = 0, ''
        if gi:
            gnames[gi] = gn
        rows.append({
            'sail': html.unescape(sail.group(1)) if sail else '',
            'name': html.unescape(sail.group(2) or sail.group(3) or '') if sail else '',
            'team': text(tds[i_boat][1]) if i_boat is not None else '',
            'club': text(tds[i_club][1]) if i_club is not None else '',
            'cat': norm_cat(text(tds[i_cat][1])) if i_cat is not None else '',
            'races': races, 'codes': codes, 'struck': struck,
            'total': num(tds[i_tot][1]), 'net': num(tds[i_net if i_net is not None else i_tot][1]), 'group': gi, 'group_name': gn,
        })
        r = rows[-1]
        if r['total'] is None:
            r['total'] = sum(r['races'])
        if r['net'] is None:
            r['net'] = sum(v for v, st in zip(r['races'], r['struck']) if not st)
    fleet = {'rows': rows, 'race_names': race_names, 'label': label, 'pdf': ''}
    return {'url': shown_url or url, 'title': title.group(1) if title else label,
            'updated': (upd.group(1) + ' ' + upd.group(2)) if upd else '', 'fleets': [fleet] if rows else []}


def surname_first(n):
    t = n.split()
    for i in range(len(t)):
        rest = t[i:]
        if all(re.sub(r'[^\w]', '', w).isupper() for w in rest) and i > 0:
            return ' '.join(rest) + ', ' + ' '.join(t[:i])
    return n


def norm_cat(c):
    """Unifica nombres de categoría según config.json (p. ej. u15M -> Sub16M)."""
    c = c.replace(' ', '').replace('-', '')
    m = re.match(r'^(.*?)([MWF]?)$', c)
    base, g = m.group(1), m.group(2).replace('F', 'W')  # F (femenino) = W
    base = re.sub(r'^SUB', 'Sub', base)
    base = re.sub(r'^U(?=\d)', 'u', base)          # U16 -> u16 -> Sub16 (alias)
    if re.fullmatch(r'\d*', base):                  # '189' u otro número suelto: error de la web, sin categoría
        return ''
    return CFG.get('cat_alias', {}).get(base, base) + g


SAILTI_FLEETS = {'GOLD': (1, 'Oro'), 'SILVER': (2, 'Plata'), 'BRONZE': (3, 'Bronce'), 'EMERALD': (4, 'Esmeralda'),
                 'ORO': (1, 'Oro'), 'PLATA': (2, 'Plata'), 'BRONCE': (3, 'Bronce'), 'ESMERALDA': (4, 'Esmeralda')}


def parse_table(part):
    # Las filas de la web no cierran </tr>: se corta cada fila donde empieza la siguiente
    body = re.split(r'</table>', part, 1)[0]
    trs = [re.split(r'</tr>|</tbody>|</thead>', c, 1)[0] for c in re.split(r'<tr\b[^>]*>', body)[1:]]
    head, rows = None, []
    for tr in trs:
        if head is None and '<th' in tr:
            head = [text(h).upper() for h in re.findall(r'<th\b[^>]*>([\s\S]*?)</th>', tr)]
            continue
        if 'class="position"' not in tr or head is None:
            continue
        tds = re.findall(r'<td\b[^>]*>([\s\S]*?)</td>', tr)
        col = lambda name: next((i for i, h in enumerate(head) if h.startswith(name)), None)
        i_sail, i_team, i_crew, i_club, i_cat = col('VELA'), col('SPONSOR'), col('TRIPULANTES'), col('CLUB'), col('CAT')
        # 'NET points' / 'TOTAL points' (Federación) o 'Puntos netos' / 'Total de puntos' (otros clubes)
        i_net = next((i for i, h in enumerate(head) if re.search(r'\bNET', h) and 'TOTAL' not in h), None)
        i_tot = next((i for i, h in enumerate(head) if 'TOTAL' in h), None)
        first = max(i for i in (i_net, i_tot) if i is not None) + 1
        races, codes, struck, colors = [], {}, [], []
        for k, td in enumerate(tds[first:len(head)]):
            colors.append((re.search(r'punt_([A-Za-z]+)', td) or [None, ''])[1])
            vis = text(re.sub(r'<span[^>]*display:\s*none[^>]*>[\s\S]*?</span>', '', td))
            # Formas posibles: '3', '10 RDG', 'DNC', tachado (Federación) o entre paréntesis: '(10)', '(97) DNC', '(97 DNC)'
            paren = vis.startswith('(') and ')' in vis
            struck.append('line-through' in td or paren)
            v = vis.replace('(', ' ').replace(')', ' ').replace(',', '.').split()
            nums = [x for x in v if re.fullmatch(r'\d+(\.\d+)?', x)]
            code = next((x for x in v if re.fullmatch(r'[A-Z]{2,4}', x)), '')
            if nums:
                races.append(float(nums[0]) if '.' in nums[0] else int(nums[0]))
                if code:
                    codes[str(k)] = code
            else:  # solo código: los puntos se deducen del total
                races.append(None)
                codes[str(k)] = code or 'DNC'
        def num(i):  # None si la casilla no existe o no trae un número
            m_ = re.search(r'\d+(?:\.\d+)?', text(tds[i]).replace(',', '.')) if i is not None and i < len(tds) else None
            return (float(m_.group(0)) if '.' in m_.group(0) else int(m_.group(0))) if m_ else None
        rows.append({
            'sail': text(tds[i_sail]) if i_sail is not None else '',
            'team': text(tds[i_team]) if i_team is not None else '',
            'name': surname_first(text(tds[i_crew])) if i_crew is not None else '',
            'pid': (re.search(r'ficharegatista/[^/"\']*/(\d+)', tds[i_crew]) or [None, ''])[1] if i_crew is not None else '',
            'club': text(tds[i_club]) if i_club is not None else '',
            'cat': norm_cat(text(tds[i_cat])) if i_cat is not None else '',
            'races': races, 'codes': codes, 'struck': struck,
            'net': num(i_net), 'total': num(i_tot),
        })
        # Flota de la final (Gold/Silver...): el color de la última prueba. Ordena el ranking antes que los puntos.
        fin = next((c for c in reversed(colors) if c.upper() in SAILTI_FLEETS), '')
        if fin:
            rows[-1]['group'], rows[-1]['group_name'] = SAILTI_FLEETS[fin.upper()]
    n = len(rows)
    for r in rows:
        fill_codes(r, n)
        if r['total'] is None:
            r['total'] = sum(r['races'])
        if r['net'] is None:
            r['net'] = sum(v for v, st in zip(r['races'], r['struck']) if not st)
    return {'rows': rows, 'race_names': head[len(head) - len(rows[0]['races']):] if rows else []}


def fill_codes(r, n):
    unk = [i for i, v in enumerate(r['races']) if v is None]
    if not unk:
        return
    known = sum(v for v in r['races'] if v is not None)
    rest = (r['total'] if r['total'] is not None else known + (n + 1) * len(unk)) - known
    pen = [i for i in unk if r['codes'].get(str(i)) in PENAL]
    oth = [i for i in unk if i not in pen]
    if len(unk) == 1:
        r['races'][unk[0]] = rest
    elif not oth or not pen:
        for i in unk:
            r['races'][i] = rest / len(unk)
    else:
        for i in pen:
            r['races'][i] = n + 1
        left = rest - (n + 1) * len(pen)
        for i in oth:
            r['races'][i] = left / len(oth)
    r['races'] = [int(v) if float(v).is_integer() else round(v, 2) for v in r['races']]
    # La web redondea totales con decimales (p. ej. DNC = 58,5): se usa el valor exacto
    tot = sum(r['races'])
    net = sum(v for v, s in zip(r['races'], r['struck']) if not s)
    for k, v in (('total', tot), ('net', net)):
        if r[k] is not None and abs(r[k] - v) < 1:
            r[k] = int(v) if float(v).is_integer() else round(v, 2)


# ---------- combinación y clasificación ----------
NOEXC = {'DNE', 'DGM'}  # no se pueden descartar


def fixed(codes):
    return {int(k) for k, v in (codes or {}).items() if v in NOEXC}


def worst(races, d, fx=()):
    return set(sorted((i for i in range(len(races)) if i not in fx), key=lambda i: (-races[i], i))[:d])


def rank_key(races, d, fx=(), group=0):
    drop = worst(races, d, fx)
    kept = sorted(v for i, v in enumerate(races) if i not in drop)
    return (group, sum(kept), kept, races[-1])


def sail_key(s):
    return re.sub(r'\s+', '', s).upper()


def norm_txt(s):
    s = unicodedata.normalize('NFD', s or '').encode('ascii', 'ignore').decode().upper()
    return re.sub(r'[^A-Z0-9 ]+', ' ', s).strip()


def split_name(n):
    """'OSHA PEREZ, Mary-Anne' -> (['OSHA', 'PEREZ'], ['MARY', 'ANNE'])"""
    sur, _, giv = n.partition(',')
    return norm_txt(sur).split(), norm_txt(giv).split()


def same_name(a, b):
    """Mismo nombre de pila y apellidos compatibles: 'OSHA' encaja con 'OSHA PEREZ'."""
    sa, ga = split_name(a)
    sb, gb = split_name(b)
    if not sa or not sb:
        return norm_txt(a) == norm_txt(b)
    if ga != gb or sa[0] != sb[0]:
        return False
    short, long_ = (sa, sb) if len(sa) <= len(sb) else (sb, sa)
    return long_[:len(short)] == short


def match_person(r, info, fid):
    """Busca a la misma persona entre las ya vistas en otras regatas:
    1) misma ficha de regatista de la Federación; 2) nombre compatible (y, si hay
    varios, el mismo club); 3) misma vela con nombre compatible."""
    free = {k: v for k, v in info.items() if fid not in v['seen']}
    if r.get('pid'):  # dos fichas distintas de la Federación son dos personas, aunque el nombre encaje
        free = {k: v for k, v in free.items() if not v['pids'] or r['pid'] in v['pids']}
    if r.get('pid'):
        hit = [k for k, v in free.items() if r['pid'] in v['pids']]
        if hit:
            return hit[0]
    hit = [k for k, v in free.items() if any(same_name(r['name'], n) for n in v['names'])]
    if len(hit) > 1:
        hit = [k for k in hit if norm_txt(r['club']) in info[k]['clubs']] or hit[:0]
    if len(hit) == 1:
        return hit[0]
    sk = sail_key(r['sail'])
    hit = [k for k, v in free.items() if sk and sk in v['sails'] and any(same_name(r['name'], n) or not split_name(n)[0] for n in v['names'])]
    return hit[0] if len(hit) == 1 else None


def possible_duplicates(rows):
    """Avisa de regatistas que parecen la misma persona en un mismo ranking."""
    out = []
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            a, b = rows[i], rows[j]
            if (a.get('pid') and a.get('pid') == b.get('pid')) or same_name(a['name'], b['name']):
                out.append('%s (%s) / %s (%s)' % (a['name'], a['sail'], b['name'], b['sail']))
    return out


def combine(events, label):
    """Suma las pruebas de varias regatas (misma flota). Quien falta en una regata
    recibe DNC = inscritos de esa regata + 1 en cada prueba."""
    parts = []
    for ev in events:
        f = next((x for x in ev['fleets'] if x['label'] == label), None)
        if f:
            parts.append((ev, f))
    people, order, info = {}, [], {}
    for ev, f in parts:
        for r in f['rows']:
            k = match_person(r, info, id(f))
            if k is None:
                k = len(order)
                people[k] = {}
                order.append(k)
                info[k] = {'pids': set(), 'sails': set(), 'names': [], 'clubs': set(), 'seen': set()}
            people[k][id(f)] = r
            i = info[k]
            if r.get('pid'):
                i['pids'].add(r['pid'])
            i['sails'].add(sail_key(r['sail']))
            i['names'].append(r['name'])
            i['clubs'].add(norm_txt(r['club']))
            i['seen'].add(id(f))
    disc = sum(official_discards(f) for _, f in parts)
    rows = []
    for k in order:
        races, codes, last = [], {}, None
        for ev, f in parts:
            nr = len(f['rows'][0]['races'])
            r = people[k].get(id(f))
            if r:
                for j, c in r['codes'].items():
                    codes[str(len(races) + int(j))] = c
                races += r['races']
                last = r
            else:
                for j in range(nr):
                    codes[str(len(races) + j)] = 'DNC'
                races += [len(f['rows']) + 1] * nr
        first = next(people[k][id(f)] for _, f in parts if id(f) in people[k])
        names = [people[k][id(f)]['name'] for _, f in parts if id(f) in people[k]]
        if len(set(sail_key(people[k][id(f)]['sail']) for _, f in parts if id(f) in people[k])) > 1 or len(set(names)) > 1:
            print('  unido:', ' = '.join('%s (%s)' % (people[k][id(f)]['name'], people[k][id(f)]['sail']) for _, f in parts if id(f) in people[k]))
        rows.append({**last, 'name': max(names, key=len), 'cat': first['cat'], 'races': races, 'codes': codes, 'total': sum(races)})
    for r in rows:
        r['net'] = rank_key(r['races'], disc, fixed(r['codes']))[1]
        r['net'] = int(r['net']) if float(r['net']).is_integer() else round(r['net'], 2)
        r['total'] = int(r['total']) if float(r['total']).is_integer() else round(r['total'], 2)
    rows.sort(key=lambda r: rank_key(r['races'], disc, fixed(r['codes']), r.get('group', 0)))
    names = []
    for i, (ev, f) in enumerate(parts):
        names += ['R%d·%s' % (i + 1, x) for x in f['race_names']]
    return {'rows': rows, 'race_names': names, 'label': label, 'discards': disc, 'parts': parts}


def official_discards(f):
    counts = [sum(r['struck']) for r in f['rows']]
    return max(set(counts), key=counts.count) if counts else 0


def check(rows, d):
    bad = 0
    for r in rows:
        tot = sum(r['races'])
        net = rank_key(r['races'], d, fixed(r['codes']))[1]
        if abs(tot - (r['total'] or 0)) > 0.01 or abs(net - (r['net'] or 0)) > 0.01:
            bad += 1
    keys = [rank_key(r['races'], d, fixed(r['codes']), r.get('group', 0)) for r in rows]
    out = sum(1 for i in range(len(keys) - 1) if keys[i] > keys[i + 1])
    return bad, out


# ---------- páginas ----------
def slug(s):
    s = unicodedata.normalize('NFD', s).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', '-', s).strip('-')[:70]


def build_page(reg, fleet, events, combined, many_fleets):
    # datos extra de config.json: por nombre de la hoja o por un trozo del enlace (no cambia si se renombra)
    ex = next((v for k, v in CFG.get('extras', {}).items() if k == reg['name'] or any(k in u for u in reg['urls'])), {})
    rows, d = fleet['rows'], fleet['discards']
    nr = len(rows[0]['races'])
    def num(v):
        return int(v) if float(v).is_integer() else v
    cfg_rows = []
    for r in rows:
        row = [r['sail'], r['name'], r['club'], r['team'], r['cat'], [num(v) for v in r['races']], num(r['total']), num(r['net'])]
        if r['codes'] or r.get('group'):
            row.append(r['codes'])
        if r.get('group'):
            row += [r['group'], r.get('group_name', '')]
        cfg_rows.append(row)
    titles = ' + '.join(ev['title'] for ev in events)
    upd = ', '.join(ev['updated'] for ev in events if ev['updated'])
    links = [{'title': ev['title'], 'url': ev['url'], 'sub': 'Resultados oficiales'} for ev in events]
    cfg = {
        'title': reg['name'] + (' · ' + fleet['label'] if many_fleets else ''),
        'eyebrow': 'Federación Balear de Vela' + (' · actualizado ' + upd if upd else ''),
        'h1': reg['name'],
        'subtitle': fleet['label'] + (' · ranking de %d regatas' % len(events) if combined else ''),
        'home_club': CFG.get('home_club'),
        'official_discards': d,
        'n_races': nr,
        'rows': cfg_rows,
        'cat_source': 'own', 'quota': {}, 'merge_groups': [],
        'links': links,
        'source_line': 'Datos: %s. %s%d pruebas, %d %s. Leído el %s.' % (
            titles, ('Actualización de la web: %s. ' % upd) if upd else '', nr, d,
            'descarte' if d == 1 else 'descartes', NOW.strftime('%d/%m/%Y %H:%M')),
    }
    if ex and not many_fleets or (ex and fleet['label'] == 'Optimist'):
        for k in ('cat_source', 'cat_year_label', 'cat_note', 'quota', 'merge_groups', 'group_order'):
            if k in ex:
                cfg[k] = ex[k]
        if 'cat_map' in ex:
            by_num = {re.sub(r'\D', '', k): v for k, v in ex['cat_map'].items()}
            cfg['cat_map'] = {r[0]: by_num.get(re.sub(r'\D', '', r[0]), '') for r in cfg_rows}
        cfg['links'] = links + ex.get('links', [])
    # Sin plazas de clasificación: se marcan los 3 primeros de cada categoría (premiados)
    podium = not cfg.get('quota')
    if podium:
        n_prize = CFG.get('podium', 3)
        cats = sorted({r[4] for r in cfg_rows if r[4]}, key=lambda c: (-int((re.search(r'\d+', c) or [0])[0] or 0), c))
        cfg['quota'] = {c: n_prize for c in cats}
        cfg['merge_groups'] = []
        cfg['group_order'] = cats
    with tempfile.TemporaryDirectory() as tmp:
        cj, out = os.path.join(tmp, 'c.json'), os.path.join(tmp, 'o.html')
        json.dump(cfg, open(cj, 'w', encoding='utf8'), ensure_ascii=False)
        subprocess.run([sys.executable, BUILD, cj, out], check=True, capture_output=True)
        page = open(out, encoding='utf8').read()
    if podium:
        page = re.sub(r'(</svg></span>)[^<]*?: (?:<b>[^<]*</b>(?: · )?)+\. (<span id="qcount">)',
                      lambda m: m.group(1) + 'Premiados: los %d primeros de cada categoría. ' % n_prize + m.group(2), page, count=1)
        page = re.sub(r'<li>Clasificados: [^<]*</li>',
                      '<li>Premiados: los %d primeros de cada categoría y género, calculados sobre todos los regatistas con los descartes y la proyección elegidos. '
                      'La búsqueda y los filtros no cambian quién está en el podio. Es una referencia: los premios oficiales los decide el anuncio de regata.</li>' % n_prize, page, count=1)
        page = page.replace(' Sub11 no tiene plazas, por eso solo muestra regatistas.', '')
        page = page.replace("' plazas)'", "' premiados)'").replace(' clasifican con los descartes', ' están en el podio con los descartes')
        for a, b in [('Clasificados', 'Premiados'), ('clasificados', 'premiados'), ('Clasificado', 'Premiado'), ('clasificado', 'premiado'), ('Clasif.', 'Prem.')]:
            page = page.replace(a, b)
    if combined:
        for a, b in [('✓ Coincide con la clasificación oficial: ', '✓ Ranking combinado de %d regatas con %d descartes: ' % (len(events), d)),
                     (' filas no coinciden con la clasificación oficial', ' filas no coinciden con el ranking combinado'),
                     ('frente a la oficial (', 'frente al ranking combinado ('), ('Volver a la oficial', 'Volver al combinado'),
                     ("'la clasificación oficial'", "'el ranking combinado'")]:
            page = page.replace(a, b)
        note = ('<li>Ranking combinado: se suman todas las pruebas de %s, en el orden de la hoja. Quien no corrió una de las regatas recibe '
                'DNC (inscritos de esa regata + 1) en cada prueba que faltó. Los descartes por defecto son la suma de los de cada regata (%d).</li>' % (titles, d))
        page = page.replace('<ul class="notes">', '<ul class="notes">\n    ' + note, 1)
    head = ('<link rel="manifest" href="../manifest.json"><meta name="theme-color" content="#0F58BF">'
            '<link rel="icon" href="../icon-192.png"><link rel="apple-touch-icon" href="../icon-192.png">')
    page = page.replace('<title>', head + '<title>', 1)
    page = page.replace('<header>', '<header>\n    <a class="back" href="../">← Todas las regatas</a>', 1)
    stamp = '<p class="appupd">Actualizado el %s a las %s</p>' % (NOW.strftime('%d/%m/%Y'), NOW.strftime('%H:%M'))
    page = re.sub(r'(<p class="sub">[\s\S]*?</p>)', lambda m: m.group(1) + '\n    ' + stamp, page, count=1)
    page = page.replace('</style>', '.appupd{margin:6px 0 0;display:inline-block;padding:2px 10px;border-radius:999px;background:var(--accent-soft);color:var(--accent);font:600 12px var(--f-mono)}\n</style>', 1)
    page = page.replace('</style>', '.back{display:inline-block;margin-bottom:10px;color:var(--accent);font-weight:600;text-decoration:none;font-size:14px}\n</style>', 1)
    page = page.replace('</body></html>', "<script>if('serviceWorker' in navigator){navigator.serviceWorker.register('../sw.js',{scope:'../'}).catch(function(){});}</script>\n</body></html>")
    return page


def main():
    os.makedirs(os.path.join(ROOT, 'r'), exist_ok=True)
    os.makedirs(CACHE, exist_ok=True)
    state_path = os.path.join(ROOT, 'data', 'regatas.json')
    prev = {}
    if os.path.exists(state_path):
        prev = {x['name']: x for x in json.load(open(state_path, encoding='utf8')).get('regatas', [])}
    if OFFLINE:
        sheet = [{'name': x['name'], 'urls': x['urls']} for x in prev.values()]
    else:
        sheet = read_sheet()
    out, used = [], set()
    for reg in sheet:
        entry = {'name': reg['name'], 'urls': reg['urls'], 'pages': [], 'error': ''}
        cache = os.path.join(CACHE, slug(reg['name']) + '.json')
        try:
            if OFFLINE:
                events = json.load(open(cache, encoding='utf8'))
            else:
                events = [read_event(u) for u in reg['urls']]
                json.dump(events, open(cache, 'w', encoding='utf8'), ensure_ascii=False)
            # Club por número de vela (config.json): rellena el club cuando la web lo deja vacío
            fix = {sail_key(k): v for k, v in CFG.get('club_by_sail', {}).items()}
            for ev in events:
                for f in ev['fleets']:
                    for r in f['rows']:
                        if not r['club'].strip() and sail_key(r['sail']) in fix:
                            r['club'] = fix[sail_key(r['sail'])]
            labels = list(dict.fromkeys(f['label'] for ev in events for f in ev['fleets']))
            if not labels:
                raise RuntimeError('Las webs no tienen resultados todavía')
            combined = len(events) > 1
            for label in labels:
                if combined:
                    fl = combine(events, label)
                    evs = [ev for ev, _ in fl['parts']]
                else:
                    f = next(x for x in events[0]['fleets'] if x['label'] == label)
                    fl = {**f, 'discards': official_discards(f)}
                    evs = events
                bad, unordered = check(fl['rows'], fl['discards'])
                dups = possible_duplicates(fl['rows'])
                for d_ in dups:
                    print('AVISO posible duplicado en', reg['name'], label, ':', d_)
                base = slug(reg['name']) + ('-' + slug(label) if len(labels) > 1 else '')
                s, i = base, 2
                while s in used:
                    s, i = '%s-%d' % (base, i), i + 1
                used.add(s)
                page = build_page(reg, fl, evs, combined and len(evs) > 1, len(labels) > 1)
                open(os.path.join(ROOT, 'r', s + '.html'), 'w', encoding='utf8').write(page)
                entry['pages'].append({
                    'file': 'r/%s.html' % s, 'fleet': label, 'sailors': len(fl['rows']),
                    'races': len(fl['rows'][0]['races']), 'discards': fl['discards'],
                    'warn': (bad + unordered) > 0 and not combined, 'combined': combined and len(evs) > 1,
                    'dups': dups,
                    'updated': ', '.join(ev['updated'] for ev in evs if ev['updated']),
                })
                print('OK', reg['name'], label, len(fl['rows']), 'regatistas', 'errores', bad, unordered)
        except Exception as e:  # una regata que falla no para las demás
            print('ERROR', reg['name'], e)
            entry['error'] = str(e)
            old = prev.get(reg['name'])
            if old and old.get('pages'):
                entry['pages'] = old['pages']
                used.update(p['file'][2:-5] for p in old['pages'])
        out.append(entry)
    keep = {p['file'] for e in out for p in e['pages']}
    for fn in os.listdir(os.path.join(ROOT, 'r')):
        if 'r/' + fn not in keep:
            os.remove(os.path.join(ROOT, 'r', fn))
    json.dump({'read_at': NOW.strftime('%d/%m/%Y %H:%M'), 'regatas': out},
              open(state_path, 'w', encoding='utf8'), ensure_ascii=False, indent=1)
    write_index(out)


def write_index(regs):
    tpl = open(os.path.join(ROOT, 'tools', 'assets', 'index.html'), encoding='utf8').read()
    data = json.dumps({'read_at': NOW.strftime('%d/%m/%Y %H:%M'), 'regatas': regs,
                       'sheet': 'https://docs.google.com/spreadsheets/d/%s/edit' % CFG['sheet_id'],
                       'repo': os.environ.get('GITHUB_REPOSITORY') or CFG.get('repo', 'miguelverges-ai/regatas'),
                       'workflow': 'actualizar.yml'}, ensure_ascii=False).replace('<', '\\u003c')
    open(os.path.join(ROOT, 'index.html'), 'w', encoding='utf8').write(tpl.replace('/*DATA*/null', data, 1))


if __name__ == '__main__':
    main()
