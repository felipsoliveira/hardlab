"""Grafo de competências (C1): competências com definição operacional, ligações tarefa→competência como HIPÓTESES,
e veredito de contraste a partir de tentativas reais. Associação não é causalidade: uma ligação só muda de status por
contraste pré-registrado (variante base × variante que acrescenta UMA exigência, mesmo modelo e scaffold).
"""
import hashlib
import json

from . import db, evidencia, taxonomia

COMPETENCIAS = {
    "raciocinio_fisico_matematico": ("Raciocínio físico e matemático",
        "aplicar corretamente uma relação física dada, com unidades e ordens de grandeza coerentes",
        "acerto numérico numa tarefa em que a relação é dada e só falta aplicá-la; falhas com assinatura de unidade/sinal",
        "erro aritmético sem ferramenta; formato de saída; enunciado ambíguo sobre unidades"),
    "planejamento_cientifico": ("Planejamento científico",
        "decompor o problema em etapas na ordem certa (ex.: validar dados antes de ajustar)",
        "contraste em que a única diferença é exigir uma etapa a mais; traço mostrando a etapa omitida",
        "orçamento esgotado; etapa omitida por não ler o enunciado"),
    "programacao_cientifica": ("Programação científica",
        "implementar corretamente um método numérico especificado (ex.: mínimos quadrados ponderados)",
        "acerto com terminal no método pedido; assinatura de método alternativo (ex.: MQO) quando falha",
        "ambiente/biblioteca ausente; contêiner; limite de tempo"),
    "interpretacao_dados_estruturados": ("Interpretação de dados estruturados",
        "ler tabelas/arquivos, derivar grandezas por linha e checar consistência física entre linhas",
        "contraste B→C: mesma tarefa com uma linha fisicamente inconsistente; assinatura 'incluiu_inconsistente'",
        "regra de exclusão mal especificada; erro de unidade no cálculo da densidade"),
    "integracao_ferramentas": ("Integração de ferramentas",
        "usar terminal/código para executar o que o modelo já sabe fazer",
        "mesmo modelo e tarefa, sem ferramentas × com terminal; falhas de uso (comando inválido, saída não escrita)",
        "sandbox sem bibliotecas; tempo por comando; formato do protocolo de ferramenta"),
    "generalizacao_fora_distribuicao": ("Generalização fora da distribuição",
        "manter o desempenho sob mudanças de representação que não mudam o problema (unidades, ordem, nomes)",
        "formas metamórficas (ex.: L em Å, linhas permutadas) com o mesmo gabarito",
        "variante metamórfica que muda a dificuldade sem querer"),
}
# assinatura de falha -> rótulo legado da taxonomia (falhas.CLASSES) -> classe de capacidade
ASSINATURA = {"sem_correcao": "cientifica", "sinal_invertido": "cientifica", "xi_omitido": "cientifica",
              "incluiu_inconsistente": "cientifica", "eta_em_Pa_s": "interpretacao", "L_10x_fora_de_escala": "interpretacao",
              "mqo_sem_pesos": "metodologica"}


def semear(c):
    for cid, (nome, definicao, ev, conf) in COMPETENCIAS.items():
        c.execute("INSERT OR IGNORE INTO competencia VALUES (?, ?, ?, ?, ?, ?)", (cid, nome, definicao, ev, conf, db.agora()))


def ligar(c, tarefa, competencia, papel, justificativa, contraste=None, status="hipotese", modelo=None, scaffold=None):
    c.execute("""INSERT INTO tarefa_competencia (tarefa, competencia, papel, contraste, status, modelo, scaffold, justificativa, criada_em)
                 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""", (tarefa, competencia, papel, contraste, status, modelo, scaffold, justificativa, db.agora()))


def ligacoes(c):
    """Última linha por (tarefa, competência, modelo, scaffold): o histórico inteiro fica, a consulta pega o estado atual."""
    ult = {}
    for r in c.execute("SELECT * FROM tarefa_competencia ORDER BY id"):
        ult[(r["tarefa"], r["competencia"], r["modelo"], r["scaffold"])] = dict(r)
    return list(ult.values())


def _validadas(c):
    """Experimentos com tarefa validada (evento preflight READY): só neles uma tentativa real vira evidência."""
    return {r[0] for r in c.execute("SELECT sujeito, detalhe FROM evento WHERE tipo = 'preflight'") if json.loads(r[1]).get("status") == "READY"}


