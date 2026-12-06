"""Base de conhecimento: fontes deduplicadas e versionadas, hipóteses versionadas e triagem (reusa avaliador.triar)."""
import hashlib
import json
import os
import re
from pathlib import Path

from . import db
from .ponte import av

MICRO1 = Path(os.environ.get("HARDLAB_WORKSPACE", ".")).resolve()
OBRIGATORIOS = ("competencia", "dificuldade", "dados", "oracle", "verificacao")
# Ficha da missão: 15 campos obrigatórios. Os 5 de cima saem dela (competencia, motivo_dificuldade, dados_publicos, oracle,
# validacao_independente) quando não vêm no topo.
CAMPOS_FICHA = ("problema", "referencias", "competencia", "motivo_dificuldade", "dados_publicos", "licencas", "ferramentas",
                "recursos_estimados", "oracle", "validacao_independente", "baseline", "controle_negativo", "riscos",
                "evidencias_dificuldade", "proximo_experimento")
DA_FICHA = {"competencia": "competencia", "dificuldade": "motivo_dificuldade", "dados": "dados_publicos", "oracle": "oracle",
            "verificacao": "validacao_independente"}
EIXOS = {"plausibilidade": {"alta", "media", "baixa", "desconhecida"}, "verificabilidade": {"alta", "media", "baixa", "desconhecida"},
         "custo": {"baixo", "medio", "alto", "desconhecido"}, "dificuldade_observada": {"alta", "media", "baixa", "desconhecida"}}
PROIBIDO = re.compile(r"(^|_)(prob|probabilidade|probability|chance|odds|likelihood_hard)($|_)", re.I)  # sem modelo estatístico e dados, não há probabilidade de Hard


def _validar_ficha(h):
    """Lista de campos faltando; ValueError para o que é proibido (probabilidade, vocabulário fora dos eixos, ref inexistente)."""
    f = h.get("ficha")
    if f is None:
        return list(CAMPOS_FICHA)
    def chaves(o):
        if isinstance(o, dict):
            for k, v in o.items():
                yield k
                yield from chaves(v)
    ruins = [k for k in chaves(f) if PROIBIDO.search(k)]
    if ruins:
        raise ValueError(f"{h['id']}: campo de probabilidade sem modelo estatístico: {ruins}")
    cl = f.get("classificacao") or {}
    for eixo, ok in EIXOS.items():
        if cl.get(eixo) not in ok:
            raise ValueError(f"{h['id']}: classificacao.{eixo} = {cl.get(eixo)!r} (use {sorted(ok)})")
    evs = {e.get("id") for e in h.get("evidencias") or []}
    fora = [r for r in f.get("referencias") or [] if r not in evs]
    if fora:
        raise ValueError(f"{h['id']}: referencias sem evidência correspondente: {fora}")
    return [k for k in CAMPOS_FICHA if not f.get(k)]


def normalizar(tipo, ref):
    r = str(ref).strip()
    if tipo == "doi":
        return re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", r, flags=re.I).lower()
    if tipo == "arxiv":
        return re.sub(r"v\d+$", "", re.sub(r"^(arxiv:|https?://arxiv\.org/abs/)", "", r, flags=re.I))
    if tipo == "pdb":
        return r.upper()
    if tipo == "github":
        return re.sub(r"^https://github\.com/", "", r, flags=re.I).strip("/").lower()
    if tipo == "openalex":
        return re.sub(r"^https://openalex\.org/", "", r, flags=re.I)
    if tipo == "pmid":
        return re.sub(r"^https?://pubmed\.ncbi\.nlm\.nih\.gov/", "", r).strip("/")
    if tipo == "pmcid":
        r = re.sub(r"^https?://www\.ncbi\.nlm\.nih\.gov/pmc/articles/", "", r).strip("/").upper()
        return f"PMC{r}" if r.isdigit() else r
    if tipo == "s2":
        return r.lower()
    if tipo == "zenodo":
        return re.sub(r"^https://zenodo\.org/records?/", "", r)
    return r


