"""Taxonomia de resultados com três decisões separadas: viabilidade da tarefa, validade do benchmark, desempenho do agente.

Classes de capacidade só são atribuídas a execução real de agente com Oracle aprovado, validade sem defeito
(nenhuma causa de confiança alta/média) e rótulo com evidência; senão a falha fica INCONCLUSIVE.
Regras determinísticas, sem LLM: cada causa carrega confiança e evidências.
"""
import hashlib
import json

from . import db, experimentos

CLASSES = ("SCIENTIFIC_FAILURE", "REASONING_FAILURE", "PLANNING_FAILURE", "TOOL_USE_FAILURE", "IMPLEMENTATION_FAILURE",
           "RESOURCE_EXHAUSTION", "ENVIRONMENT_FAILURE", "SPECIFICATION_DEFECT", "VERIFIER_DEFECT", "DATA_UNAVAILABLE",
           "LICENSE_UNRESOLVED", "INCONCLUSIVE", "SUCCESS")
CAPACIDADE = frozenset(CLASSES[:5])
INFRA = {"infra_tempo": "RESOURCE_EXHAUSTION", "infra_cpu": "RESOURCE_EXHAUSTION", "infra_memoria": "RESOURCE_EXHAUSTION",
         "infra_arquivo": "RESOURCE_EXHAUSTION", "infra_sinal": "ENVIRONMENT_FAILURE", "bloqueado_selo": "INCONCLUSIVE"}
CATEGORIA = {"enunciado_x_verificador": "SPECIFICATION_DEFECT", "verificador": "VERIFIER_DEFECT", "verdade": "VERIFIER_DEFECT",
             "dados": "VERIFIER_DEFECT", "ambiente": "ENVIRONMENT_FAILURE", "infraestrutura": "INCONCLUSIVE", "protocolo": "INCONCLUSIVE",
             "desenho": "SPECIFICATION_DEFECT"}  # desenho = protocolo experimental confundido (ex.: X-H6-piloto)
# rótulos humanos legados (falhas.CLASSES); TOOL_USE_FAILURE não tem equivalente antigo
LEGADO = {"cientifica": "SCIENTIFIC_FAILURE", "metodologica": "PLANNING_FAILURE", "numerica": "IMPLEMENTATION_FAILURE",
          "interpretacao": "REASONING_FAILURE", "verificador": "VERIFIER_DEFECT", "infraestrutura": "ENVIRONMENT_FAILURE",
          "inconclusiva": "INCONCLUSIVE"}
NO_GO = {"dados_disponiveis": "DATA_UNAVAILABLE"}
INCONCLUSIVO = {"licenca": "LICENSE_UNRESOLVED"}


def _c(classe, confianca, *evidencias):
    return {"classe": classe, "confianca": confianca, "evidencias": list(evidencias)}


def diagnosticar(veredito=None, eixo=None, fonte="experimento", oracle=None, execucoes=(), controles=(), achados=(), rotulos=(),
                 licenca_resolvida=None):
    validade, capac, notas = [], [], []
    validade += [_c(INFRA[e], "alta", f"execução {e}") for e in execucoes if e in INFRA]
    validade += [_c("VERIFIER_DEFECT", "media", x) for x in controles]
    for a in achados:
        cl = CATEGORIA.get(a["categoria"])
        if cl is None or (a["categoria"] == "protocolo" and a["severidade"] != "bloqueio"):
            continue  # ex.: previsão retrospectiva afeta a alegação de aprendizado, não a validade do benchmark
        conf = "alta" if a["severidade"] == "bloqueio" else "media" if cl == "INCONCLUSIVE" else "baixa"
        validade.append(_c(cl, conf, f"{a['codigo']}: {a['detalhe']}"))
    if oracle == "falhou":
        validade.append(_c("VERIFIER_DEFECT", "alta", "Oracle falhou: gabarito ou verificador incorreto"))
    for r in rotulos:
        cl = LEGADO.get(r.get("classe"))
        (capac if cl in CAPACIDADE else validade).append(_c(cl or "INCONCLUSIVE", "media", *r.get("evidencias") or []))
    limpa = not any(x["confianca"] in ("alta", "media") for x in validade)

    viab = []
    if eixo and fonte != "agente_real":
        if not limpa:
            viab.append(_c("INCONCLUSIVE", "alta", f"{eixo}: {veredito} não é interpretável com defeito de validade"))
        elif veredito == "GO":
            viab.append(_c("SUCCESS", "alta", f"{eixo}: GO"))
        elif veredito == "NO-GO" and eixo in NO_GO:
            viab.append(_c(NO_GO[eixo], "alta", f"{eixo}: NO-GO com pipeline sem defeito detectado"))
        elif veredito == "NO-GO":
            notas.append(f"{eixo}: NO-GO sem classe própria na taxonomia; o veredito do eixo é o registro")
        else:
            viab.append(_c(INCONCLUSIVO.get(eixo, "INCONCLUSIVE"), "alta", f"{eixo}: {veredito}"))
    if licenca_resolvida is False and "LICENSE_UNRESOLVED" not in {x["classe"] for x in viab}:
        viab.append(_c("LICENSE_UNRESOLVED", "media", "licença do artefato não resolvida"))

    desemp, adm = [], False
    if fonte != "agente_real":
        notas.append("sem execução real de agente: desempenho não avaliado; GO/NO-GO de viabilidade não mede dificuldade")
    elif not limpa or oracle != "passou":
        desemp.append(_c("INCONCLUSIVE", "alta", "falha não atribuível ao agente: " + ("defeito de validade" if not limpa else "Oracle não verificado")))
    else:
        adm = True
        desemp += [_c("SUCCESS", "alta", "verificador aprovou")] if veredito == "GO" else capac or [
            _c("INCONCLUSIVE", "media", "falha real sem mecanismo rotulado com evidência")]
    return {"viabilidade": viab, "validade": validade, "desempenho": desemp, "admissivel_capacidade": adm, "notas": notas}


def diagnosticar_experimento(c, exp_id, eixo=None, achados=(), licenca_resolvida=None):
    exp = c.execute("SELECT veredito FROM experimento WHERE id = ?", (exp_id,)).fetchone()
    if exp is None:
        raise ValueError(f"experimento desconhecido: {exp_id}")
    execs = [r[0] for r in c.execute("SELECT classe FROM execucao WHERE experimento_id = ?", (exp_id,))]
    return diagnosticar(veredito=exp["veredito"], eixo=eixo, execucoes=execs, controles=experimentos.checar_controles(c, exp_id),
                        achados=achados, licenca_resolvida=licenca_resolvida)


def registrar_diagnostico(c, alvo, diag, autor="regras-taxonomia-v1"):
    conteudo = json.dumps(diag, ensure_ascii=False, sort_keys=True)
    cur = c.execute("INSERT INTO diagnostico (sha, alvo, autor, conteudo, criada_em) VALUES (?, ?, ?, ?, ?)",
                    (hashlib.sha256(f"{alvo}\0{autor}\0{conteudo}".encode()).hexdigest(), alvo, autor, conteudo, db.agora()))
    db.evento(c, "diagnostico_registrado", alvo, id=cur.lastrowid, autor=autor)
    return cur.lastrowid
