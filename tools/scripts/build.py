#!/usr/bin/env python3
"""Construye la página HTML de descartes a partir de config.json + plantilla.

Uso: python3 build.py config.json salida.html

config.json (ver SKILL.md):
{
  "title": "Descartes Mestre Rafel",          # <title> y nombre del artefacto
  "eyebrow": "Federación Balear de Vela · 27–29 nov 2026",
  "h1": "IX Trofeo Mestre Rafel",
  "subtitle": "Finals Escolars 2026 · Optimist",   # se añade "N regatistas · M pruebas"
  "home_club": "CN Cala Gamba" | null,           # club a resaltar
  "official_discards": 1,
  "n_races": 7,
  "rows": [ [vela, nombre, club, equipo, categoria, [p1..pN], total, neto, {"0":"RDG"}?], ... ],  # orden oficial
  "cat_source": "own" | "external",
  "cat_year_label": "2027",                      # solo si external
  "cat_map": {"3719": "Sub16M", ...},            # solo si external (vela -> categoría+género)
  "cat_note": "texto de nota sobre la fuente de categorías externas",
  "quota": {"Sub16M": 7, ...} | {},              # plazas de clasificación; vacío = sin clasificados
  "merge_groups": ["Sub11"],                     # bases sin plazas, agrupadas sin género en el top de clubes
  "group_order": ["Sub16M","Sub16W","Sub13M","Sub13W","Sub11"],   # opcional
  "source_line": "Datos: web de la Federación, 30/11/2026 10:55, 7 pruebas, 1 descarte.",
  "links": [ {"title": "...", "url": "https://...", "sub": "..."} ]
}
"""
import json, re, sys, html, os

here = os.path.dirname(os.path.abspath(__file__))
tpl = open(os.path.join(here, '..', 'assets', 'template.html'), encoding='utf8').read()
cfg = json.load(open(sys.argv[1], encoding='utf8'))
out = sys.argv[2]

rows = cfg['rows']
n = len(rows)
NR = cfg.get('n_races') or len(rows[0][5])
for r in rows:
    assert len(r[5]) == NR, ('nº de pruebas distinto', r[0])
OFFICIAL = cfg.get('official_discards', 0)
quota = cfg.get('quota') or {}
external = cfg.get('cat_source') == 'external'
yr = cfg.get('cat_year_label', '') if external else ''
esc = html.escape

def split(g):
    m = re.match(r'^(.*?)([MW])$', g or '')
    return (m.group(1), m.group(2)) if m else (g or '', '')

# categoría usada para filtros/plazas/top de clubes
if external:
    cat_map = dict(cfg['cat_map'])
else:
    cat_map = {r[0]: r[4].replace(' ', '') for r in rows}
for r in rows:
    r[4] = r[4].replace(' ', '')       # "Sub16 M" -> "Sub16M"

merge = cfg.get('merge_groups', [])
keys = []
for r in rows:
    c, g = split(cat_map.get(r[0], ''))
    k = c if c in merge else c + g
    if k and k not in keys:
        keys.append(k)
order = cfg.get('group_order')
groups = [k for k in order if k in keys] + [k for k in keys if k not in order] if order else sorted(keys, reverse=True)
bases = sorted({split(cat_map.get(r[0], ''))[0] for r in rows if cat_map.get(r[0])}, reverse=True)
own_cats = sorted({r[4] for r in rows}, reverse=True)
has_gender = any(split(cat_map.get(r[0], ''))[1] for r in rows)

C = {
    'NR': NR, 'OFFICIAL': OFFICIAL, 'HOME': cfg.get('home_club') or '',
    'QUOTA': quota, 'GROUPS': groups, 'MERGE': merge, 'BASES': bases, 'CATS': own_cats,
    'YEAR': yr or 'regata', 'YLBL': (' ' + yr) if yr else '', 'INLBL': (' en ' + yr) if yr else '',
    'CATLABEL': ('Cat. ' + yr) if yr else 'Cat. base',
    'HAS_GENDER': has_gender, 'FILTER_BASE': len(bases) > 1,
    'SHOW_ROW_CAT': external, 'ROWLBL': (yr + ': ') if yr else '',
    'ROWTITLE': 'Categoría y género ' + yr if yr else '',
}

def js(o):
    return json.dumps(o, ensure_ascii=False, separators=(',', ':')).replace('<', '\\u003c')