FORMATO = {"doi": r"10\.\d{4,9}/\S+", "arxiv": r"\d{4}\.\d{4,5}|[a-z-]+(\.[A-Z]{2})?/\d{7}", "pmid": r"\d{1,9}",
           "pmcid": r"PMC\d+", "openalex": r"W\d+", "s2": r"[0-9a-f]{40}", "zenodo": r"\d+", "pdb": r"[0-9][A-Z0-9]{3}",
           "github": r"[\w.-]+/[\w.-]+", "europepmc": r"[A-Z]+:[\w.-]+", "url": r"https://\S+"}
# arXiv-DOI (10.48550/arxiv.*) fica logo depois do id arXiv: o primário de um preprint é o arXiv
PRIORIDADE = ("doi", "arxiv", "arxivdoi", "pmid", "pmcid", "zenodo", "pdb", "github", "openalex", "s2", "europepmc", "url")
NATUREZA_PADRAO = {"arxiv": "preprint", "zenodo": "dataset", "pdb": "estrutura", "github": "repositorio"}


def _validar(tipo, ident):
    if tipo not in FORMATO:
        raise ValueError(f"tipo de identificador desconhecido: {tipo}")
    if tipo in av.TIPOS_PUBLICOS:
        motivo = av._recusa({"origem": "publica", "tipo": tipo, "ref": ident})
        if motivo:
            raise ValueError(f"{tipo}:{ident}: {motivo}")
    if not re.fullmatch(FORMATO[tipo], ident) or ".." in ident:
        raise ValueError(f"{tipo}:{ident}: formato inválido")


def _rank(tipo, ident):
    t = "arxivdoi" if tipo == "doi" and ident.startswith("10.48550/arxiv.") else tipo
    return PRIORIDADE.index(t)


def achar(c, tipo, ref):
    r = c.execute("SELECT fonte_id FROM fonte_ident WHERE tipo = ? AND ident = ?", (tipo, normalizar(tipo, ref))).fetchone()
    return r[0] if r else None


def _fundir(c, fica, sai):
    for t in ("fonte_ident", "evidencia", "fonte_versao"):
        c.execute(f"UPDATE {t} SET fonte_id = ? WHERE fonte_id = ?", (fica, sai))
    c.execute("UPDATE OR IGNORE busca_resultado SET fonte_id = ? WHERE fonte_id = ?", (fica, sai))
    c.execute("DELETE FROM busca_resultado WHERE fonte_id = ?", (sai,))
    o = c.execute("SELECT * FROM fonte WHERE id = ?", (sai,)).fetchone()
    c.execute("""UPDATE fonte SET titulo = coalesce(titulo, ?), ano = coalesce(ano, ?), url = coalesce(url, ?),
                 natureza = coalesce(natureza, ?), resumo = coalesce(resumo, ?), licenca = coalesce(licenca, ?) WHERE id = ?""",
              (o["titulo"], o["ano"], o["url"], o["natureza"], o["resumo"], o["licenca"], fica))
    c.execute("DELETE FROM fonte WHERE id = ?", (sai,))
    db.evento(c, "fontes_fundidas", str(fica), removida=sai, ident=f"{o['tipo']}:{o['ident']}")


def upsert_registro_novo(c, r):
    """(fonte_id, criada?) de um registro {ids, titulo, ano, natureza, url, resumo, licenca}.

    Deduplica por QUALQUER identificador normalizado; se o registro liga fontes já existentes, funde na de menor id
    (evidências, versões e resultados de busca são reapontados). Metadados existentes não são sobrescritos.
    """
    ids = {t: normalizar(t, v) for t, v in (r.get("ids") or {}).items() if v}
    if not ids:
        raise ValueError("registro sem identificador")
    for t, i in ids.items():
        _validar(t, i)
    with db.tx(c):
        achados = sorted({x[0] for t, i in ids.items()
                          for x in c.execute("SELECT fonte_id FROM fonte_ident WHERE tipo = ? AND ident = ?", (t, i))})
        nova = not achados
        if nova:
            t, i = min(ids.items(), key=lambda x: _rank(*x))
            fid = c.execute("INSERT INTO fonte (tipo, ident, criada_em) VALUES (?, ?, ?)", (t, i, db.agora())).lastrowid
        else:
            fid = achados[0]
            for sai in achados[1:]:
                _fundir(c, fid, sai)
        for t, i in ids.items():
            c.execute("INSERT OR IGNORE INTO fonte_ident VALUES (?, ?, ?)", (t, i, fid))
        t, i = min(((x["tipo"], x["ident"]) for x in c.execute("SELECT tipo, ident FROM fonte_ident WHERE fonte_id = ?", (fid,))),
                   key=lambda x: _rank(*x))
        nat = r.get("natureza") or NATUREZA_PADRAO.get(t)
        c.execute("""UPDATE fonte SET tipo = ?, ident = ?, titulo = coalesce(titulo, ?), ano = coalesce(ano, ?), url = coalesce(url, ?),
                     natureza = CASE WHEN natureza IS NULL OR natureza = 'outro' THEN coalesce(?, natureza) ELSE natureza END, resumo = coalesce(resumo, ?), licenca = coalesce(licenca, ?) WHERE id = ?""",
                  (t, i, r.get("titulo"), None if r.get("ano") is None else str(r.get("ano")), r.get("url"), nat,
                   r.get("resumo"), r.get("licenca"), fid))
    return fid, nova


