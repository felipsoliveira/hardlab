"""Motor de descoberta (peças mecânicas, sem LLM).

- Registro de descartes: decisões negativas já tomadas (gates NO-GO + DECISAO/CONCLUSAO/RESUMO com veredito negativo),
  dados internos que nunca saem do host. `similares` avisa quando um candidato novo se parece com algo descartado
  (TF-IDF cosseno; LIMIAR fixo, decisão final humana).
- Sinais de dificuldade: regex sobre os resumos públicos. Cada sinal guarda a frase literal; é pista de leitura, não prova
  de que a tarefa seria difícil para agentes.
"""
import math
import re
from collections import Counter
from pathlib import Path

from . import db
from .conhecimento import _tokens

LIMIAR = 0.2
LIMIAR_NOVIDADE = 0.2
NEGATIVO = re.compile(r"NO-GO|descartad|n[ãa]o priorizar|invi[áa]vel|reprovad", re.I)
POSITIVO = re.compile(r"(?<!NO-)\bGO\b")
DECISAO = re.compile(r"decis|veredito|conclus|escolha", re.I)
NOMES = re.compile(r"^(DECISAO|CONCLUSAO|RESUMO)(?!-invalido).*\.md$", re.I)
PADROES = {
    "falha_silenciosa": r"\b(silently|without (any )?(warning|error)|converg\w* to (the |an |a )?(wrong|incorrect|spurious)|false convergence)",
    "tamanho_finito": r"\b(finite[- ]size|system[- ]size|box[- ]size|size[- ]dependen|thermodynamic limit)",
    "escolha_metodologica": r"\b(choice of (the )?(functional|basis|active space|force field|model|method|thermostat|parameters?)|(depend\w*|sensitiv\w*) (strongly )?(on|to) the choice)",
    "convergencia": r"\b(slow(ly)? converg|fail\w* to converge|not (fully )?converged|convergence (problems|issues|difficult))",
    "instabilidade_numerica": r"\b(numerical(ly)? (instabilit|unstable)|ill[- ]conditioned)",
    "identificabilidade": r"\b(non-?identifiab|practical(ly)? identifiab|sloppy|poorly constrained|cannot be (uniquely )?(determined|estimated))",
    "erro_estatistico": r"\b(autocorrelat|correlated samples|underestimat\w* (the )?(error|uncertaint))",
}
RX = {k: re.compile(v, re.I) for k, v in PADROES.items()}


def veredito(txt):
    """'negativo' | 'positivo' | None, lido só no título e nos ~600 caracteres do primeiro bloco de decisão.

    Palavras negativas no corpo (\"não constitui NO-GO\", \"fase encerrada\") não contam: a 1ª versão errou assim em 2/26.
    """
    linhas = txt.splitlines()
    titulo = next((l for l in linhas if l.startswith("#")), "")
    i = next((k for k, l in enumerate(linhas) if DECISAO.search(l) and not l.startswith("# ")), None)
    bloco = "\n".join(linhas[i:])[:600] if i is not None else ""
    if POSITIVO.search(bloco) and re.search(r"NO-GO", bloco):
        return "misto"  # ex.: GO para a direção, NO-GO para uma formulação: a parte negativa também é descarte
    for trecho in (titulo, bloco):
        neg, pos = NEGATIVO.search(trecho), POSITIVO.search(trecho)
        if neg and (not pos or neg.start() < pos.start()):
            return "negativo"
        if pos:
            return "positivo"
    return None


def _cauda(p):
    return tuple(Path(p).parts[-2:])


def importar_descartes(c, raizes):
    gates = {_cauda(r["caminho"]) for r in c.execute("SELECT caminho FROM gate")}
    with db.tx(c):
        for g in c.execute("SELECT caminho, hipotese, veredito FROM gate WHERE veredito LIKE 'NO-GO%'").fetchall():
            c.execute("INSERT OR REPLACE INTO descarte VALUES (?, ?, ?, ?, ?, ?)",
                      (g["caminho"], g["hipotese"], g["veredito"], g["veredito"], g["hipotese"], db.agora()))
        for raiz in raizes:
            for f in Path(raiz).rglob("*.md"):
                if not NOMES.match(f.name) or _cauda(f.parent) in gates or ".git" in f.parts:
                    continue
                txt = f.read_text(errors="replace")
                v = veredito(txt)
                if v not in ("negativo", "misto"):
                    continue
                tema = next((l.lstrip("# ").strip() for l in txt.splitlines() if l.startswith("#")), f.parent.name)
                linha = next(l for l in txt.splitlines() if NEGATIVO.search(l))
                c.execute("INSERT OR REPLACE INTO descarte VALUES (?, ?, ?, ?, ?, ?)",
                          (str(f), tema, "misto" if v == "misto" else NEGATIVO.search(linha).group(0), linha.strip()[:300],
                           f"{f.parent.name} {linha} {txt[:1500]}", db.agora()))
    return c.execute("SELECT count(*) FROM descarte").fetchone()[0]


