"""Painel do HardLab (stdlib http.server, só 127.0.0.1). `pagina()` é pura, para testar sem servidor.

Navegação por fluxo (docs/FLUXO.md):
- Decidir: Mesa, Hipóteses, Experimentos, Revisão.
- Arquivo: Fontes, Gates, Runs, Comparativo, Jobs, Eventos.
"""
import csv
import html
from collections import Counter
import itertools
import urllib.parse
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import avaliacao as av
from . import db
from . import conhecimento as kb

E = lambda x: html.escape("" if x is None else str(x))
RAIZ = Path(__file__).resolve().parents[1]
EXP_M8 = str(RAIZ / "experimentos/X-M8-busca")
REVISAVEIS = {"X-M8-busca", "X-M8b-bge"}
DECIDIR = [("/", "Mesa"), ("/hipoteses", "Hipóteses"), ("/experimentos", "Experimentos"), ("/avaliacao", "Avaliação")]
ARQUIVO = [("/revisao", "Revisão cega"), ("/fontes", "Fontes"), ("/gates", "Gates"), ("/runs", "Runs"), ("/comparativo", "Comparativo"),
           ("/jobs", "Jobs"), ("/eventos", "Eventos")]
MENU = [r for r, _ in DECIDIR + ARQUIVO]
ATIVO = {"/hipotese/": "/hipoteses", "/experimento/": "/experimentos", "/revisao/": "/revisao"}
CRITERIOS = [("dados_disponiveis", "dados disponíveis"), ("oracle_viavel", "Oracle viável"),
             ("baseline_padrao_falha", "baseline padrão falha"), ("dificuldade_documentada", "dificuldade documentada"),
             ("verificavel", "verificável"), ("nao_memorizavel", "não memorizável")]
NOME_CRIT = dict(CRITERIOS)
EM_ABERTO = ("proposta", "incompleta")
JUIZES = RAIZ / "juizes.json"
HISTORICO = None  # testes podem injetar {experimento: {"hipotese": ...}}


def pasta_revisao(params):
    nome = params.get("exp", "X-M8-busca")
    return str(RAIZ / "experimentos" / nome) if nome in REVISAVEIS else None