def upsert_registro(c, r):
    return upsert_registro_novo(c, r)[0]


def upsert_fonte(c, tipo, ref, titulo=None, ano=None, url=None):
    """Compatível com o M1: um identificador só."""
    return upsert_registro(c, {"ids": {tipo: ref}, "titulo": titulo, "ano": ano, "url": url})


PALAVRA = re.compile(r"[a-zà-ú0-9]{3,}")
VAZIAS = set("the and for with from that this are was were using use our its into via than not but".split())


def _tokens(t):
    return [w for w in PALAVRA.findall(str(t or "").lower()) if w not in VAZIAS]


def consultar(c, texto, k=10):
    """Ranqueamento local TF-IDF (cosseno) sobre título+resumo das fontes guardadas. Só reordena o que já está na base."""
    import math
    from collections import Counter
    docs = [(r, Counter(_tokens(f"{r['titulo']} {r['resumo']}"))) for r in c.execute("SELECT id, tipo, ident, titulo, resumo FROM fonte")]
    if not docs:
        return []
    df = Counter(w for _, tf in docs for w in tf)
    idf = {w: math.log((1 + len(docs)) / (1 + n)) + 1 for w, n in df.items()}
    q = Counter(_tokens(texto))
    vq = {w: n * idf.get(w, 0) for w, n in q.items()}
    nq = math.sqrt(sum(v * v for v in vq.values())) or 1
    out = []
    for r, tf in docs:
        vd = {w: n * idf[w] for w, n in tf.items()}
        s = sum(vq.get(w, 0) * v for w, v in vd.items()) / (nq * (math.sqrt(sum(v * v for v in vd.values())) or 1))
        if s > 0:
            out.append({"id": r["id"], "tipo": r["tipo"], "ident": r["ident"], "titulo": r["titulo"], "score": round(s, 4)})
    return sorted(out, key=lambda x: -x["score"])[:k]


def metricas_pesquisa(c):
    um = lambda sql: c.execute(sql).fetchone()[0] or 0
    res, novas = um("SELECT count(*) FROM busca_resultado"), um("SELECT sum(novo) FROM busca_resultado")
    return {"fontes": um("SELECT count(*) FROM fonte"), "identificadores": um("SELECT count(*) FROM fonte_ident"),
            "buscas": um("SELECT count(*) FROM busca"), "resultados": res, "novas": novas, "deduplicados": res - novas,
            "rejeitados": um("SELECT sum(rejeitados) FROM busca"),
            "fusoes": um("SELECT count(*) FROM evento WHERE tipo = 'fontes_fundidas'"),
            "por_natureza": {k or "desconhecida": n for k, n in c.execute("SELECT natureza, count(*) FROM fonte GROUP BY 1")},
            "verificacao": {k or "nao_verificada": n for k, n in c.execute("SELECT status, count(*) FROM fonte GROUP BY 1")}}


