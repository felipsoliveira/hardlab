"""Lacunas de pesquisa: de NO-GO ou INCONCLUSIVO a uma pergunta nova, com a causa explícita.

Regras:
- GO e `negativo_cientifico` não geram lacuna (a pergunta foi respondida).
- A causa vem de rótulo explícito (CSV de histórico ou RESUMO). Causa ausente ou desconhecida é erro: nada de adivinhar.
- `limitacao_ia` só é verdadeira com causa `dificuldade_agente`, uma trajetória de agente que falhou como evidência e
  nenhuma causa de infraestrutura ou de defeito no mesmo resultado. Falha de execução, do Oracle ou do protocolo nunca vira
  limitação de IA.
"""
PERGUNTAS = {
    "infraestrutura": ("O resultado científico segue desconhecido: a execução caiu por infraestrutura.",
                       "repetir o mesmo selo em infraestrutura estável"),
    "defeito_preregistro": ("Que regra, fixada antes e com a viabilidade checada (tamanho, custo), responde à mesma pergunta?",
                            "novo pré-registro com checagem de viabilidade antes de selar"),
    "defeito_protocolo": ("O protocolo mediu o efeito ou um artefato? Que controle separa os dois?",
                          "piloto com o controle do artefato e a condição de validade pré-registrada"),
    "poder_insuficiente": ("Quanta amostragem dá poder para detectar o efeito previsto?",
                           "análise de poder antes de rodar e n/T fixados no pré-registro"),
    "oracle_falha": ("Existe protocolo de referência que reproduza uma referência independente dentro do orçamento?",
                     "validar o Oracle em casos independentes, com recursos de sandbox"),
    "dificuldade_agente": ("Em que decisão o agente erra, e o erro se repete em outro problema com a mesma competência?",
                           "rotular trajetórias (step_id + trecho literal) e testar a competência em problema novo"),
}
SEM_LACUNA = {"negativo_cientifico"}
ANULAM_IA = {"infraestrutura", "defeito_preregistro", "defeito_protocolo", "oracle_falha"}


def lacunas(registros, evidencias=None):
    evidencias = evidencias or {}
    out = []
    for r in registros:
        if r["resultado"] == "GO":
            continue
        causas = [x for x in (r.get("causa") or "").split("+") if x]
        if not causas or any(x not in PERGUNTAS and x not in SEM_LACUNA for x in causas):
            raise ValueError(f"{r['id']}: causa ausente ou desconhecida: {r.get('causa')!r}")
        traj = any(e.get("tipo") == "trajetoria_agente" and e.get("agente_falhou") for e in evidencias.get(r["id"], []))
        ia = traj and "dificuldade_agente" in causas and not (set(causas) & ANULAM_IA)
        for x in causas:
            if x in SEM_LACUNA:
                continue
            p, prox = PERGUNTAS[x]
            out.append({"origem": r["id"], "hipotese": r.get("hipotese"), "causa": x, "pergunta": p, "proximo": prox,
                        "limitacao_ia": ia and x == "dificuldade_agente"})
    return out