CSS = """
:root{
  --papel: #F3F5F8; --folha: #FFFFFF; --tinta: #1A2236; --grafite: #4A5368; --acento: #0B6E63; --acento-texto: #FFFFFF;
  --regua: #D3D9E3; /* decorativo: só linhas e bordas, nunca texto */
  --realce: #F6F8FB; --realce-acento: #E6F2F0;
  --trilho: #18203A; --trilho-texto: #E8ECF4; --trilho-fraco: #A9B3C7; --trilho-ativo: #26304F;
  --go: #1D6A39; --go-fundo: #E3F1E8; --nogo: #9E2A1F; --nogo-fundo: #F8E5E2; --inc: #7A4F00; --inc-fundo: #F8EED9;
  --serif: "Charis SIL", "Gentium", Georgia, serif;
  --sans: "Clear Sans", "Cantarell", "DejaVu Sans", system-ui, sans-serif;
  --mono: "JetBrains Mono", "DejaVu Sans Mono", monospace;
  color-scheme: light dark;
}
@media (prefers-color-scheme: dark){:root{
  --papel: #0E1320; --folha: #161D2D; --tinta: #E6EAF2; --grafite: #A7B0C3; --acento: #5BD6BC; --acento-texto: #0B1A17;
  --regua: #2A3348; --realce: #1C2437; --realce-acento: #173A35;
  --trilho: #0A0E18; --trilho-texto: #E6EAF2; --trilho-fraco: #98A2B6; --trilho-ativo: #1B2338;
  --go: #6FD99A; --go-fundo: #12301F; --nogo: #FF9585; --nogo-fundo: #3B1915; --inc: #F2C661; --inc-fundo: #33270C;
}}
*{box-sizing:border-box}
html{background:var(--papel)}
body{margin:0;color:var(--tinta);font:15px/1.55 var(--sans);font-variant-numeric:tabular-nums;
  display:grid;grid-template-columns:232px minmax(0,1fr);min-height:100vh}
a{color:var(--acento);text-decoration-thickness:1px;text-underline-offset:3px}
a:focus-visible,button:focus-visible,summary:focus-visible{outline:2px solid var(--acento);outline-offset:2px;border-radius:3px}
code{font:13px var(--mono);background:var(--papel);border:1px solid var(--regua);border-radius:3px;padding:0 4px}
.trilho{background:var(--trilho);color:var(--trilho-texto);padding:28px 18px;position:sticky;top:0;height:100vh;overflow:auto}
.marca{display:flex;align-items:center;gap:10px;color:var(--trilho-texto);text-decoration:none;margin:0 6px 30px}
.marca span{font:600 22px/1 var(--serif);letter-spacing:.01em}
.grupo{font-size:13px;color:var(--trilho-fraco);margin:22px 8px 6px;font-weight:600}
.trilho a.item{display:block;color:var(--trilho-texto);text-decoration:none;padding:7px 10px;border-radius:6px;margin:1px 0}
.trilho a.item:hover{background:var(--trilho-ativo)}
.trilho a.item[aria-current=page]{background:var(--trilho-ativo);box-shadow:inset 3px 0 0 var(--trilho-texto)}
.arquivo a.item{color:var(--trilho-fraco);font-size:14px;padding:5px 10px}
main{padding:40px 48px 80px;max-width:1120px}
h1{font:600 32px/1.2 var(--serif);margin:0 0 6px}
h2{font:600 21px/1.3 var(--serif);margin:40px 0 12px}
h3{font:600 17px/1.3 var(--serif);margin:24px 0 8px}
.sub{color:var(--grafite);margin:0 0 28px;max-width:72ch}
.vazio{color:var(--grafite);font-style:italic}
table{border-collapse:collapse;width:100%;background:var(--folha);border:1px solid var(--regua);border-radius:8px;overflow:hidden;margin:8px 0 20px}
th{font-size:13px;font-weight:600;color:var(--grafite);text-align:left;padding:10px 14px;border-bottom:1px solid var(--regua);background:var(--folha)}
td{padding:9px 14px;border-bottom:1px solid var(--regua);vertical-align:top}
tr:last-child td{border-bottom:0}
tbody tr:hover td{background:var(--realce)}
td.num,th.num{text-align:right}
.rolar{overflow-x:auto}
.carimbo{display:inline-block;font:700 12px/1.6 var(--sans);letter-spacing:.06em;padding:0 8px;border:1.5px solid currentColor;border-radius:4px;white-space:nowrap}
.carimbo.go{color:var(--go);background:var(--go-fundo)}
.carimbo.nogo{color:var(--nogo);background:var(--nogo-fundo)}
.carimbo.inc{color:var(--inc);background:var(--inc-fundo)}
.carimbo.pend{color:var(--grafite);border-style:dashed;font-weight:600;letter-spacing:0}
.faixa{display:inline-flex;gap:3px;vertical-align:middle}
.crit{display:inline-block;width:12px;height:12px;border-radius:2px;border:1.5px solid var(--grafite)}
.crit.sim{background:var(--go);border-color:var(--go)}
.crit.bloq{background:var(--nogo);border-color:var(--nogo)}
.crit.desc{background:transparent}
.legenda{display:flex;flex-wrap:wrap;gap:6px 18px;color:var(--grafite);font-size:13px;margin:-4px 0 14px}
.legenda span{display:inline-flex;align-items:center;gap:6px}
.hips{list-style:none;padding:0;margin:0;background:var(--folha);border:1px solid var(--regua);border-radius:8px}
.hips li{display:grid;grid-template-columns:auto 52px minmax(0,1fr) auto;gap:14px;align-items:baseline;padding:14px 18px;border-bottom:1px solid var(--regua)}
.hips li:last-child{border-bottom:0}
.hips .id{font-weight:700}
.hips .titulo{font:16px/1.4 var(--serif)}
.hips .falta{color:var(--grafite);font-size:13px;margin-top:2px}
.estado{color:var(--grafite);font-size:13px}
.fora{font-size:14px}
.fora .titulo{font-size:15px;color:var(--grafite)}
.linha-tempo{list-style:none;padding:0;margin:0}
.linha-tempo li{display:grid;grid-template-columns:110px 130px minmax(0,1fr);gap:14px;align-items:baseline;padding:10px 0;border-bottom:1px solid var(--regua)}
.linha-tempo .quando{color:var(--grafite);font-size:13px}
.linha-tempo .resumo{color:var(--grafite);font-size:14px;margin-top:2px}
.espera{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px}
.espera div{background:var(--folha);border:1px solid var(--regua);border-radius:8px;padding:14px 16px}
.espera b{font:600 26px/1.1 var(--serif);display:block}
.espera small{color:var(--grafite)}
dl.ficha{display:grid;grid-template-columns:200px minmax(0,1fr);gap:8px 20px;background:var(--folha);border:1px solid var(--regua);border-radius:8px;padding:18px 20px;margin:0 0 20px}
dl.ficha dt{color:var(--grafite);font-size:14px}
dl.ficha dd{margin:0;min-width:0;overflow-wrap:anywhere}
.doc table{display:block;overflow-x:auto}
.cabeca{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-bottom:14px}
.doc{background:var(--folha);border:1px solid var(--regua);border-radius:8px;padding:8px 28px 18px;max-width:86ch}
.doc h1{font-size:24px;margin-top:18px}.doc h2{font-size:19px;margin-top:26px}.doc h3{font-size:16px}
.doc table{font-size:14px}
.doc pre{background:var(--papel);border:1px solid var(--regua);border-radius:6px;padding:12px;overflow-x:auto;font:13px/1.45 var(--mono)}
.doc pre code{border:0;padding:0;background:none}
details{margin:14px 0}
summary{cursor:pointer;font:600 18px var(--serif);padding:6px 0}
.notas{display:flex;gap:10px;margin:18px 0 8px}
.notas button{font:600 15px var(--sans);min-width:150px;min-height:48px;padding:8px 14px;border-radius:8px;border:1.5px solid var(--regua);background:var(--folha);color:var(--tinta);cursor:pointer}
.notas button:hover{border-color:var(--acento)}
.notas button[aria-pressed=true]{border-color:var(--acento);background:var(--realce-acento)}
.notas kbd{font:12px var(--mono);color:var(--grafite);display:block}
.item-rev{background:var(--folha);border:1px solid var(--regua);border-radius:8px;padding:20px 24px;max-width:86ch}
.item-rev h3{font-size:19px;margin-top:6px}
.criterio{background:var(--papel);border-left:3px solid var(--acento);padding:8px 12px;margin:10px 0 16px}
.filtros{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0 16px}
.filtros a{border:1px solid var(--regua);background:var(--folha);border-radius:999px;padding:3px 12px;text-decoration:none;font-size:14px}
.feito{color:var(--go);font-weight:700}
.numeros{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:0 0 8px}
.numeros div{background:var(--folha);border:1px solid var(--regua);border-radius:8px;padding:12px 16px}
.numeros b{font:600 28px/1.1 var(--serif);display:block}
.numeros small{color:var(--grafite)}
.nivel{display:inline-block;font-size:12px;font-weight:600;padding:1px 9px;border-radius:999px;border:1px solid var(--regua);color:var(--grafite);white-space:nowrap}
.nivel.forte{color:var(--go);border-color:currentColor}
.destino{font-weight:700}.destino.humano{color:var(--nogo)}.destino.escalar{color:var(--inc)}.destino.autonomo{color:var(--go)}
input[type=search]{font:15px var(--sans);padding:8px 12px;border:1px solid var(--regua);border-radius:8px;background:var(--folha);color:var(--tinta);width:min(100%,360px);margin:4px 0 6px}
.filtros button{font:14px var(--sans);border:1px solid var(--regua);background:var(--folha);color:var(--tinta);border-radius:999px;padding:3px 12px;cursor:pointer;min-height:30px}
.filtros button[aria-pressed=true]{border-color:var(--acento);background:var(--realce-acento)}
.aviso{background:var(--folha);border:1px solid var(--regua);border-left:4px solid var(--inc);border-radius:8px;padding:12px 16px;margin:8px 0}
.aviso.humano{border-left-color:var(--nogo)}
.aviso p{margin:4px 0}
.conclusao{background:var(--folha);border:1px solid var(--regua);border-radius:8px;padding:16px 20px;margin:0 0 14px;max-width:86ch}
.conclusao .enunciado{font:17px/1.45 var(--serif);margin:0 0 10px}
.conclusao dl{display:grid;grid-template-columns:170px minmax(0,1fr);gap:4px 16px;margin:8px 0 0;font-size:14px}
.conclusao dt{color:var(--grafite)}.conclusao dd{margin:0}
.acao{display:inline-block;background:var(--acento);color:var(--acento-texto);font-weight:600;text-decoration:none;padding:11px 20px;border-radius:8px;margin:0 0 18px;min-height:44px}
.acao:hover{filter:brightness(.92)}
@media (max-width:860px){
  body{grid-template-columns:minmax(0,1fr)}
  .trilho{position:static;height:auto;padding:14px 16px}
  .marca{margin:0 0 8px}.grupo{display:none}.trilho nav,.arquivo{display:flex;flex-wrap:wrap;gap:2px}
  main{padding:24px 16px 60px}
  .hips li{grid-template-columns:auto minmax(0,1fr)}.hips .faixa{grid-column:1/-1}.hips .estado{grid-column:2}
  .linha-tempo li{grid-template-columns:1fr}dl.ficha{grid-template-columns:1fr}.notas{flex-direction:column}
}
@media (prefers-reduced-motion:reduce){*{transition:none!important}}
"""

