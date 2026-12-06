"""M4: mensagens de subagentes por papel no esquema versionado hardlab.agente.v1. Nenhum parecer de LLM é evidência.

Afirmação `fato` só conta com evidência resolvível: fonte pública registrada E verificada ok ("pendente" até lá),
experimento com veredito, ou ref interna existente. `interpretacao`/`proposta` ficam como "opiniao". Outra afirmação
nunca é evidência. O auditor revisa uma mensagem válida de OUTRO papel (contexto separado) e não propõe hipóteses.
"""
import json

from . import conhecimento as kb
from . import db

SCHEMA = "hardlab.agente.v1"
PAPEIS = ("literatura", "dominio", "falhas", "experimentos", "auditor")
CAMPOS = {"schema", "id", "papel", "tarefa", "afirmacoes", "hipoteses", "revisa", "parecer"}
TIPOS_AF, TIPOS_EV, VEREDITOS = ("fato", "interpretacao", "proposta"), ("fonte", "experimento", "interna"), ("aprovado", "defeito", "indeterminado")


def validar(c, m):
    if not isinstance(m, dict):
        return ["mensagem não é objeto JSON"]
    e = []
    if m.get("schema") != SCHEMA:
        e.append(f"schema deve ser {SCHEMA}")
    if not m.get("id") or not m.get("tarefa"):
        e.append("id e tarefa obrigatórios")
    if m.get("papel") not in PAPEIS:
        e.append(f"papel inválido: {m.get('papel')!r}")
    if set(m) - CAMPOS:
        e.append(f"campos desconhecidos: {sorted(set(m) - CAMPOS)}")
    if m.get("id") and c.execute("SELECT 1 FROM mensagem_agente WHERE id = ? AND valida = 1", (m["id"],)).fetchone():
        e.append("id de mensagem já usado")
    for a in m.get("afirmacoes") or []:
        if a.get("tipo") not in TIPOS_AF or not a.get("id") or not isinstance(a.get("texto"), str):
            e.append(f"afirmação malformada: {a.get('id')}")
        for ev in a.get("evidencias") or []:
            if ev.get("tipo") not in TIPOS_EV:
                e.append(f"{a.get('id')}: evidência do tipo {ev.get('tipo')!r} não é evidência (use {', '.join(TIPOS_EV)})")
    if m.get("papel") == "auditor":
        alvo = c.execute("SELECT papel FROM mensagem_agente WHERE id = ? AND valida = 1", (m.get("revisa"),)).fetchone()
        if alvo is None:
            e.append("auditor precisa de 'revisa' apontando para mensagem válida")
        elif alvo["papel"] == "auditor":
            e.append("auditor não revisa auditor: a revisão precisa ser de outro contexto")
        if m.get("hipoteses"):
            e.append("auditor não propõe hipóteses")
        if m.get("parecer") and m["parecer"].get("veredito") not in VEREDITOS:
            e.append(f"parecer.veredito deve ser {VEREDITOS}")
    elif m.get("parecer"):
        e.append("só o auditor emite parecer")
    return e


def _status(c, a):
    if a.get("tipo") != "fato":
        return "opiniao"
    pend = False
    for ev in a.get("evidencias") or []:
        try:
            if ev["tipo"] == "fonte":
                tipo, _, ident = str(ev.get("ref")).partition(":")
                fid = kb.upsert_registro(c, {"ids": {tipo: ident}})
                if c.execute("SELECT status FROM fonte WHERE id = ?", (fid,)).fetchone()[0] == "ok":
                    return "suportada"
                pend = True
            elif ev["tipo"] == "experimento":
                if c.execute("SELECT 1 FROM experimento WHERE id = ? AND veredito IS NOT NULL", (ev.get("ref"),)).fetchone():
                    return "suportada"
            elif ev["tipo"] == "interna":
                kb._ref_interna(ev.get("ref"))
                return "suportada"
        except ValueError:
            continue
    return "pendente" if pend else "nao_suportada"


def importar_mensagem(c, m):
    erros = validar(c, m)
    if not erros:
        try:
            with db.tx(c):
                _gravar(c, m)
            return {"valida": True, "erros": []}
        except ValueError as x:  # hipótese com ficha inválida etc.: a mensagem inteira é recusada
            erros = [f"conteúdo recusado: {x}"]
    m = m if isinstance(m, dict) else {}
    c.execute("INSERT INTO mensagem_agente (id, papel, tarefa, revisa, recebida_em, json, valida, erros) VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
              (m.get("id"), m.get("papel"), m.get("tarefa"), m.get("revisa"), db.agora(), json.dumps(m, ensure_ascii=False, default=str),
               json.dumps(erros, ensure_ascii=False)))
    return {"valida": False, "erros": erros}


def _gravar(c, m):
    c.execute("INSERT INTO mensagem_agente (id, papel, tarefa, revisa, recebida_em, json, valida, erros) VALUES (?, ?, ?, ?, ?, ?, 1, '[]')",
              (m["id"], m["papel"], m["tarefa"], m.get("revisa"), db.agora(), json.dumps(m, ensure_ascii=False)))
    for a in m.get("afirmacoes") or []:
        c.execute("INSERT INTO afirmacao VALUES (?, ?, ?, ?, ?, ?)",
                  (m["id"], a["id"], a["tipo"], a["texto"], json.dumps(a.get("evidencias") or [], ensure_ascii=False), _status(c, a)))
    if m.get("hipoteses"):
        kb.importar_lista(c, m["hipoteses"], autor=f"agente:{m['papel']}:{m['tarefa']}")
    db.evento(c, "mensagem_agente", m["id"], papel=m["papel"], afirmacoes=len(m.get("afirmacoes") or []))


def reavaliar(c):
    """Recalcula o status das afirmações (ex.: depois de verificar fontes ou decidir experimentos)."""
    for r in c.execute("SELECT msg_id, id, tipo, evidencias FROM afirmacao").fetchall():
        st = _status(c, {"tipo": r["tipo"], "evidencias": json.loads(r["evidencias"])})
        c.execute("UPDATE afirmacao SET status = ? WHERE msg_id = ? AND id = ?", (st, r["msg_id"], r["id"]))