t = tpl
t = re.sub(r'/\*CFG\*/\{\}/\*END\*/', lambda m: js(C), t, count=1)
data_js = '[\n' + ',\n'.join('    ' + js(r) for r in rows) + '\n  ]'
t = t.replace('/*DATA*/[]/*END*/', data_js, 1)
t = t.replace('/*CAT27*/{}/*END*/', js(cat_map), 1)

seg = '\n'.join('        <button type="button" role="radio" data-n="%d" aria-label="%d %s">%d</button>' % (i, i, 'descarte' if i == 1 else 'descartes', i) for i in range(0, min(NR, 7)))
if quota:
    leg = ' · '.join('<b>%s %d</b>' % (esc(k), v) for k, v in quota.items())
    lbl = 'Clasificado por categoría' + ((' ' + yr) if yr else '')
    qrow = ('<div class="qrow">\n    <span class="qleg"><span class="qi" aria-hidden="true"><svg viewBox="0 0 16 16" width="16" height="16"><circle cx="8" cy="8" r="8" fill="currentColor"/><path d="M4.6 8.3l2.3 2.3 4.5-4.9" fill="none" stroke="var(--surface)" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></span>' + lbl + ': ' + leg + '. <span id="qcount"></span></span>\n    <label class="qonly"><input type="checkbox" id="onlyq"> Solo clasificados</label>\n  </div>')
    note_q = '<li>Clasificados: se calculan por categoría y género sobre todos los regatistas, con los descartes y la proyección que haya elegidos. El club, la búsqueda y el resto de filtros no cambian quién clasifica. Las categorías sin plazas no clasifican.</li>'
else:
    qrow = '<div class="qrow" hidden><span id="qcount"></span><input type="checkbox" id="onlyq"></div>'
    note_q = ''
chb = ''.join('<button type="button" class="chb" data-g="%s" title="Filtrar por %s">%s</button>' % (esc(g), esc(g), esc(g)) for g in groups)
links = ''
if cfg.get('links'):
    li = '\n'.join('      <li><a href="%s" target="_blank" rel="noopener noreferrer"><b>%s</b><span>%s</span></a></li>' % (esc(l['url']), esc(l['title']), esc(l.get('sub', ''))) for l in cfg['links'])
    links = '<section class="links" aria-labelledby="lk">\n    <h2 id="lk">Enlaces de interés</h2>\n    <p>Para validar los datos con las fuentes oficiales.</p>\n    <ul>\n' + li + '\n    </ul>\n  </section>'
note_cat = esc(cfg.get('cat_note', '')) if external else 'Las categorías y el género salen de la propia web de la regata.'
sub = esc(cfg.get('subtitle', '')) + (' · ' if cfg.get('subtitle') else '') + '%d regatistas · %d pruebas' % (n, NR)

rep = {
    '{{TITLE}}': esc(cfg['title']), '{{EYEBROW}}': esc(cfg.get('eyebrow', '')), '{{H1}}': esc(cfg.get('h1', cfg['title'])),
    '{{SUB}}': sub, '{{SEG}}': seg, '{{QROW}}': qrow, '{{CHB}}': chb, '{{NOTE_Q}}': note_q, '{{NOTE_CAT}}': note_cat,
    '{{CATLABEL}}': 'Categoría' + ((' ' + yr) if yr else ' base'), '{{YEARLBL}}': yr,
    '{{MAXP}}': str(n + 1), '{{R1}}': str(round(n * 0.11)), '{{R2}}': str(round(n * 0.21)), '{{NR}}': str(NR),
    '{{LINKS}}': links, '{{SRC}}': esc(cfg.get('source_line', '')),
}
for k, v in rep.items():
    t = t.replace(k, v)
if not quota:
    t = t.replace('</style>', '.ct, .cc.hq, .cl-head span:nth-last-child(2) { visibility: hidden; }\n</style>', 1)
assert '{{' not in t, re.findall(r'\{\{[A-Z0-9_]+\}\}', t)
wrapper_head = '<!doctype html><html><head><meta charset=utf8><meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover"><style>:root{color-scheme:light;box-sizing:border-box;padding-top:env(safe-area-inset-top,0px);padding-bottom:env(safe-area-inset-bottom,0px)}html{scroll-padding-top:env(safe-area-inset-top,0px)}body{margin:0;padding:0;font:14px -apple-system,BlinkMacSystemFont,sans-serif;background:#fff;color:#000}img{max-width:100%}[hidden]:not([hidden=until-found i]){display:none!important}</style></head><body>\n'
open(out, 'w', encoding='utf8').write(wrapper_head + t + '\n\n</body></html>')
print('ok', out, n, 'regatistas', NR, 'pruebas', 'grupos', groups)