FRASCO = ('<svg width="26" height="26" viewBox="0 0 128 128" aria-hidden="true"><path d="M50 22h28v6h-4v22l24 40a10 10 0 0 1-8.6 15'
          'H38.6A10 10 0 0 1 30 90l24-40V28h-4z" fill="none" stroke="currentColor" stroke-width="8" stroke-linejoin="round"/>'
          '<path d="M43 72h42l12.5 20.5a6 6 0 0 1-5.1 9H35.6a6 6 0 0 1-5.1-9z" fill="#3EE0B0"/></svg>')


FAVICON = "data:image/svg+xml," + urllib.parse.quote(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128"><rect width="128" height="128" rx="28" fill="#18203A"/>'
    '<path d="M50 22h28v6h-4v22l24 40a10 10 0 0 1-8.6 15H38.6A10 10 0 0 1 30 90l24-40V28h-4z" fill="none" stroke="#E8ECF4" '
    'stroke-width="8" stroke-linejoin="round"/><path d="M43 72h42l12.5 20.5a6 6 0 0 1-5.1 9H35.6a6 6 0 0 1-5.1-9z" fill="#3EE0B0"/></svg>')

JS = ("document.querySelectorAll('input[data-filtra]').forEach(i=>i.addEventListener('input',()=>{const q=i.value.toLowerCase();"
      "document.getElementById(i.dataset.filtra).querySelectorAll('tbody tr').forEach(r=>r.hidden=!!q&&!r.textContent.toLowerCase().includes(q))}));"
      "document.querySelectorAll('[data-filtro-veredito] button').forEach(b=>b.addEventListener('click',()=>{"
      "b.parentNode.querySelectorAll('button').forEach(x=>x.setAttribute('aria-pressed',x===b));const v=b.dataset.v;"
      "document.querySelectorAll('tr[data-veredito]').forEach(r=>r.hidden=!!v&&!r.dataset.veredito.startsWith(v))}));")

NIVEL_TXT = {"juiz-unico": "juiz único", "mesmo-juiz-repetido": "mesmo juiz (reteste)", "multi-familia": "juízes de famílias diferentes",
             "humano": "revisão humana", "verificador": "verificador determinístico"}
DESTINO_TXT = {"autonomo": "autônomo", "escalar": "escalar (automático)", "humano": "humano"}
NAO_COBRE_TXT = {"vies_sistematico_do_juiz": "viés sistemático do juiz",
                 "unidades_de_outra_origem": "unidades de outra origem (ex.: consultas independentes)"}


def _n(x, casas=2):
    return "–" if x is None else f"{x:.{casas}f}".replace(".", ",")


def nivel(n):
    return f'<span class="nivel{" forte" if n in av.INDEPENDENTES else ""}">{E(NIVEL_TXT.get(n, n))}</span>'


def destino(d):
    return f'<span class="destino {E(d)}">{E(DESTINO_TXT.get(d, d))}</span>'


def _juizes():
    try:
        return json.loads(JUIZES.read_text())
    except (OSError, ValueError):
        return []


def _ultimas_conclusoes(c):
    ult = {}
    for x in av.conclusoes(c):
        ult.setdefault(x["experimento_id"], x)
    return ult


def _cartao_conclusao(x):
    a = x["avaliacao"]
    est = a.get("estabilidade") or {}
    pf = est.get("por_fonte") or {}
    enc = a.get("encaminhamento") or {}
    ic = a.get("ic95_alfa") or [None, None]
    linhas = [("evidência", nivel(a.get("nivel"))),
              ("concordância (α ordinal)", f'{_n(a.get("alfa_ordinal"))} <span class="estado">(IC 95% {_n(ic[0])} a {_n(ic[1])})</span>' if a.get("alfa_ordinal") is not None else "–"),
              ("estabilidade", f'{_n(est.get("frac_igual"))} <span class="estado">(só rótulos {_n(pf.get("rotulos"))} · só unidades {_n(pf.get("unidades"))})</span>' if est else "–"),
              ("fragilidade", E((a.get("fragilidade") or {}).get("k") if (a.get("fragilidade") or {}).get("k") is not None else "não vira com ≤ 30 trocas de um passo")),
              ("encaminhamento", destino(enc.get("destino")) + (f' <span class="estado">{E("; ".join(enc.get("motivos") or []))}</span>' if enc.get("motivos") else "")),
              ("não cobre", E(", ".join(NAO_COBRE_TXT.get(k, k) for k in est.get("nao_cobre", [])) or "–"))]
    if enc.get("limite"):
        linhas.append(("limite", E(enc["limite"])))
    return (f'<div class="conclusao"><p class="enunciado">{E(x["enunciado"])}</p>'
            f'<dl>{"".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in linhas)}</dl></div>')


