"""Plano pareado FASE2-MEMORIA-01: atribuição de braço e ordem sorteadas, registradas ANTES da execução, com checagem de completude.

Cada conceito-semente roda nos dois braços, em posições adjacentes (a deriva temporal afeta os dois braços do mesmo conceito); a ordem
dos pares e a ordem dos braços dentro de cada par vêm de uma semente registrada. O plano é um objeto com hash; o ledger guarda uma cópia
append-only e `executar_plano` recusa um plano diferente do registrado ou uma execução incompleta/duplicada.
"""
from __future__ import annotations

import hashlib
import json
import random

from . import esquema
from .orquestrador import Orquestrador

BRACOS = ("sem_memoria", "com_memoria")


def _hash(runs, semente_ordem):
    return hashlib.sha256(json.dumps({"semente_ordem": semente_ordem, "runs": runs}, sort_keys=True).encode()).hexdigest()


def gerar_plano(conceitos, semente_ordem, bracos=BRACOS):
    conceitos = list(conceitos)
    if len(set(conceitos)) != len(conceitos):
        raise ValueError("conceitos-semente devem ser únicos")
    rng = random.Random(semente_ordem)
    ordem = conceitos[:]
    rng.shuffle(ordem)
    runs = []
    for c in ordem:
        ordem_b = list(bracos)
        rng.shuffle(ordem_b)
        for b in ordem_b:
            runs.append({"posicao": len(runs) + 1, "conceito": c, "braco": b, "run_id": f"{c}:{b}"})
    return {"semente_ordem": semente_ordem, "runs": runs, "sha256": _hash(runs, semente_ordem)}


def codigos_opacos(plano, semente):
    """Troca o nome do braço por um código para a análise cega; a chave fica fora do material do analista."""
    nomes = sorted({r["braco"] for r in plano["runs"]})
    rng = random.Random(semente)
    codigos = [f"braco-{rng.randrange(16**6):06x}" for _ in nomes]
    if len(set(codigos)) != len(codigos):
        raise ValueError("colisão de códigos; troque a semente")
    chave = dict(zip(codigos, nomes))
    inversa = {v: k for k, v in chave.items()}
    runs = [{**r, "braco": inversa[r["braco"]], "run_id": f'{r["conceito"]}:{inversa[r["braco"]]}'} for r in plano["runs"]]
    return {"semente_ordem": plano["semente_ordem"], "runs": runs}, chave


def verificar_completude(plano, executadas):
    previstos, feitos = [r["run_id"] for r in plano["runs"]], list(executadas)
    dup = {x for x in feitos if feitos.count(x) > 1}
    faltam, extras = set(previstos) - set(feitos), set(feitos) - set(previstos)
    if dup or faltam or extras:
        raise ValueError(f"execução diverge do plano: duplicadas={sorted(dup)} faltando={sorted(faltam)} extras={sorted(extras)}")
    return True


def _registrar_plano(banco, plano):
    if plano["sha256"] != _hash(plano["runs"], plano["semente_ordem"]):
        raise ValueError("plano adulterado: o hash não confere com o conteúdo")
    gravado = banco.conn.execute("SELECT detalhes FROM evento_auditoria WHERE tipo='plano_pareado' ORDER BY id").fetchall()
    if gravado:
        if json.loads(gravado[0][0])["sha256"] != plano["sha256"]:
            raise ValueError("plano diferente do registrado neste ledger")
        return
    banco.conn.execute("INSERT INTO evento_auditoria(tipo,sujeito,detalhes,criado_em) VALUES('plano_pareado',?,?,?)",
                       (plano["sha256"], json.dumps(plano, sort_keys=True), esquema.agora()))


def executar_plano(banco, fabrica_componentes, orcamento, plano, memoria_congelada):
    """Executa (ou retoma) todos os runs na ordem do plano. `fabrica_componentes(run)` devolve os componentes do run."""
    _registrar_plano(banco, plano)
    resultados = []
    for run in plano["runs"]:
        snap = memoria_congelada if run["braco"] == "com_memoria" else None
        orq = Orquestrador(banco, fabrica_componentes(run), orcamento, braco=run["braco"], memoria_congelada=snap)
        resultados.append(orq.executar(run["run_id"], semente_conceito=run["conceito"]))
    verificar_completude(plano, [r["run_id"] for r in resultados])
    return resultados