def _cos(a, b, idf):
    va = {w: n * idf.get(w, 0) for w, n in a.items()}
    vb = {w: n * idf.get(w, 0) for w, n in b.items()}
    num = sum(va[w] * vb.get(w, 0) for w in va)
    den = math.sqrt(sum(v * v for v in va.values())) * math.sqrt(sum(v * v for v in vb.values()))
    return num / den if den else 0.0


def similares(c, texto, k=5):
    ds = c.execute("SELECT origem, tema, veredito, motivo, texto FROM descarte").fetchall()
    docs = [Counter(_tokens(d["texto"])) for d in ds]
    q = Counter(_tokens(texto))
    df = Counter(w for d in docs + [q] for w in d)
    idf = {w: math.log((1 + len(docs) + 1) / (1 + n)) + 1 for w, n in df.items()}
    out = [{"origem": d["origem"], "tema": d["tema"], "veredito": d["veredito"], "motivo": d["motivo"], "score": round(_cos(q, v, idf), 4)} for d, v in zip(ds, docs)]
    return sorted(out, key=lambda x: -x["score"])[:k]


def importar_tb_science(c, dados, origem):
    """Tarefas públicas do Terminal-Bench-Science (PRs com trials + propostas). Só dado público; tabela separada dos descartes."""
    linhas = []
    for p in dados.get("prs", []) + dados.get("fixes", []):
        t = p.get("trials") or {}
        linhas.append((f"tbs-pr-{p['number']}", "pr", p.get("title"), p.get("body") or "", p.get("state"), p.get("subfield"),
                       t.get("passed"), t.get("total"), p.get("url")))
    for p in dados.get("proposals", []):
        linhas.append((f"tbs-prop-{p['number']}", "proposta", p.get("title"), (p.get("body") or "")[:4000], p.get("status") or p.get("state"),
                       p.get("subfield"), None, None, p.get("url")))
    with db.tx(c):
        for l in linhas:
            c.execute("INSERT OR REPLACE INTO tarefa_publica VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      (*l, origem, dados.get("generated_at")))
    return c.execute("SELECT count(*) FROM tarefa_publica").fetchone()[0]


def novidade(c, texto, k=5):
    """Tarefas públicas mais parecidas com o candidato (TF-IDF cosseno sobre título + corpo). Score alto = provavelmente não é novo."""
    ts = c.execute("SELECT ident, tipo, titulo, corpo, estado, passou, trials, url FROM tarefa_publica").fetchall()
    docs = [Counter(_tokens(f"{t['titulo']} {t['titulo']} {t['corpo']}")) for t in ts]
    q = Counter(_tokens(texto))
    df = Counter(w for d in docs + [q] for w in d)
    idf = {w: math.log((1 + len(docs) + 1) / (1 + n)) + 1 for w, n in df.items()}
    out = [{"ident": t["ident"], "titulo": t["titulo"], "estado": t["estado"], "passou": t["passou"], "trials": t["trials"], "url": t["url"],
            "score": round(_cos(q, v, idf), 4)} for t, v in zip(ts, docs)]
    return sorted(out, key=lambda x: -x["score"])[:k]


def sinais(texto):
    out = []
    for frase in re.split(r"(?<=[.!?])\s+", texto or ""):
        for tipo, rx in RX.items():
            if rx.search(frase):
                out.append({"tipo": tipo, "frase": frase.strip()})
    return out


def extrair_sinais(c):
    fs = c.execute("SELECT id, resumo FROM fonte WHERE resumo IS NOT NULL AND length(resumo) > 0").fetchall()
    with db.tx(c):
        for f in fs:
            for s in sinais(f["resumo"]):
                c.execute("INSERT OR IGNORE INTO sinal VALUES (?, ?, ?)", (f["id"], s["tipo"], s["frase"]))
    return len(fs)


def ranking(c, k=30):
    rs = c.execute("""SELECT s.fonte_id, f.titulo, f.tipo, f.ident, count(DISTINCT s.tipo) AS tipos, group_concat(DISTINCT s.tipo) AS lista
                      FROM sinal s JOIN fonte f ON f.id = s.fonte_id GROUP BY s.fonte_id ORDER BY tipos DESC, count(*) DESC, s.fonte_id LIMIT ?""", (k,))
    return [dict(r) for r in rs]
