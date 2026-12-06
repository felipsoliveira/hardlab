import json

import pytest

from hardlab.fase2 import memoria, pareamento
from hardlab.fase2 import orquestrador as orq
from hardlab.fase2.esquema import Banco
from tests.test_fase2_orquestrador import Fake, ORC

CONCEITOS = [f"c{i}" for i in range(6)]


def test_plano_e_deterministico_balanceado_e_pareado():
    p1, p2 = pareamento.gerar_plano(CONCEITOS, 20261204), pareamento.gerar_plano(CONCEITOS, 20261204)
    assert p1 == p2 and pareamento.gerar_plano(CONCEITOS, 1)["sha256"] != p1["sha256"]
    runs = p1["runs"]
    assert len(runs) == 12 and [r["posicao"] for r in runs] == list(range(1, 13))
    for c in CONCEITOS:
        assert sorted(r["braco"] for r in runs if r["conceito"] == c) == ["com_memoria", "sem_memoria"]
    for i in range(0, 12, 2):  # pares adjacentes: deriva temporal afeta os dois braços do mesmo conceito
        assert runs[i]["conceito"] == runs[i + 1]["conceito"]
    assert len({r["run_id"] for r in runs}) == 12


def test_verificar_completude_barra_faltante_duplicada_e_extra():
    plano = pareamento.gerar_plano(CONCEITOS, 7)
    ids = [r["run_id"] for r in plano["runs"]]
    pareamento.verificar_completude(plano, ids)
    for ruim in (ids[:-1], ids + [ids[0]], ids + ["x:sem_memoria"]):
        with pytest.raises(ValueError):
            pareamento.verificar_completude(plano, ruim)


def test_congelar_ignora_experiencia_posterior_e_conceitos_excluidos():
    b = Banco(":memory:")
    c1 = b.inserir("conceito", {"nome": "antigo", "dominio": "d"})
    c2 = b.inserir("conceito", {"nome": "c0", "dominio": "d"})  # coincide com um conceito-semente do estudo
    kw = dict(escopo="familia", confirmacao="observada", sessoes=8, fato_observado="f", ambiente="dev")
    memoria.registrar_experiencia(b, conceito_id=c1, evidencia="negativa", hipotese="h-antiga", **kw)
    memoria.registrar_experiencia(b, conceito_id=c2, evidencia="negativa", hipotese="h-do-conceito-semente", **kw)
    snap = memoria.congelar(b, excluir_conceitos=("c0",))
    assert "h-do-conceito-semente" not in json.dumps(snap) and "h-antiga" in json.dumps(snap)
    memoria.registrar_experiencia(b, conceito_id=c1, evidencia="positiva", hipotese="h-posterior", **kw)
    assert "h-posterior" not in json.dumps(snap)
    assert memoria.congelar(b, excluir_conceitos=("c0",), ate_id=snap["ate_id"])["sha256"] == snap["sha256"]


def test_braco_com_memoria_exige_snapshot_e_nao_enxerga_resultados_do_proprio_estudo():
    b = Banco(":memory:")
    with pytest.raises(ValueError, match="snapshot"):
        orq.Orquestrador(b, Fake(), ORC, braco="com_memoria")
    with pytest.raises(ValueError, match="sem_memoria"):
        orq.Orquestrador(b, Fake(), ORC, braco="sem_memoria", memoria_congelada={"sha256": "x"})
    snap = memoria.congelar(b)
    f1, f2 = Fake(), Fake()
    orq.Orquestrador(b, f1, ORC, braco="com_memoria", memoria_congelada=snap).executar("r1", "s")
    orq.Orquestrador(b, f2, ORC, braco="com_memoria", memoria_congelada=snap).executar("r2", "s")  # r1 gravou experiência exploratória
    assert f1.memoria_vista == f2.memoria_vista == snap


def test_isolamento_do_solver_falha_fechado_se_o_componente_nao_declara_contexto():
    f = Fake()
    del_attr = type("SemCtx", (Fake,), {"contexto_solver": None})
    with pytest.raises(PermissionError, match="contexto"):
        orq.Orquestrador(Banco(":memory:"), del_attr(), ORC).executar("r1", "s")


def test_executar_plano_registra_plano_roda_todos_e_confere_completude(tmp_path):
    b = Banco(tmp_path / "f2.db")
    plano = pareamento.gerar_plano(CONCEITOS[:3], 9)
    snap = memoria.congelar(b)
    vistos = []

    def fabrica(run):
        f = Fake()
        vistos.append((run["run_id"], f))
        return f

    res = pareamento.executar_plano(b, fabrica, ORC, plano, snap)
    assert [r["run_id"] for r in res] == [r["run_id"] for r in plano["runs"]]
    assert all(r["aceita"] is False for r in res)
    n = b.conn.execute("SELECT count(*) FROM evento_auditoria WHERE tipo='plano_pareado' AND sujeito=?", (plano["sha256"],)).fetchone()[0]
    assert n == 1
    pareamento.executar_plano(b, fabrica, ORC, plano, snap)  # retomada: nada duplica
    assert b.conn.execute("SELECT count(*) FROM evento_auditoria WHERE tipo='plano_pareado'").fetchone()[0] == 1
    adulterado = {**plano, "runs": plano["runs"][::-1]}
    with pytest.raises(ValueError, match="plano"):
        pareamento.executar_plano(b, fabrica, ORC, adulterado, snap)


def test_plano_com_tres_bracos_adjacentes_e_codigos_opacos():
    from hardlab.fase2 import pareamento
    plano = pareamento.gerar_plano(["c1", "c2"], semente_ordem=3, bracos=("A_baseline", "B_sem_memoria", "C_completo"))
    por_conceito = {}
    for r in plano["runs"]:
        por_conceito.setdefault(r["conceito"], []).append(r["posicao"])
    assert all(max(v) - min(v) == 2 and len(v) == 3 for v in por_conceito.values())
    cego, chave = pareamento.codigos_opacos(plano, semente=11)
    assert all(r["braco"] not in ("A_baseline", "B_sem_memoria", "C_completo") for r in cego["runs"])
    assert sorted(chave.values()) == ["A_baseline", "B_sem_memoria", "C_completo"]
    assert pareamento.codigos_opacos(plano, semente=11) == (cego, chave)
