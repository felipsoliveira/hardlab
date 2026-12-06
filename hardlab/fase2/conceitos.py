"""Fichas de conceito: separa o conceito científico da receita e torna explícito por que ele seria difícil.

Gates e ordem de ranking são fixos aqui (declarados antes de avaliar propostas); nada de pesos.
"""
from __future__ import annotations

import hashlib
import json

OBRIGATORIOS = ("capacidade", "mecanismo_dificuldade", "atalhos", "evidencias_solucao", "soluvel_sem_privado",
                "identificabilidade", "verificacao", "custo", "nivel_evidencia", "armadilha_silenciosa",
                "falhas_observadas", "licoes", "status")
PODEM_SER_VAZIOS = {"falhas_observadas", "licoes", "armadilha_silenciosa"}
NIVEIS = ("E0_hipotese", "E1_literatura", "E2_observado_local")  # ordem crescente de evidência
IDENTIFICAVEL = {"unica", "conjunto_aceito_verificavel"}
CPU_MAX_MIN = 120  # oráculo precisa caber no sandbox de 2 CPU / 4 GB


def validar(f: dict) -> list[str]:
    erros = []
    for k in OBRIGATORIOS:
        v = f.get(k)
        if k not in f or (k not in PODEM_SER_VAZIOS and (v is None or (isinstance(v, str) and not v.strip()) or v == [] or v == {})):
            erros.append(f"campo ausente ou vazio: {k}")
    if f.get("nivel_evidencia") not in NIVEIS:
        erros.append("nivel_evidencia inválido")
    return erros


def gates(f: dict) -> dict[str, tuple[bool, str]]:
    v, c = f.get("verificacao") or {}, f.get("custo") or {}
    atalhos = f.get("atalhos") or []
    return {
        "G1_identificavel": (f.get("identificabilidade") in IDENTIFICAVEL, f"identificabilidade={f.get('identificabilidade')}"),
        "G2_verifica_ciencia": (v.get("reproduz_estimador_privado") is False and bool(v.get("propriedade")),
                                "verificador julga propriedade científica, não reprodução de algoritmo privado"),
        "G3_custo": (isinstance(c.get("oraculo_cpu_min"), (int, float)) and c["oraculo_cpu_min"] <= CPU_MAX_MIN,
                     f"oráculo {c.get('oraculo_cpu_min')} min (máx {CPU_MAX_MIN})"),
        "G4_atalhos_mitigados": (bool(atalhos) and all(str(a.get("mitigacao", "")).strip() for a in atalhos),
                                 "todo atalho conhecido tem mitigação"),
        "G5_soluvel_sem_privado": (bool(str(f.get("soluvel_sem_privado", "")).strip()), "justificativa presente"),
    }


def heuristicas(f: dict) -> dict:
    """Preditores de dificuldade NÃO calibrados: ordenam, nunca excluem (até haver calibração prospectiva)."""
    return {"evidencia_contraria": bool(f.get("evidencia_contraria_solver_alvo")),
            "nivel_evidencia": f.get("nivel_evidencia"), "armadilha_silenciosa": bool(f.get("armadilha_silenciosa"))}


def passa(f: dict) -> bool:
    return not validar(f) and all(ok for ok, _ in gates(f).values())


def ranquear(fichas: dict[str, dict]) -> list[str]:
    """Só quem passa os gates de VALIDADE; ordem heurística (hipótese a calibrar): sem evidência contrária primeiro,
    evidência ↓, armadilha silenciosa primeiro, custo do oráculo ↑, nome."""
    ok = [n for n, f in fichas.items() if passa(f)]
    return sorted(ok, key=lambda n: (heuristicas(fichas[n])["evidencia_contraria"], -NIVEIS.index(fichas[n]["nivel_evidencia"]),
                                     not fichas[n]["armadilha_silenciosa"], fichas[n]["custo"]["oraculo_cpu_min"], n))


def registrar(banco, conceito_id: int, f: dict) -> int:
    erros = validar(f)
    if erros:
        raise ValueError("; ".join(erros))
    texto = json.dumps(f, ensure_ascii=False, sort_keys=True)
    return banco.inserir("ficha_conceito", {"conceito_id": conceito_id, "ficha": texto, "status": f["status"],
                                            "sha256": hashlib.sha256(texto.encode()).hexdigest()})


def registrar_previsao(banco, ficha_id: int, *, p_passe: float, fonte: str, solver: str) -> int:
    """Previsão de taxa de passe registrada ANTES de qualquer sessão de solver da candidata (append-only)."""
    if not isinstance(p_passe, (int, float)) or not 0 <= p_passe <= 1:
        raise ValueError("p_passe deve estar em [0, 1]")
    return banco.inserir("previsao_dificuldade", {"ficha_id": ficha_id, "p_passe": float(p_passe), "fonte": fonte, "solver": solver})


def brier(pares) -> float:
    """pares = [(p_prevista, passes, n)]; compara com a fração observada por candidata."""
    pares = list(pares)
    return sum((p - k / n) ** 2 for p, k, n in pares) / len(pares)


def amostra_auditoria(fichas: dict[str, dict], semente: int, fracao: float = 0.3) -> list[str]:
    """Rejeitadas por validade: amostra determinística ceil(fracao·n), mínimo 1. Rebaixadas por heurística: todas."""
    import math
    import random
    rejeitadas = sorted(n for n, f in fichas.items() if not passa(f))
    rebaixadas = sorted(n for n, f in fichas.items() if passa(f) and heuristicas(f)["evidencia_contraria"])
    k = min(len(rejeitadas), max(1, math.ceil(fracao * len(rejeitadas)))) if rejeitadas else 0
    return sorted(random.Random(semente).sample(rejeitadas, k) + rebaixadas)