def _precisa_de_voce(c):
    itens = []
    for eid, x in _ultimas_conclusoes(c).items():
        enc = x["avaliacao"].get("encaminhamento") or {}
        if enc.get("destino") == "humano":
            crit = ", ".join(enc.get("itens_criticos") or [])
            itens.append(f'<div class="aviso humano"><p><a href="/experimento/{E(eid)}">{E(eid)}</a>: {E("; ".join(enc.get("motivos") or []))}</p>'
                         + (f'<p class="estado">Itens críticos: {E(crit)}</p>' if crit else "") + "</div>")
    pend = av.planejar_juizes(_juizes(), familia_atual="claude")["pendentes_autorizacao"]
    if pend:
        itens.append(f'<div class="aviso"><p>{len(pend)} juiz(es) de outra família, locais e sem custo, aguardam sua autorização: '
                     f'{E(", ".join(pend))}. Sem eles, as conclusões ficam no nível “mesmo juiz”.</p>'
                     f'<p><a href="/avaliacao">Ver avaliação</a></p></div>')
    return "".join(itens) or '<p class="vazio">Nada depende de você agora.</p>'


def _ativo(rota):
    for pre, alvo in ATIVO.items():
        if rota and rota.startswith(pre):
            return alvo
    return rota


def _pag(titulo, corpo, rota=None, sub=None):
    atual = _ativo(rota)
    def item(r, n):
        cur = ' aria-current="page"' if r == atual else ""
        return f'<a class="item" href="{r}"{cur}>{E(n)}</a>'
    nav = (f'<nav aria-label="Navegação"><div class="grupo">Decidir</div>{"".join(item(r, n) for r, n in DECIDIR)}'
           f'<div class="arquivo"><div class="grupo">Arquivo</div>{"".join(item(r, n) for r, n in ARQUIVO)}</div></nav>')
    s = f'<p class="sub">{sub}</p>' if sub else ""
    return (f'<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{E(titulo)}: HardLab</title><link rel="icon" href="{FAVICON}"><style>{CSS}</style>'
            f'<aside class="trilho"><a class="marca" href="/">{FRASCO}<span>HardLab</span></a>{nav}</aside>'
            f"<main><h1>{E(titulo)}</h1>{s}{corpo}</main><script>{JS}</script></html>")


_IDS = itertools.count()


def _tabela(cab, linhas, num=(), attrs=None):
    tid = f"t{next(_IDS)}"
    th = "".join(f'<th{" class=num" if i in num else ""}>{E(h)}</th>' for i, h in enumerate(cab))
    tr = "".join(f"<tr{(attrs or {}).get(k, '')}>" + "".join(f'<td{" class=num" if i in num else ""}>{c}</td>' for i, c in enumerate(l)) + "</tr>"
                 for k, l in enumerate(linhas))
    corpo = f"<tbody>{tr}</tbody>" if linhas else f'<tbody><tr><td colspan="{len(cab)}" class="vazio">Nada registrado ainda.</td></tr></tbody>'
    busca = (f'<input type="search" data-filtra="{tid}" placeholder="Filtrar {len(linhas)} linhas…" aria-label="Filtrar tabela">'
             if len(linhas) > 15 else "")
    return f'{busca}<div class="rolar"><table id="{tid}"><thead><tr>{th}</tr></thead>{corpo}</table></div>'


def carimbo(v):
    if not v:
        return '<span class="carimbo pend">pendente</span>'
    cls = "go" if v.startswith("GO") else "nogo" if v.startswith("NO-GO") or v == "ARMADILHA" else "inc"
    return f'<span class="carimbo {cls}">{E(v)}</span>'


ESTADO_TXT = {"sim": "sim", "bloq": "bloqueio", "desc": "desconhecido"}


def faixa(r):
    estado = {k: "sim" for k in r["sim"]} | {k: "bloq" for k in r["bloqueios"]} | {k: "desc" for k in r["desconhecido"]}
    n = {s: sum(1 for k, _ in CRITERIOS if estado.get(k, "desc") == s) for s in ("sim", "bloq", "desc")}
    rot = (f'{n["sim"]} sim, {n["bloq"]} bloqueio{"s" if n["bloq"] != 1 else ""}, '
           f'{n["desc"]} desconhecido{"s" if n["desc"] != 1 else ""}')
    quad = "".join(f'<span class="crit {estado.get(k, "desc")}" title="{E(nome)}: {ESTADO_TXT[estado.get(k, "desc")]}"></span>'
                   for k, nome in CRITERIOS)
    return f'<span class="faixa" role="img" aria-label="{rot}">{quad}</span>'


LEGENDA = ('<div class="legenda"><span><i class="crit sim"></i>atendido</span><span><i class="crit bloq"></i>bloqueio</span>'
           '<span><i class="crit desc"></i>ainda desconhecido</span><span>ordem: dados, Oracle, baseline, dificuldade, '
           'verificável, não memorizável</span></div>')


def _duracao(s):
    if s is None:
        return "–"
    if s < 90:
        return f"{s:.0f} s"
    if s < 90 * 60:
        return f"{s / 60:.0f} min"
    return f"{s / 3600:.1f} h".replace(".", ",")


def _data(t):
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d)", t or "")
    return f"{m[3]}/{m[2]} {m[4]}:{m[5]}" if m else E(t)


# ---------- markdown mínimo e seguro: tudo é escapado antes de qualquer marcação ----------
_LISTA = re.compile(r"^(\s*)([-*]|\d+\.)\s+(.*)$")


