"""Registro de evidências: observações append-only com identidade de artefato (sha256), ambiente, custo e cronologia.

Contagem para posterior: por (eixo, tipo, artefato) vale só a última leitura registrada; ela conta se for GO/NO-GO,
tiver eixo, não for simulação e, no eixo dificuldade_observada, vier de execução real de agente.
Reanálise (origem preenchida) exige o mesmo artefato e nunca é réplica independente.
"""
import hashlib
import json
import platform
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from . import ativo, db, experimentos

RESULTADOS = ("GO", "NO-GO", "INCONCLUSIVO", "INVALIDO")
FONTES = ("experimento", "agente_real", "simulacao")
RAIZ = Path(__file__).resolve().parents[1]


def eixo_legado(criterio, tipo):
    """Mapa explícito do histórico antigo para os cinco eixos. None = fora dos eixos ou proxy ambíguo."""
    if criterio == "dados_disponiveis" and tipo == "licenca_dados":
        return "licenca"  # X-H4-licenca 1-3 testaram a licença do artigo, não a disponibilidade dos dados
    return criterio if criterio in ativo.EIXOS else None  # 'dificuldade' (gates 6-9) é proxy por baseline, sem agentes


def ambiente():
    def git(*a):
        r = subprocess.run(["git", *a], cwd=RAIZ, capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else None
    return {"commit": git("rev-parse", "HEAD"), "hardlab_sujo": bool(git("status", "--porcelain", "--", "hardlab")),
            "python": sys.version.split()[0], "plataforma": platform.platform()}


def custo(c, exp_id):
    r = c.execute("""SELECT count(*) n, sum(parede_s) parede_s, sum(cpu_s) cpu_s, max(maxrss_kb) maxrss_kb
                     FROM execucao WHERE experimento_id = ?""", (exp_id,)).fetchone()
    return dict(r)


def registrar_observacao(c, experimento_id, resultado_validado, *, artefato_sha, eixo=None, tipo=None, fonte="experimento",
                         resultado_bruto=None, origem=None, hipotese=None, candidato=None, competencia=None, motivo=None, extra=None):
    if resultado_validado not in RESULTADOS:
        raise ValueError(f"resultado inválido: {resultado_validado}")
    if eixo is not None and eixo not in ativo.EIXOS:
        raise ValueError(f"eixo fora do vocabulário {ativo.EIXOS}: {eixo}")
    if fonte not in FONTES:
        raise ValueError(f"fonte inválida: {fonte}")
    if not artefato_sha:
        raise ValueError("artefato_sha é obrigatório: sem identidade do artefato não há como evitar contagem dupla")
    if c.execute("SELECT 1 FROM experimento WHERE id = ?", (experimento_id,)).fetchone() is None:
        raise ValueError(f"experimento desconhecido: {experimento_id}")
    if origem is not None:
        o = c.execute("SELECT artefato_sha FROM observacao WHERE id = ?", (origem,)).fetchone()
        if o is None or o["artefato_sha"] != artefato_sha:
            raise ValueError("reanálise (origem) tem de ser do mesmo artefato; coleta nova não leva origem")
    visto = c.execute("SELECT 1 FROM observacao WHERE artefato_sha = ? AND eixo IS ? AND tipo IS ?", (artefato_sha, eixo, tipo)).fetchone()
    nao = ([] if eixo else ["sem eixo"]) + (["simulação não é observação"] if fonte == "simulacao" else []) + (
        ["dificuldade exige execução real de agente"] if eixo == "dificuldade_observada" and fonte != "agente_real" else [])
    campos = {"experimento_id": experimento_id, "eixo": eixo, "tipo": tipo, "fonte": fonte, "artefato_sha": artefato_sha,
              "resultado_bruto": resultado_bruto, "resultado_validado": resultado_validado, "origem": origem,
              "independente": int(origem is None and not visto), "hipotese": hipotese, "nao_atualiza": nao}
    conteudo = json.dumps({**campos, "candidato": candidato, "competencia": competencia, "motivo": motivo, "extra": extra,
                           "ambiente": ambiente(), "custo": custo(c, experimento_id)}, ensure_ascii=False, sort_keys=True)
    cur = c.execute("""INSERT INTO observacao (sha, experimento_id, eixo, tipo, fonte, artefato_sha, resultado_bruto, resultado_validado,
                       origem, independente, hipotese, nao_atualiza, conteudo, criada_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (hashlib.sha256(conteudo.encode()).hexdigest(), *[campos[k] for k in list(campos)[:-1]],
                     json.dumps(nao, ensure_ascii=False), conteudo, db.agora()))
    db.evento(c, "observacao_registrada", experimento_id, id=cur.lastrowid, resultado=resultado_validado, independente=campos["independente"])
    return cur.lastrowid


def _quando_decidido(c, exp_id):
    r = c.execute("SELECT quando FROM evento WHERE tipo = 'experimento_decidido' AND sujeito = ? ORDER BY id DESC LIMIT 1", (exp_id,)).fetchone()
    return r["quando"] if r else None


def para_posterior(c):
    ultima = {}
    for r in c.execute("SELECT * FROM observacao ORDER BY id"):
        ultima[(r["eixo"], r["tipo"], r["artefato_sha"])] = r
    return sorted(({"id": r["experimento_id"], "data": _quando_decidido(c, r["experimento_id"]) or r["criada_em"], "tipo": r["tipo"],
                    "hipotese": r["hipotese"], "criterio": r["eixo"], "resultado": r["resultado_validado"], "observacao": r["id"]}
                   for r in ultima.values() if r["resultado_validado"] in ("GO", "NO-GO") and not json.loads(r["nao_atualiza"])),
                  key=lambda h: h["observacao"])


def historico(c, legado):
    """Histórico legado (CSV) mapeado para eixos + registro; experimento presente no registro substitui a linha legada."""
    registrados = {r[0] for r in c.execute("SELECT experimento_id FROM observacao")}
    return [{**h, "criterio": eixo_legado(h.get("criterio"), h.get("tipo")) or h.get("criterio")}
            for h in legado if h.get("id") not in registrados] + para_posterior(c)


def _t(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S%z")


def cronologia(c, exp_id):
    """prospectivo = primeira previsão antes da primeira execução; o contrário é replay de resultado já obtido."""
    p = [_t(r[0]) for r in c.execute("SELECT criada_em FROM previsao WHERE experimento_id = ?", (exp_id,))]
    e = [_t(r[0]) for r in c.execute("SELECT quando FROM execucao WHERE experimento_id = ?", (exp_id,))]
    if not p:
        return "sem_previsao"
    if not e:
        return "sem_execucao"
    return "prospectivo" if min(p) < min(e) else "retrospectivo"


def integridade(c, legado=()):
    probs = [f"chave estrangeira: {tuple(r)}" for r in c.execute("PRAGMA foreign_key_check")]
    vereditos = {}
    for e in c.execute("SELECT * FROM experimento ORDER BY id"):
        vereditos[e["id"]] = e["veredito"]
        v = experimentos._violacoes(e)
        if v:
            probs.append(f"{e['id']}: selo violado ({', '.join(v)})")
    registrados = {r[0] for r in c.execute("SELECT experimento_id FROM observacao")}
    for h in legado:  # experimento já no registro: a observação validada substitui a linha legada
        if h.get("id") not in registrados and vereditos.get(h.get("id")) and vereditos[h["id"]] != h.get("resultado"):
            probs.append(f"{h['id']}: histórico legado diz {h.get('resultado')}, veredito selado é {vereditos[h['id']]} "
                         f"(nota: {h.get('nota') or '-'}); registrar observação com resultado validado e diagnóstico")
    for r in c.execute("SELECT id, sha, conteudo FROM observacao"):
        if hashlib.sha256(r["conteudo"].encode()).hexdigest() != r["sha"]:
            probs.append(f"observacao {r['id']}: conteúdo não bate com o sha")
    for r in c.execute("SELECT id, alvo FROM diagnostico"):
        if not (c.execute("SELECT 1 FROM experimento WHERE id = ?", (r["alvo"],)).fetchone()
                or c.execute("SELECT 1 FROM run WHERE run_id = ?", (r["alvo"],)).fetchone()
                or c.execute("SELECT 1 FROM tentativa WHERE 'tentativa:' || id = ?", (r["alvo"],)).fetchone()):
            probs.append(f"diagnostico {r['id']}: alvo desconhecido {r['alvo']}")
    return probs
