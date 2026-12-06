"""Taxonomia observacional de falhas de solver (protótipo Fase 2)."""
from __future__ import annotations

import json
import math
from typing import Any, Mapping

TAXONOMIA = {
    "A": {"nome": "falha_cientifica_raciocinio", "subclasses": (
        "heuristica_corte_acf", "plateau_ingenuo", "ignora_cauda",
        "diagnostico_real", "diagnostico_heuristico", "passe_por_atalho", "passe_correto")},
    "B": {"nome": "falha_estatistica", "subclasses": (
        "superconfianca", "erro_padrao_sem_vies", "incerteza_mal_calibrada")},
    "C": {"nome": "falha_computacional_engenharia", "subclasses": (
        "bug", "tempo", "formato", "ambiente")},
    "D": {"nome": "ambiguidade_injustica_enunciado", "subclasses": (
        "criterio_subespecificado", "interpretacoes_validas_conflitantes")},
    "E": {"nome": "defeito_verificador_gabarito_rotulo", "subclasses": (
        "rotulo_populacional_contra_resposta_defensavel", "gabarito")},
    "indeterminada": {"nome": "evidencia_insuficiente", "subclasses": ()},
}

_TRUE_KEYS = ("verdade", "eta_verdade", "eta_verdadeiro", "referencia")


def _obj_saida(traco: Mapping[str, Any]) -> dict[str, Any]:
    saida = traco.get("saida", {})
    if isinstance(saida, str):
        try:
            saida = json.loads(saida)
        except (TypeError, json.JSONDecodeError):
            return {}
    return saida if isinstance(saida, dict) else {}


def _verdade(contexto: Mapping[str, Any], traco: Mapping[str, Any]) -> float | None:
    valor: Any = None
    for key in _TRUE_KEYS:
        if key in contexto:
            valor = contexto[key]
            break
    if valor is None:
        celula = traco.get("celula") or traco.get("tarefa")
        refs = contexto.get("gabaritos", contexto.get("verdades", {}))
        if isinstance(refs, Mapping) and celula in refs:
            valor = refs[celula]
            if isinstance(valor, Mapping):
                valor = valor.get("eta_mPa_s", valor.get("verdade"))
    try:
        return float(valor) if valor is not None else None
    except (TypeError, ValueError):
        return None


def _num(v: Any) -> float | None:
    try:
        result = float(v)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def extrair_features(traco: Mapping[str, Any], contexto: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Extrai evidências sem inferir mecanismo além dos campos observados."""
    contexto = contexto or {}
    eventos = traco.get("traco", [])
    eventos = eventos if isinstance(eventos, list) else []
    itens = [e.get("item", {}) for e in eventos if isinstance(e, dict) and e.get("type") == "item.completed"]
    comandos = [i for i in itens if isinstance(i, dict) and i.get("type") == "command_execution"]
    saida = _obj_saida(traco)
    avisos = traco.get("avisos_formato", 0)
    erro_formato = bool(avisos) or not isinstance(traco.get("saida", {}), (str, dict))
    if isinstance(traco.get("saida"), str) and traco["saida"].strip():
        try:
            json.loads(traco["saida"])
        except (TypeError, json.JSONDecodeError):
            erro_formato = True
    eta = _num(saida.get("eta_mPa_s"))
    se = _num(saida.get("u_eta_mPa_s"))
    verdade = _verdade(contexto, traco)
    z = (eta - verdade) / se if eta is not None and verdade is not None and se not in (None, 0) else None
    comandos_texto = "\n".join(str(i.get("command", "")) for i in comandos)
    textos = "\n".join(str(i.get("text", i.get("aggregated_output", ""))) for i in itens if isinstance(i, dict))
    verify = traco.get("verificador", {})
    return {
        "n_comandos": len(comandos), "erro_formato": erro_formato,
        "assinatura_verificador": verify.get("assinatura") if isinstance(verify, dict) else None,
        "verificador_passou": verify.get("passou") if isinstance(verify, dict) else None,
        "campos_resposta": dict(saida), "z_score": z, "status": saida.get("status"),
        "eta": eta, "erro_padrao": se, "corte": _num(saida.get("t_cut_ps")),
        "texto_traco": textos, "comandos": comandos_texto,
        "codigo_retorno": traco.get("rc"), "avisos_formato": avisos,
    }


def classificar(traco: Mapping[str, Any], contexto: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Classificador determinístico conservador; lacunas ficam indeterminadas."""
    contexto = contexto or {}
    f = extrair_features(traco, contexto)
    rules: list[str] = []
    def result(classe: str, subclasse: str, conf: str) -> dict[str, Any]:
        # `resultado` é ortogonal ao mecanismo: um passe correto não é mecanismo de falha, e E reprova o rótulo, não o solver
        passou = f["verificador_passou"]
        resultado = ("falha_de_rotulo" if classe == "E" else "correto" if passou is True
                     else "falha" if passou is False else "indeterminado")
        return {"classe": classe, "subclasse": subclasse, "resultado": resultado, "confianca": conf, "regras": rules, "features": f}
    if f["erro_formato"] or (f["codigo_retorno"] not in (None, 0) and f["verificador_passou"] is False):
        rules.append("formato_ou_execucao_observavel")
        return result("C", "formato" if f["erro_formato"] else "bug", "alta")
    z, status, passou = f["z_score"], f["status"], f["verificador_passou"]
    if passou is False and z is not None and abs(z) <= 2:
        rules.append("resposta_cobre_verdade_rotulo_falha")
        return result("E", "rotulo_populacional_contra_resposta_defensavel", "alta")
    if status == "ok" and passou is True:
        rules.append("verificador_aprovou_resposta_ok")
        return result("A", "passe_correto", "alta")
    if status == "insufficient" and passou is True:
        rules.append("verificador_aprovou_diagnostico_insufficient")
        return result("A", "diagnostico_real", "média")
    if status == "ok" and passou is False and f["corte"] is not None and f["corte"] <= 1.2 and z is not None and z < -2:
        rules.extend(("corte_curto_com_subestimativa", "z_score_alto"))
        return result("A", "heuristica_corte_acf", "alta")
    if status == "ok" and passou is False and z is not None and abs(z) > 2:
        rules.append("resposta_fora_de_dois_erros_padrao")
        return result("B", "incerteza_mal_calibrada", "média")
    return result("indeterminada", "", "baixa")


def matriz_confusao_vs_anotacao_manual(anotacoes: list[Mapping[str, Any]]) -> dict[str, Any]:
    """Matriz linhas=anotação manual, colunas=previsão determinística."""
    classes = list(TAXONOMIA)
    matriz = {c: {p: 0 for p in classes} for c in classes}
    concordantes = 0
    for row in anotacoes:
        manual = row.get("manual", row.get("classe_manual"))
        predito = row.get("predito", row.get("classe_predita"))
        if manual not in matriz: manual = "indeterminada"
        if predito not in matriz: predito = "indeterminada"
        matriz[manual][predito] += 1
        concordantes += manual == predito
    n = sum(sum(r.values()) for r in matriz.values())
    return {"n": n, "concordantes": concordantes, "concordancia": concordantes / n if n else None, "matriz": matriz}
