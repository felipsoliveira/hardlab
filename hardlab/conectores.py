"""Conectores de busca (M2): cada um devolve registros normalizados {ids, titulo, ano, natureza, url, resumo, licenca}.

Só APIs públicas gratuitas e documentadas. O `get(url) -> bytes` é injetável (testes) e o padrão é avaliador._get
(timeout, espera em 429/503). `cacheado` guarda respostas no SQLite. Nada aqui interpreta ciência: só metadados.
"""
import json
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET

from . import db
from . import conhecimento as kb
from .ponte import av

Q = urllib.parse.quote
UA_MAILTO = ""  # ponytail: Crossref/OpenAlex aceitam mailto para o "polite pool"; preencher se o volume crescer
CONECTORES = ("arxiv", "openalex", "crossref", "semanticscholar", "europepmc")
PRIVADO = re.compile(r"(/home/|~/|file:|\\)")


def _limpo(s):
    return " ".join(re.sub(r"<[^>]+>", " ", str(s or "")).split()) or None


def _arxiv_de_doi(ids):
    d = ids.get("doi") or ""
    if d.lower().startswith("10.48550/arxiv."):
        ids["arxiv"] = d[len("10.48550/arxiv."):]
    return ids


def _registro(ids, titulo, ano, natureza, url=None, resumo=None, licenca=None):
    ids = _arxiv_de_doi({k: kb.normalizar(k, v) for k, v in ids.items() if v})
    return {"ids": ids, "titulo": _limpo(titulo), "ano": ano, "natureza": natureza, "url": url, "resumo": _limpo(resumo),
            "licenca": licenca}


def _oa_resumo(inv):
    if not inv:
        return None
    pos = sorted((p, w) for w, ps in inv.items() for p in ps)
    return " ".join(w for _, w in pos)


def _arxiv(consulta, n, pagina, get):
    termos = " AND ".join("all:" + w for w in consulta.split())
    url = f"https://export.arxiv.org/api/query?search_query={Q(termos)}&start={(int(pagina) - 1) * n}&max_results={n}"
    regs = []
    for e in ET.fromstring(get(url)).iter(av.ATOM + "entry"):
        aid = re.sub(r"v\d+$", "", (e.findtext(av.ATOM + "id") or "").rsplit("/abs/", 1)[-1])
        doi = e.findtext("{http://arxiv.org/schemas/atom}doi")
        regs.append(_registro({"arxiv": aid, "doi": doi}, e.findtext(av.ATOM + "title"),
                              (e.findtext(av.ATOM + "published") or "")[:4] or None,
                              "periodico" if doi else "preprint", f"https://arxiv.org/abs/{aid}", e.findtext(av.ATOM + "summary")))
    return url, regs, int(pagina) + 1


def _openalex(consulta, n, pagina, get):
    url = f"https://api.openalex.org/works?search={Q(consulta)}&per-page={n}&page={int(pagina)}"
    regs = []
    for w in json.loads(get(url)).get("results") or []:
        ids = w.get("ids") or {}
        src = ((w.get("primary_location") or {}).get("source") or {}).get("type")
        tipo = w.get("type")
        nat = ("preprint" if tipo == "preprint" or src == "repository" else "dataset" if tipo == "dataset" else
               "anais" if src == "conference" else "periodico" if src == "journal" else "outro")
        regs.append(_registro({"openalex": w.get("id"), "doi": w.get("doi"), "pmid": ids.get("pmid"), "pmcid": ids.get("pmcid")},
                              w.get("display_name"), w.get("publication_year"), nat, w.get("doi") or w.get("id"),
                              _oa_resumo(w.get("abstract_inverted_index"))))
    return url, regs, int(pagina) + 1


NAT_CROSSREF = {"journal-article": "periodico", "proceedings-article": "anais", "posted-content": "preprint", "dataset": "dataset",
                "book-chapter": "livro", "report": "relatorio"}


def _crossref(consulta, n, pagina, get):
    url = f"https://api.crossref.org/works?query={Q(consulta)}&rows={n}&offset={(int(pagina) - 1) * n}"
    regs = []
    for it in (json.loads(get(url)).get("message") or {}).get("items") or []:
        ano = ((it.get("issued") or {}).get("date-parts") or [[None]])[0][0]
        regs.append(_registro({"doi": it.get("DOI")}, (it.get("title") or [None])[0], ano, NAT_CROSSREF.get(it.get("type"), "outro"),
                              f"https://doi.org/{it.get('DOI')}", it.get("abstract"), ((it.get("license") or [{}])[0]).get("URL")))
    return url, regs, int(pagina) + 1


def _s2(consulta, n, pagina, get):
    url = (f"https://api.semanticscholar.org/graph/v1/paper/search?query={Q(consulta)}&limit={n}&offset={(int(pagina) - 1) * n}"
           "&fields=title,year,externalIds,abstract,publicationTypes,venue,url")
    regs = []
    for p in json.loads(get(url)).get("data") or []:
        x, tipos = p.get("externalIds") or {}, p.get("publicationTypes") or []
        pmc = x.get("PubMedCentral")
        ids = {"s2": p.get("paperId"), "doi": x.get("DOI"), "arxiv": x.get("ArXiv"), "pmid": x.get("PubMed"),
               "pmcid": f"PMC{pmc}" if pmc and str(pmc).isdigit() else pmc}
        nat = ("periodico" if "JournalArticle" in tipos else "anais" if "Conference" in tipos else
               "dataset" if "Dataset" in tipos else "preprint" if x.get("ArXiv") else "outro")
        regs.append(_registro(ids, p.get("title"), p.get("year"), nat, p.get("url"), p.get("abstract")))
    return url, regs, int(pagina) + 1