def _inline(s):
    s = E(s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', s)
    return s


def _lista(itens):
    out, pilha = [], []
    for ind, tipo, txt in itens:
        if not pilha or ind > pilha[-1][0]:
            out.append(f"<{tipo}>"); pilha.append((ind, tipo))
        else:
            while pilha and ind < pilha[-1][0]:
                out.append("</li>"); out.append(f"</{pilha.pop()[1]}>")
            out.append("</li>")
        out.append(f"<li>{_inline(txt)}")
    while pilha:
        out.append("</li>"); out.append(f"</{pilha.pop()[1]}>")
    return "".join(out)


def md(texto):
    ls, out, i, par = texto.splitlines(), [], 0, []
    def fecha():
        if par:
            out.append(f"<p>{_inline(' '.join(par))}</p>"); par.clear()
    while i < len(ls):
        l = ls[i]
        if l.startswith("```"):
            fecha(); j = i + 1
            while j < len(ls) and not ls[j].startswith("```"):
                j += 1
            out.append(f"<pre><code>{E(chr(10).join(ls[i + 1:j]))}</code></pre>"); i = j + 1; continue
        m = re.match(r"^(#{1,4})\s+(.*)$", l)
        if m:
            fecha(); n = len(m[1]); out.append(f"<h{n}>{_inline(m[2])}</h{n}>"); i += 1; continue
        if l.startswith("|") and i + 1 < len(ls) and re.match(r"^\|[\s:|-]+\|\s*$", ls[i + 1]):
            fecha()
            cel = lambda x: [c.strip() for c in x.strip().strip("|").split("|")]
            cab, i = cel(l), i + 2
            linhas = []
            while i < len(ls) and ls[i].startswith("|"):
                linhas.append(cel(ls[i])); i += 1
            out.append("<table><thead><tr>" + "".join(f"<th>{_inline(c)}</th>" for c in cab) + "</tr></thead><tbody>"
                       + "".join("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>" for r in linhas) + "</tbody></table>")
            continue
        if _LISTA.match(l):
            fecha(); itens = []
            while i < len(ls) and _LISTA.match(ls[i]):
                m = _LISTA.match(ls[i]); itens.append((len(m[1]), "ol" if m[2][0].isdigit() else "ul", m[3])); i += 1
            out.append(_lista(itens)); continue
        if not l.strip():
            fecha()
        else:
            par.append(l.strip())
        i += 1
    fecha()
    return "".join(out)


# ---------- dados ----------
def _rotulos_historico():
    if HISTORICO is not None:
        return HISTORICO
    try:
        return {r["id"]: r for r in csv.DictReader(open(RAIZ / "pesquisa/m10-historico-rotulos.csv"))}
    except OSError:
        return {}


def _primeira_frase(pasta):
    try:
        t = (Path(pasta) / "RESUMO.md").read_text(errors="replace")
    except OSError:
        return ""
    for l in t.splitlines():
        l = l.strip()
        if l and not l.startswith(("#", "|", "```")):
            l = re.sub(r"^[-*]\s+|\*\*|`", "", l)
            return l[:180] + ("…" if len(l) > 180 else "")
    return ""


def _experimentos(c):
    rs = c.execute("""SELECT e.*, (SELECT count(*) FROM execucao x WHERE x.experimento_id = e.id AND x.papel != 'decisao') AS n,
                      (SELECT sum(parede_s) FROM execucao x WHERE x.experimento_id = e.id AND x.papel != 'decisao') AS seg
                      FROM experimento e ORDER BY e.selado_em DESC""").fetchall()
    prev = {}
    for p in c.execute("SELECT experimento_id, conteudo FROM previsao WHERE versao = 'm10b-0'"):
        pp = json.loads(p["conteudo"])["previsao"].get("p")
        if pp:
            prev[p["experimento_id"]] = pp.get("GO")
    return rs, prev


def _mesa(c):
    tri = kb.triagem(c)
    abertas = sorted([r for r in tri if r["status"] in EM_ABERTO], key=lambda r: (bool(r["bloqueios"]), -len(r["sim"]), r["id"]))
    fora = [r for r in tri if r["status"] not in EM_ABERTO]
    def li(r, mostrar_falta=True):
        falta = ", ".join(NOME_CRIT[k] for k, _ in CRITERIOS if k in r["desconhecido"])
        f = f'<div class="falta">falta saber: {E(falta)}</div>' if (mostrar_falta and falta) else ""
        return (f'<li>{faixa(r)}<a class="id" href="/hipotese/{E(r["id"])}">{E(r["id"])}</a>'
                f'<div><div class="titulo">{E(r["titulo"])}</div>{f}</div><span class="estado">{E(r["status"])}</span></li>')
    h = '<h2>Hipóteses em aberto</h2>' + LEGENDA
    h += f'<ul class="hips">{"".join(li(r) for r in abertas)}</ul>' if abertas else '<p class="vazio">Nenhuma hipótese em aberto.</p>'
    if fora:
        h += f'<h3>Fora de jogo</h3><ul class="hips fora">{"".join(li(r, False) for r in fora)}</ul>'
    exps, _ = _experimentos(c)
    linhas = "".join(f'<li><span class="quando">{_data(e["selado_em"])}</span><span>{carimbo(e["veredito"])}</span>'
                     f'<div><a href="/experimento/{E(e["id"])}">{E(e["id"])}</a><div class="resumo">{E(_primeira_frase(e["pasta"]))}</div></div></li>'
                     for e in exps[:8])
    h += '<h2>Últimos vereditos</h2>' + (f'<ul class="linha-tempo">{linhas}</ul>' if linhas else '<p class="vazio">Nenhum experimento selado.</p>')
    n_prev = c.execute("SELECT count(*) FROM previsao").fetchone()[0]
    n_res = c.execute("SELECT count(*) FROM previsao p JOIN experimento e ON e.id = p.experimento_id WHERE e.veredito IS NOT NULL").fetchone()[0]
    vs = Counter((e["veredito"] or "pendente").split(" ")[0] for e in exps)
    seg = sum(e["seg"] or 0 for e in exps)
    numeros = (f'<div class="numeros"><div><b>{len(abertas)}</b><small>hipóteses em aberto</small></div>'
               f'<div><b>{vs.get("GO", 0)} · {vs.get("NO-GO", 0) + vs.get("NO-GO-preliminar", 0)} · {vs.get("INCONCLUSIVO", 0)}</b>'
               f'<small>GO · NO-GO · inconclusivos</small></div>'
               f'<div><b>{_duracao(seg)}</b><small>de máquina nos experimentos</small></div>'
               f'<div><b>{n_res} de {n_prev}</b><small>previsões seladas já com resultado</small></div></div>')
    h = numeros + '<h2>Precisa de você</h2>' + _precisa_de_voce(c) + h
    sub = "O que está em aberto, o que foi decidido e o que, de fato, depende de você."
    return h, sub


def _lista_experimentos(c):
    exps, prev = _experimentos(c)
    hist = _rotulos_historico()
    conc = _ultimas_conclusoes(c)
    lin = [(_data(e["selado_em"]), f'<a href="/experimento/{E(e["id"])}">{E(e["id"])}</a>', E((hist.get(e["id"]) or {}).get("hipotese", "–")),
            carimbo(e["veredito"]), nivel(conc[e["id"]]["avaliacao"].get("nivel")) if e["id"] in conc else '<span class="estado">regra selada</span>',
            E(e["n"]), _duracao(e["seg"]), "–" if e["id"] not in prev else _n(prev[e["id"]]),
            E(_primeira_frase(e["pasta"]))) for e in exps]
    attrs = {k: f' data-veredito="{E(e["veredito"] or "pendente")}"' for k, e in enumerate(exps)}
    chips = ('<div class="filtros" data-filtro-veredito role="group" aria-label="Filtrar por veredito">'
             + "".join(f'<button type="button" data-v="{v}" aria-pressed="{"true" if not v else "false"}">{n}</button>'
                       for v, n in (("", "todos"), ("GO", "GO"), ("NO-GO", "NO-GO"), ("INCONCLUSIVO", "inconclusivos"), ("pendente", "pendentes")))
             + "</div>")
    return chips + _tabela(["selado em", "experimento", "hipótese", "veredito", "evidência", "execuções", "máquina", "P(GO) prevista", "resumo"],
                           lin, num=(5, 6, 7), attrs=attrs)


def _prob(conteudo, k):
    p = json.loads(conteudo)["previsao"].get("p") or {}
    return "–" if k not in p else f"{p[k]:.2f}".replace(".", ",")


def _experimento(c, eid):
    e = c.execute("SELECT * FROM experimento WHERE id = ?", (eid,)).fetchone()
    if e is None:
        return None
    xs = c.execute("SELECT * FROM execucao WHERE experimento_id = ? ORDER BY n", (eid,)).fetchall()
    seg = sum(x["parede_s"] or 0 for x in xs if x["papel"] != "decisao")
    hist = _rotulos_historico().get(eid) or {}
    ficha = (f'<dl class="ficha"><dt>hipótese</dt><dd>{E(hist.get("hipotese", "–"))}</dd><dt>selado em</dt><dd>{_data(e["selado_em"])}</dd>'
             f'<dt>selo</dt><dd><code>{E((e["selo_sha"] or "")[:16])}</code></dd><dt>tempo de máquina</dt><dd>{_duracao(seg)}</dd>'
             f'<dt>motivo registrado</dt><dd>{E(e["motivo"] or "–")}</dd><dt>pasta</dt><dd><code>{E(e["pasta"])}</code></dd></dl>')
    pv = [(E(p["versao"]), *(_prob(p["conteudo"], k) for k in ("GO", "NO-GO", "INCONCLUSIVO")), _data(p["criada_em"]))
          for p in c.execute("SELECT * FROM previsao WHERE experimento_id = ? ORDER BY criada_em", (eid,))]
    corpo = ficha
    cs = av.conclusoes(c, eid)
    if cs:
        corpo += "<h2>Conclusões</h2>" + "".join(_cartao_conclusao(x) for x in cs)
    if pv:
        corpo += "<h2>Previsões seladas antes da execução</h2>" + _tabela(["modelo", "P(GO)", "P(NO-GO)", "P(INCONCLUSIVO)", "registrada"], pv, num=(1, 2, 3))
    docs = []
    for nome, titulo, aberto in (("RESUMO.md", "Resumo", True), ("PREREGISTRO.md", "Pré-registro", False),
                                 ("EMENDAS.md", "Emendas", False), ("REVISAO-HERMES2.md", "Segunda passada cega", False)):
        f = Path(e["pasta"]) / nome
        if f.is_file():
            docs.append(f'<details{" open" if aberto else ""}><summary>{titulo}</summary>'
                        f'<div class="doc">{md(f.read_text(errors="replace"))}</div></details>')
    corpo += ("<h2>Documentos</h2>" + "".join(docs)) if docs else '<p class="vazio">Nenhum documento na pasta do experimento.</p>'
    corpo += "<h2>Execuções</h2>" + _tabela(["papel", "classe", "parede", "memória", "quando"],
                                            [(E(x["papel"]), E(x["classe"]), _duracao(x["parede_s"]),
                                              "–" if not x["maxrss_kb"] else f'{x["maxrss_kb"] / 1024:.0f} MB', _data(x["quando"])) for x in xs],
                                            num=(2, 3))
    return f'<div class="cabeca">{carimbo(e["veredito"])}</div>{corpo}'


def _hipoteses(c):
    rs = sorted(kb.triagem(c), key=lambda r: (r["status"] not in EM_ABERTO, bool(r["bloqueios"]), -len(r["sim"]), r["id"]))
    return LEGENDA + _tabela(["critérios", "hipótese", "título", "status", "falta saber", "alertas"],
                             [(faixa(r), f'<a href="/hipotese/{E(r["id"])}">{E(r["id"])}</a>', E(r["titulo"]), E(r["status"]),
                               E(", ".join(NOME_CRIT.get(k, k) for k in r["desconhecido"])), E("; ".join(r["alertas"]))) for r in rs])


def _hipotese(c, hid):
    h = c.execute("SELECT * FROM hipotese WHERE id = ?", (hid,)).fetchone()
    if h is None:
        return None
    (r,) = [x for x in kb.triagem(c) if x["id"] == hid]
    rot = {"titulo": "título", "competencia": "competência", "dificuldade": "por que pode ser difícil", "dados": "dados",
           "oracle": "Oracle", "verificacao": "verificação", "autor": "autor", "atualizada_em": "atualizada em"}
    campos = '<dl class="ficha">' + "".join(f"<dt>{E(v)}</dt><dd>{E(h[k])}</dd>" for k, v in rot.items()) + "</dl>"
    evs = c.execute("""SELECT e.*, f.tipo, f.ident, f.titulo AS ft, f.status AS fst, f.licenca, f.url FROM evidencia e
                       LEFT JOIN fonte f ON f.id = e.fonte_id WHERE hipotese_id = ? ORDER BY ev_id""", (hid,)).fetchall()
    def verif(e):
        if e["origem"] != "publica":
            return "interna"
        return '<span class="carimbo go">ok</span>' if e["fst"] == "ok" else f'<span class="carimbo pend">{E(e["fst"] or "não verificada")}</span>'
    ev = _tabela(["id", "origem", "referência", "título", "verificação", "licença", "nota"],
                 [(E(e["ev_id"]), E(e["origem"]),
                   (f'<a href="{E(e["url"])}">{E(e["tipo"])}:{E(e["ident"])}</a>' if e["url"] else E(f"{e['tipo']}:{e['ident']}"))
                   if e["origem"] == "publica" else f"<code>{E(e['ref_interna'])}</code>",
                   E(e["ft"]), verif(e), E(e["licenca"]), E(e["nota"])) for e in evs])
    cr = _tabela(["critério", "valor", "evidências"], [(E(NOME_CRIT.get(x["nome"], x["nome"])), E(x["valor"]), E(x["evidencias"]))
                                                      for x in c.execute("SELECT * FROM criterio WHERE hipotese_id = ?", (hid,))])
    nv = c.execute("SELECT count(*) FROM hipotese_versao WHERE hipotese_id = ?", (hid,)).fetchone()[0]
    alert = "".join(f'<p class="sub">Alerta: {E(a)}</p>' for a in r["alertas"])
    hist = _rotulos_historico()
    ids = [k for k, v in hist.items() if (v or {}).get("hipotese") == hid]
    vered = {x["id"]: x["veredito"] for x in c.execute("SELECT id, veredito FROM experimento")}
    exps = ('<ul class="linha-tempo">' + "".join(f'<li><span class="quando"></span><span>{carimbo(vered.get(k))}</span>'
                                                 f'<div><a href="/experimento/{E(k)}">{E(k)}</a></div></li>' for k in ids) + "</ul>"
            if ids else '<p class="vazio">Nenhum experimento ligado a esta hipótese.</p>')
    return (f'<div class="cabeca">{faixa(r)}<span class="estado">{E(h["status"])}</span></div>{LEGENDA}{alert}{campos}'
            f'<h2>Experimentos desta hipótese</h2>{exps}'
            f'<h2>Critérios</h2>{cr}<h2>Evidências</h2>{ev}<p class="vazio">{nv} versão(ões) registradas.</p>')


def _avaliacao(c):
    conc = _ultimas_conclusoes(c)
    lin = []
    for eid, x in conc.items():
        a = x["avaliacao"]
        est, enc, ic = a.get("estabilidade") or {}, a.get("encaminhamento") or {}, a.get("ic95_alfa") or [None, None]
        pf = est.get("por_fonte") or {}
        fr = (a.get("fragilidade") or {}).get("k")
        lin.append((f'<a href="/experimento/{E(eid)}">{E(eid)}</a>', carimbo(x["veredito"]), nivel(a.get("nivel")),
                    f'{_n(a.get("alfa_ordinal"))} <span class="estado">({_n(ic[0])} a {_n(ic[1])})</span>',
                    f'{_n(est.get("frac_igual"))} <span class="estado">(rótulos {_n(pf.get("rotulos"))} · unidades {_n(pf.get("unidades"))})</span>',
                    E(fr if fr is not None else "> 30"), destino(enc.get("destino")), E(enc.get("limite") or "")))
    h = _tabela(["experimento", "veredito", "evidência", "α ordinal (IC 95%)", "estabilidade", "fragilidade", "destino", "limite"], lin)
    resto = [e for e in c.execute("SELECT id, veredito FROM experimento WHERE veredito IS NOT NULL ORDER BY selado_em DESC") if e["id"] not in conc]
    if resto:
        h += ('<p class="estado">Decididos por regra selada sobre números calculados, sem rótulos de juiz: '
              + ", ".join(f'<a href="/experimento/{E(e["id"])}">{E(e["id"])}</a>' for e in resto) + ".</p>")
    js = _juizes()
    plano = av.planejar_juizes(js, familia_atual="claude")
    h += "<h2>Juízes</h2>" + _tabela(["juiz", "família", "tipo", "onde", "situação"],
                                     [(E(j["id"]), E(j["familia"]), E(j["tipo"]), "local" if j.get("local") else "sessão do agente",
                                       "autorizado" if j.get("autorizado") else "requer autorização") for j in js])
    if plano["pendentes_autorizacao"]:
        h += ('<p class="estado">Com um juiz de outra família autorizado, as conclusões podem subir de “mesmo juiz” para '
              '“juízes de famílias diferentes”. Nada roda sem a sua autorização.</p>')
    L = av.LIMIARES
    h += ("<h2>Como o encaminhamento decide</h2><ul>"
          f"<li><strong>Autônomo</strong> quando estabilidade ≥ {_n(L['estabilidade'])}, α ≥ {_n(L['alfa'], 3)} e fragilidade &gt; {L['fragilidade']} trocas.</li>"
          "<li><strong>Escalar</strong> para outro método automático (mais passadas, juiz de outra família autorizado) quando um desses falha.</li>"
          "<li><strong>Humano</strong> só por exigência externa, risco alto sem verificador determinístico, ou ambiguidade sem método automático restante. "
          "Nesse caso, só os itens críticos (os que viram a decisão) vão para você.</li></ul>"
          '<p class="estado">Duas passadas do mesmo modelo medem consistência, não correção: nunca contam como validação independente.</p>')
    return h


def _simples(c, sql, cab):
    return _tabela(cab, [[E(v) for v in r] for r in c.execute(sql).fetchall()])


ROTAS = {
    "/fontes": ("Fontes", "SELECT tipo, ident, titulo, ano, licenca, status, verificada_em FROM fonte ORDER BY tipo, ident",
                ["tipo", "identificador", "título", "ano", "licença", "status", "verificada em"]),
    "/runs": ("Runs", "SELECT versao, modelo, status, reprovados, alerta, passos, run_id FROM run ORDER BY versao, modelo, status",
              ["versão", "modelo", "status", "reprovou em", "alerta", "passos", "run"]),
    "/jobs": ("Jobs", "SELECT id, tipo, status, tentativas, erro, criado_em, terminado_em FROM job ORDER BY id DESC LIMIT 100",
              ["id", "tipo", "status", "tentativas", "erro", "criado", "terminado"]),
    "/eventos": ("Eventos", "SELECT quando, tipo, sujeito, detalhe FROM evento ORDER BY id DESC LIMIT 200",
                 ["quando", "tipo", "sujeito", "detalhe"]),
}


def pagina(c, rota):
    """(status HTTP, corpo). /saude devolve JSON."""
    if rota == "/saude":
        return 200, json.dumps({"schema": c.execute("PRAGMA user_version").fetchone()[0],
                                "jobs": {str(k): n for k, n in c.execute("SELECT status, count(*) FROM job GROUP BY status")},
                                "fontes": c.execute("SELECT count(*) FROM fonte").fetchone()[0],
                                "hipoteses": c.execute("SELECT count(*) FROM hipotese").fetchone()[0],
                                "ultimo_evento": (c.execute("SELECT quando FROM evento ORDER BY id DESC LIMIT 1").fetchone() or [None])[0]})
    if rota == "/":
        corpo, sub = _mesa(c)
        return 200, _pag("Mesa", corpo, rota, sub)
    if rota == "/experimentos":
        return 200, _pag("Experimentos", _lista_experimentos(c), rota,
                         "Cada experimento foi selado antes de rodar; o veredito é o registrado, sem reinterpretação.")
    m = re.fullmatch(r"/experimento/([\w.-]+)", rota)
    if m:
        corpo = _experimento(c, m[1])
        return (404, _pag("Não encontrado", "", rota)) if corpo is None else (200, _pag(m[1], corpo, rota))
    if rota == "/comparativo":
        from . import falhas
        cab = ["versão", "modelo", "status", "n", "com trajetória", "duração min (mediana)", "execuções", "reexec. após edição",
               "ciclos completos", "validação final", "erros", "nota"]
        lin = [[E(x[k]) for k in ("versao", "modelo", "status", "n", "n_com_trajetoria", "duracao_min_mediana", "execucoes_mediana",
                                  "reexecucoes_apos_edicao_mediana", "ciclos_completos_mediana", "frac_validacao_final", "erros_mediana")]
               + ["evidência limitada" if x["evidencia_limitada"] else ""] for x in falhas.comparar(c)]
        return 200, _pag("Comparativo mecânico", _tabela(cab, lin), rota, "Contagens mecânicas das trajetórias; não é diagnóstico.")
    if rota == "/hipoteses":
        return 200, _pag("Hipóteses", _hipoteses(c), rota, "Triagem pelos 6 critérios. Não há probabilidade de Hard: o M9 deu NO-GO.")
    m = re.fullmatch(r"/hipotese/([\w.-]+)", rota)
    if m:
        corpo = _hipotese(c, m[1])
        return (404, _pag("Não encontrada", "", rota)) if corpo is None else (200, _pag(f"Hipótese {m[1]}", corpo, rota))
    if rota == "/avaliacao":
        return 200, _pag("Avaliação", _avaliacao(c), rota,
                         "Conclusões avaliadas por métodos automáticos. Você só é chamado por exigência externa, risco alto "
                         "ou ambiguidade que esses métodos não resolvem.")
    if rota == "/gates":
        lin = [(E(g["nome"]), E(g["hipotese"]), carimbo(g["veredito"]) if g["veredito"] else "–", E(g["status"]), E(g["problemas"]), E(g["avisos"]))
               for g in c.execute("SELECT * FROM gate ORDER BY importado_em, nome")]
        return 200, _pag("Gates", _tabela(["gate", "pergunta", "veredito", "status", "problemas", "avisos"], lin), rota)
    if rota in ROTAS:
        t, sql, cab = ROTAS[rota]
        return 200, _pag(t, _simples(c, sql, cab), rota)
    return 404, _pag("Não encontrada", "", rota)


def revisao_get(rota, params, pasta=EXP_M8):
    from . import revisao as rv
    r = rv.Revisao(pasta)
    nome = Path(pasta).name
    troca = ", ".join(f'<a href="/revisao{"" if n == "X-M8-busca" else "?exp=" + n}">{E(n)}</a>' for n in sorted(REVISAVEIS) if n != nome)
    sub = (f"Julgamento cego de relevância em <strong>{E(nome)}</strong>: o sistema de origem e a nota do agente ficam escondidos."
           + (f" Outro conjunto: {troca}." if troca else ""))
    if rota == "/revisao":
        return 200, _pag("Revisão cega", r.pagina_lista(params.get("filtro", "amostra"), params.get("consulta")), rota, sub)
    chave = rota[len("/revisao/"):]
    if chave not in r.pool:
        return 404, _pag("Não encontrada", "", rota)
    return 200, _pag("Revisão cega", r.pagina_item(chave), rota, sub)


def revisao_post(rota, campos, pasta=EXP_M8):
    """Grava a nota e devolve o próximo item a revisar (ou a lista)."""
    from . import revisao as rv
    r = rv.Revisao(pasta)
    r.salvar(rota[len("/revisao/"):], campos.get("nota", ""), (campos.get("revisor") or "humano")[:40])
    r.exportar_final()
    prox = r.proximo()
    return f"/revisao/{prox}" if prox else "/revisao"


def servir(caminho_db, porta=8765):
    from urllib.parse import parse_qs, urlsplit

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            u = urlsplit(self.path)
            orig = self.headers.get("Origin")
            if not u.path.startswith("/revisao/") or (orig and orig != f"http://127.0.0.1:{porta}"):
                self.send_response(403); self.end_headers(); return
            n = int(self.headers.get("Content-Length") or 0)
            campos = {k: v[0] for k, v in parse_qs(self.rfile.read(min(n, 10000)).decode()).items()}
            pasta = pasta_revisao({k: v[0] for k, v in parse_qs(u.query).items()})
            if pasta is None:
                self.send_response(404); self.end_headers(); return
            try:
                destino = revisao_post(u.path, campos, pasta=pasta)
                if "exp=" in (u.query or ""):
                    destino += ("&" if "?" in destino else "?") + u.query
                self.send_response(303); self.send_header("Location", destino); self.end_headers()
            except ValueError as e:
                self.send_response(400); self.end_headers(); self.wfile.write(html.escape(str(e)).encode())

        def do_GET(self):
            u = urlsplit(self.path)
            if u.path == "/revisao" or u.path.startswith("/revisao/"):
                ps = {k: v[0] for k, v in parse_qs(u.query).items()}
                pasta = pasta_revisao(ps)
                st, corpo = (404, "exp desconhecido") if pasta is None else revisao_get(u.path, ps, pasta=pasta)
                self.send_response(st); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
                self.wfile.write(corpo.encode()); return
            c = db.conectar(caminho_db)  # conexão por requisição (sqlite3 não compartilha entre threads)
            try:
                st, corpo = pagina(c, u.path)
            finally:
                c.close()
            self.send_response(st)
            self.send_header("Content-Type", "application/json" if self.path == "/saude" else "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(corpo.encode())

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", porta), H)
    print(f"HardLab em http://127.0.0.1:{porta}")
    srv.serve_forever()