def registrar_verificacao(c, fonte_id, status, titulo=None, ano=None, licenca=None, extra=None, url=None, motivo=None):
    """Atualiza a fonte; grava fonte_versao só quando status/metadados mudam. Falha de rede preserva os metadados anteriores."""
    f = c.execute("SELECT * FROM fonte WHERE id = ?", (fonte_id,)).fetchone()
    if status == "ok":
        meta = {"titulo": titulo, "ano": None if ano is None else str(ano), "licenca": licenca, "extra": extra or {}, "url": url}
    else:
        meta = {"titulo": f["titulo"], "ano": f["ano"], "licenca": f["licenca"], "extra": json.loads(f["extra"] or "{}"), "url": f["url"]}
    h = hashlib.sha256(json.dumps([status, meta], sort_keys=True, default=str).encode()).hexdigest()
    with db.tx(c):
        c.execute("""UPDATE fonte SET titulo = ?, ano = ?, licenca = ?, extra = ?, url = ?, status = ?, motivo = ?,
                     verificada_em = ?, hash = ? WHERE id = ?""",
                  (meta["titulo"], meta["ano"], meta["licenca"], json.dumps(meta["extra"], default=str), meta["url"],
                   status, motivo, db.agora(), h, fonte_id))
        if h != f["hash"]:
            c.execute("INSERT INTO fonte_versao (fonte_id, quando, status, meta, hash) VALUES (?, ?, ?, ?, ?)",
                      (fonte_id, db.agora(), status, json.dumps(meta, default=str), h))
            db.evento(c, "fonte_versao", f"{f['tipo']}:{f['ident']}", status=status)


def _ref_interna(ref):
    p = Path(str(ref or ""))
    if not ref or p.is_absolute() or ".." in p.parts or not (MICRO1 / p).exists():
        raise ValueError(f"ref interna precisa ser caminho existente relativo a {MICRO1}: {ref!r}")
    return p.as_posix()


def importar_hipoteses(c, arquivo, autor):
    """Importa um hipoteses.jsonl (formato do avaliador + ficha). Cada importação vira uma versão."""
    return importar_lista(c, av._ler_hipoteses(arquivo), autor)


def importar_lista(c, hipoteses, autor):
    ids = []
    for h in hipoteses:
        if not h.get("id"):
            raise ValueError("hipótese sem id")
        faltam = _validar_ficha(h)
        for col, campo in DA_FICHA.items():
            if not h.get(col) and h.get("ficha"):
                h[col] = h["ficha"].get(campo)
        faltam += [k for k in OBRIGATORIOS if not h.get(k) and DA_FICHA[k] not in faltam]
        status = "incompleta" if faltam else (h.get("status") or "proposta")
        with db.tx(c):
            c.execute("""INSERT INTO hipotese (id, titulo, competencia, dificuldade, dados, oracle, verificacao, status, autor,
                         atualizada_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET titulo = excluded.titulo,
                         competencia = excluded.competencia, dificuldade = excluded.dificuldade, dados = excluded.dados,
                         oracle = excluded.oracle, verificacao = excluded.verificacao, status = excluded.status,
                         autor = excluded.autor, atualizada_em = excluded.atualizada_em""",
                      (h["id"], h.get("titulo"), *(h.get(k) for k in OBRIGATORIOS), status, h.get("autor") or autor, db.agora()))
            c.execute("UPDATE hipotese SET ficha = ? WHERE id = ?", (json.dumps(h.get("ficha"), ensure_ascii=False) if h.get("ficha") else None, h["id"]))
            c.execute("DELETE FROM evidencia WHERE hipotese_id = ?", (h["id"],))
            c.execute("DELETE FROM criterio WHERE hipotese_id = ?", (h["id"],))
            for e in h.get("evidencias") or []:
                if e.get("origem") == "publica":
                    fid, ri = upsert_fonte(c, e.get("tipo"), e.get("ref")), None
                elif e.get("origem") == "interna":
                    fid, ri = None, _ref_interna(e.get("ref"))
                else:
                    raise ValueError(f"{h['id']}/{e.get('id')}: origem deve ser publica|interna")
                c.execute("INSERT INTO evidencia VALUES (?, ?, ?, ?, ?, ?)", (h["id"], e.get("id"), e["origem"], fid, ri, e.get("nota")))
            for nome, v in (h.get("criterios") or {}).items():
                c.execute("INSERT INTO criterio VALUES (?, ?, ?, ?, ?)",
                          (h["id"], nome, v.get("valor"), json.dumps(v.get("evidencias") or []), v.get("nota")))
            c.execute("INSERT INTO hipotese_versao (hipotese_id, quando, autor, snapshot) VALUES (?, ?, ?, ?)",
                      (h["id"], db.agora(), autor, json.dumps(h, ensure_ascii=False)))
            db.evento(c, "hipotese_importada", h["id"], status=status, autor=autor, faltam=faltam)
        ids.append(h["id"])
    return ids