def _epmc(consulta, n, pagina, get):
    cursor = "*" if str(pagina) in ("1", "*") else str(pagina)  # Europe PMC pagina por cursorMark
    url = (f"https://www.ebi.ac.uk/europepmc/webservices/rest/search?query={Q(consulta)}&format=json&pageSize={n}"
           f"&cursorMark={Q(cursor)}&resultType=core")
    js = json.loads(get(url))
    regs = []
    for r in (js.get("resultList") or {}).get("result") or []:
        ids = {"pmid": r.get("pmid"), "pmcid": r.get("pmcid"), "doi": r.get("doi")}
        if not any(ids.values()) and r.get("id") and r.get("source"):
            ids = {"europepmc": f"{r['source']}:{r['id']}"}
        pt = " ".join([str(r.get("pubType") or "")] + list((r.get("pubTypeList") or {}).get("pubType") or [])).lower()
        nat = "preprint" if r.get("source") == "PPR" else "periodico" if ("journal" in pt or "research-article" in pt) else "outro"
        regs.append(_registro(ids, str(r.get("title") or "").rstrip(".") or None, r.get("pubYear"), nat,
                              f"https://europepmc.org/article/{r.get('source')}/{r.get('id')}", r.get("abstractText"), r.get("license")))
    return url, regs, js.get("nextCursorMark")


_BUSCA = {"arxiv": _arxiv, "openalex": _openalex, "crossref": _crossref, "semanticscholar": _s2, "europepmc": _epmc}


def buscar(conector, consulta, n, pagina, get):
    """{registros, rejeitados, url, proxima}. Rejeita registro sem título ou sem identificador (contado, não guardado)."""
    if conector not in _BUSCA:
        raise ValueError(f"conector desconhecido: {conector}")
    url, regs, prox = _BUSCA[conector](consulta, int(n), pagina, get)
    bons = [r for r in regs if r["titulo"] and r["ids"]]
    return {"registros": bons, "rejeitados": len(regs) - len(bons), "url": url, "proxima": prox}


def consultar(tipo, ident, get):
    """Verificação por identificador: (titulo, ano, licenca, extra, url). Tipos novos aqui; os antigos no avaliador."""
    if tipo == "openalex":
        w = json.loads(get(f"https://api.openalex.org/works/{Q(ident)}"))
        return (w.get("display_name"), w.get("publication_year"), (w.get("primary_location") or {}).get("license"),
                {"tipo": w.get("type")}, f"https://openalex.org/{ident}")
    if tipo in ("pmid", "pmcid", "europepmc"):
        src, _, i = str(ident).partition(":")
        q = (f"EXT_ID:{ident} AND SRC:MED" if tipo == "pmid" else f"PMCID:{ident}" if tipo == "pmcid" else f"EXT_ID:{i} AND SRC:{src}")
        js = json.loads(get(f"https://www.ebi.ac.uk/europepmc/webservices/rest/search?query={Q(q)}&format=json&resultType=core"))
        rs = (js.get("resultList") or {}).get("result") or []
        if not rs:
            raise av.NaoEncontrado(ident)
        r = rs[0]
        return r.get("title"), r.get("pubYear"), r.get("license"), {"fonte": r.get("source")}, f"https://europepmc.org/search?query={Q(q)}"
    if tipo == "s2":
        p = json.loads(get(f"https://api.semanticscholar.org/graph/v1/paper/{Q(ident)}?fields=title,year,url"))
        return p.get("title"), p.get("year"), None, {}, p.get("url")
    return av._consultar(tipo, ident, get)


def cacheado(c, get, ttl_s):
    """get com cache no SQLite (só respostas bem-sucedidas). ttl_s=0 desliga."""
    def g(url):
        if ttl_s > 0:
            r = c.execute("SELECT quando, corpo FROM cache_http WHERE url = ?", (url,)).fetchone()
            if r and time.time() - r["quando"] < ttl_s:
                return bytes(r["corpo"])
        corpo = get(url)
        c.execute("INSERT OR REPLACE INTO cache_http VALUES (?, ?, ?)", (url, time.time(), corpo))
        return corpo
    return g


def agendar(c, consulta, conector, n, intervalo_h):
    if conector not in _BUSCA:
        raise ValueError(f"conector desconhecido: {conector}")
    if PRIVADO.search(consulta):
        raise ValueError("consulta com caminho local: conteúdo interno não sai do host")
    c.execute("""INSERT INTO agenda (consulta, conector, n, intervalo_h, proxima) VALUES (?, ?, ?, ?, ?)
                 ON CONFLICT (consulta, conector) DO UPDATE SET n = excluded.n, intervalo_h = excluded.intervalo_h, ativa = 1""",
              (consulta, conector, int(n), float(intervalo_h), time.time()))
    db.evento(c, "busca_agendada", conector, consulta=consulta, intervalo_h=intervalo_h)


def disparar_agendadas(c, agora=None):
    from . import fila  # import tardio: fila importa este módulo
    agora = time.time() if agora is None else agora
    ids = []
    for a in c.execute("SELECT * FROM agenda WHERE ativa = 1 AND proxima <= ?", (agora,)).fetchall():
        ids.append(fila.enfileirar(c, "buscar", {"consulta": a["consulta"], "fonte": a["conector"], "n": a["n"], "agenda": a["id"]}))
        c.execute("UPDATE agenda SET proxima = ? WHERE id = ?", (agora + a["intervalo_h"] * 3600, a["id"]))
    return ids