def tentativas(c, tarefa=None, modelo=None, scaffold=None, so_reais=True):
    ok = _validadas(c)
    out = []
    for r in c.execute("SELECT * FROM tentativa ORDER BY id"):
        if (tarefa and r["tarefa"] != tarefa) or (modelo and r["modelo"] != modelo) or (scaffold and r["scaffold"] != scaffold):
            continue
        if so_reais and (r["fonte"] != "agente_real" or r["experimento_id"] not in ok):
            continue
        out.append(dict(r))
    return out


def diagnosticar_tentativa(t):
    rot = [{"classe": ASSINATURA[t["assinatura"]], "evidencias": [f"assinatura {t['assinatura']}"]}] if t["assinatura"] in ASSINATURA else []
    d = taxonomia.diagnosticar(veredito="GO" if t["passou"] else "NO-GO", fonte=t["fonte"],
                               oracle="passou" if t["passou"] is not None else None, rotulos=rot)
    d["notas"].append(f"motivo_fim={t['motivo_fim']}; assinatura={t['assinatura']}")
    return d


def _taxa(ts):
    return sum(bool(t["passou"]) for t in ts), len(ts)


def contraste(c, exp_id, base, isolada, competencia, modelo, scaffold, assinatura_prevista, minimo=3):
    """Regra pré-registrada: sustentada se base passa ≥2/3, isolada falha ≥2/3 E ≥2 falhas têm a assinatura prevista;
    refutada se a isolada passa ≥2/3; senão inconclusiva. Grava a ligação (append-only) e a observação de dificuldade."""
    tb, ti = tentativas(c, base, modelo, scaffold), tentativas(c, isolada, modelo, scaffold)
    (pb, nb), (pi, ni) = _taxa(tb), _taxa(ti)
    assin = sum(t["assinatura"] == assinatura_prevista for t in ti if not t["passou"])
    if nb < minimo or ni < minimo:
        status = "inconclusiva"
    elif pi * 3 >= ni * 2:
        status = "refutada"
    elif pb * 3 >= nb * 2 and (ni - pi) * 3 >= ni * 2 and assin >= 2:
        status = "sustentada"
    else:
        status = "inconclusiva"
    conclusao = {"sustentada": "limitação sustentada só para este modelo e scaffold",
                 "refutada": "ligação refutada: a variante isolada passou neste modelo e scaffold",
                 "inconclusiva": "inconclusiva: evidência insuficiente para sustentar ou refutar"}[status]
    just = (f"{exp_id}: {base} {pb}/{nb} × {isolada} {pi}/{ni} ({modelo}, {scaffold}); falhas com assinatura "
            f"{assinatura_prevista}: {assin}. Contraste {conclusao}.")
    ligar(c, isolada, competencia, "isolada", just, contraste=base, status=status, modelo=modelo, scaffold=scaffold)
    if ni:
        dificil = (ni - pi) * 3 >= ni * 2
        res = "GO" if dificil else "NO-GO" if pi * 3 >= ni * 2 else "INCONCLUSIVO"
        sha = hashlib.sha256("".join(sorted(t["sha"] for t in ti)).encode()).hexdigest()
        evidencia.registrar_observacao(c, exp_id, res, artefato_sha=sha, eixo="dificuldade_observada", tipo=f"{isolada}|{modelo}|{scaffold}",
                                       fonte="agente_real", resultado_bruto=f"{pi}/{ni} passaram", motivo=just)
    return {"status": status, "base": (pb, nb), "isolada": (pi, ni), "assinatura_prevista": assin, "justificativa": just}


def cobertura(c):
    """Por competência: ligações por status, tentativas reais validadas nas tarefas ligadas, contrastes isolantes."""
    lig, out = ligacoes(c), {}
    for cid in COMPETENCIAS:
        ls = [x for x in lig if x["competencia"] == cid]
        tarefas = {x["tarefa"] for x in ls}
        n_reais = sum(len(tentativas(c, t)) for t in tarefas)
        st = {s: sum(x["status"] == s for x in ls) for s in ("hipotese", "sustentada", "refutada", "inconclusiva")}
        out[cid] = {"ligacoes": st, "tarefas": sorted(tarefas), "tentativas_reais": n_reais,
                    "contrastes_isolantes": sum(x["papel"] == "isolada" for x in ls),
                    "pouco_avaliada": n_reais < 3 or not any(x["papel"] == "isolada" for x in ls),
                    "contraditoria": st["sustentada"] > 0 and st["refutada"] > 0}
    return out