def hipotese_dict(c, hid):
    """Reconstrói a hipótese no formato do registro, para avaliador.triar, e o mapa de verificações das fontes."""
    h = c.execute("SELECT * FROM hipotese WHERE id = ?", (hid,)).fetchone()
    evs = c.execute("""SELECT e.*, f.tipo, f.ident, f.status AS fst, f.licenca FROM evidencia e
                       LEFT JOIN fonte f ON f.id = e.fonte_id WHERE e.hipotese_id = ?""", (hid,)).fetchall()
    d = {"id": h["id"], "titulo": h["titulo"], "status": h["status"],
         "evidencias": [{"id": e["ev_id"], "origem": e["origem"], "tipo": e["tipo"], "ref": e["ident"] or e["ref_interna"]} for e in evs],
         "criterios": {r["nome"]: {"valor": r["valor"], "evidencias": json.loads(r["evidencias"])}
                       for r in c.execute("SELECT * FROM criterio WHERE hipotese_id = ?", (hid,))}}
    fs = {(hid, e["ev_id"]): {"status": e["fst"], "licenca": e["licenca"]} for e in evs if e["origem"] == "publica"}
    return d, fs


def triagem(c):
    return [av.triar(*hipotese_dict(c, r["id"])) for r in c.execute("SELECT id FROM hipotese ORDER BY id")]


# Perguntas fixas da base (cada linha aponta para a origem: gate, experimento, critério com evidência ou fonte).
PERGUNTAS = {
    "descartadas": ("Hipóteses/gates descartados e por quê",
                    """SELECT nome AS item, hipotese AS pergunta, veredito, caminho AS origem FROM gate WHERE veredito LIKE 'NO-GO%'
                       UNION ALL SELECT id, motivo, veredito, pasta FROM experimento WHERE veredito = 'NO-GO' ORDER BY 1"""),
    "baseline_falha": ("Problemas cujo baseline padrão falha, com evidência citada",
                       """SELECT c.hipotese_id AS hipotese, h.titulo, c.evidencias, c.nota FROM criterio c JOIN hipotese h ON h.id = c.hipotese_id
                          WHERE c.nome = 'baseline_padrao_falha' AND c.valor = 'sim' ORDER BY 1"""),
    "dados_verificaveis": ("Datasets e repositórios verificados ok, com licença",
                           """SELECT tipo, ident, titulo, licenca, url FROM fonte WHERE natureza IN ('dataset', 'repositorio') AND status = 'ok'
                              ORDER BY tipo, ident"""),
    "sem_experimento": ("Hipóteses ainda sem nenhum experimento decidido (competências não investigadas)",
                        """SELECT h.id AS hipotese, h.competencia, h.status FROM hipotese h WHERE NOT EXISTS (SELECT 1 FROM evidencia e
                           JOIN experimento x ON e.ref_interna LIKE '%' || x.id || '%' WHERE e.hipotese_id = h.id AND x.veredito IS NOT NULL)
                           ORDER BY 1"""),
    "fontes_nao_verificadas": ("Fontes citadas por hipóteses que não verificaram ok",
                               """SELECT DISTINCT f.tipo, f.ident, f.titulo, coalesce(f.status, 'nao_verificada') AS status FROM evidencia e
                                  JOIN fonte f ON f.id = e.fonte_id WHERE coalesce(f.status, '') != 'ok' ORDER BY 1, 2"""),
}


def perguntar(c, chave):
    if chave not in PERGUNTAS:
        raise ValueError(f"pergunta desconhecida: {chave} (use {', '.join(PERGUNTAS)})")
    return [dict(r) for r in c.execute(PERGUNTAS[chave][1])]
