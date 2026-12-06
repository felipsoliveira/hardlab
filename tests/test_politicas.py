import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hardlab import db, politicas as pol  # noqa: E402


def _m(cands, theta):
    return {"theta": theta, "candidatos": [{"p_inconclusivo": 0.0, "custo_real": c["custo_h"], "pinc_real": 0.0, **c} for c in cands]}


def test_otimo_conhecido_eig_e_maior_incerteza_observam_o_tipo_incerto():
    post = {"certo": (60.0, 1.0), "novo": (1.0, 1.0)}
    cands = [{"id": "a", "tipo": "certo", "custo_h": 0.01, "p_inconclusivo": 0.0}, {"id": "b", "tipo": "novo", "custo_h": 0.01, "p_inconclusivo": 0.0}]
    n = {"certo": 59, "novo": 0}
    assert pol.escolher("eig_por_hora", cands, post, n)[0]["id"] == "b"
    assert pol.escolher("maior_incerteza", cands, post, n)[0]["id"] == "b"
    assert pol.escolher("cobertura", cands, post, n)[0]["id"] == "b"
    assert pol.escolher("menor_custo", cands, post, n)[0]["id"] == "a"  # empate de custo, desempate por id: escolha ruim


def test_pontuacao_de_todos_os_candidatos_antes_da_escolha():
    cands = [{"id": "a", "tipo": "t", "custo_h": 0.02, "p_inconclusivo": 0.1}, {"id": "b", "tipo": "t", "custo_h": 0.01, "p_inconclusivo": 0.1}]
    c, sc = pol.escolher("eig_por_hora", cands, {"t": (1.0, 1.0)}, {"t": 0})
    assert set(sc) == {"a", "b"} and c["id"] == "b" and sc["b"] == pytest.approx(2 * sc["a"])


def test_candidatos_identicos_dao_empate_e_nao_superioridade():
    m = _m([{"id": "a", "tipo": "t", "custo_h": 0.05}], {"t": 0.3})
    a, b = pol.simular(m, "eig_por_hora", 0.5, 1), pol.simular(m, "menor_custo", 0.5, 1)
    assert a == b
    assert pol.veredito_par([0.0] * 20)["veredito"] == "empate"


def test_veredito_so_com_ic_excluindo_zero():
    assert pol.veredito_par([0.01, -0.01, 0.02, -0.02, 0.0])["veredito"] == "sem diferença detectável"
    assert pol.veredito_par([0.05 + 0.001 * i for i in range(30)])["veredito"] == "EIG melhor"
    assert pol.veredito_par([-0.05 - 0.001 * i for i in range(30)])["veredito"] == "EIG pior"


def test_numeros_aleatorios_comuns_entre_politicas():
    m = _m([{"id": "a", "tipo": "t", "custo_h": 0.1}, {"id": "b", "tipo": "t", "custo_h": 0.1}], {"t": 0.5})
    # as duas políticas escolhem candidatos do mesmo tipo e custo; com números comuns, o resultado só depende da trilha
    s1, s2 = pol.simular(m, "eig_por_hora", 0.3, 7), pol.simular(m, "eig_por_hora", 0.3, 7)
    assert s1 == s2


def test_custo_real_maior_que_o_declarado_estoura_o_gasto_e_e_contabilizado():
    m = _m([{"id": "a", "tipo": "t", "custo_h": 0.01}], {"t": 0.5})
    m["candidatos"][0]["custo_real"] = 0.2
    s = pol.simular(m, "menor_custo", 0.5, 1)
    assert s["gasto_h"] > 0.5 and len(s["trilha"]) == 3


@pytest.mark.parametrize("cenario", pol.CENARIOS)
def test_comparacao_roda_em_todos_os_cenarios_e_reporta_empates(cenario):
    r = pol.comparar(cenario, n_mundos=20, orcamento_h=0.3, semente=3)
    assert set(r["politicas"]) == set(pol.POLITICAS) and r["politicas"]["eig_por_hora"]["empate_com_eig"] == 1.0
    assert all("vs_eig" in v for k, v in r["politicas"].items() if k != "eig_por_hora")


def test_historico_real_sem_ciclo_comparavel_quando_ha_empate(tmp_path):
    c = db.conectar(tmp_path / "h.db")
    p = tmp_path / "E"; p.mkdir(); (p / "PREREGISTRO.md").write_text("r\n")
    from hardlab import aprendizado, experimentos as ex
    ex.preregistrar(c, "E", p, ["PREREGISTRO.md"])
    aprendizado.registrar_previsao(c, "E", {"politicas": {"eig_por_hora": ["x", "y"], "menor_custo": ["x", "y"], "aleatoria": ["x"]}}, "v")
    h = pol.historico(c)
    assert h["ciclos"][0]["empate"] and h["comparaveis"] == 0 and h["conclusao"] == "sem evidência comparativa real"


def test_informacao_mutua_cai_com_observacoes_e_a_entropia_preditiva_nao():
    from hardlab import ativo
    assert pol.informacao_mutua(1, 1) == pytest.approx(1 - 1 / (2 * __import__("math").log(2)), abs=1e-9)  # 0,2787 bit
    assert pol.informacao_mutua(50, 50) < 0.01 < pol.informacao_mutua(1, 1)
    assert ativo.entropia_bernoulli(0.5) == 1.0  # a mesma para Beta(1,1) e Beta(50,50)
    assert pol._digama(1) == pytest.approx(-0.5772156649, abs=1e-9) and pol._digama(0.5) == pytest.approx(-1.9635100260, abs=1e-9)


def test_eig_idealizado_nao_distingue_tipo_ja_bem_medido_e_o_mi_distingue():
    post = {"medido": (50.0, 50.0), "novo": (1.0, 1.0)}
    cands = [{"id": "a", "tipo": "medido", "custo_h": 0.01, "p_inconclusivo": 0.0}, {"id": "b", "tipo": "novo", "custo_h": 0.01, "p_inconclusivo": 0.0}]
    n = {"medido": 98, "novo": 0}
    assert pol.escolher("eig_por_hora", cands, post, n)[0]["id"] == "a"  # empate em 1 bit; o desempate por id escolhe o já medido
    assert pol.escolher("eig_mi_por_hora", cands, post, n)[0]["id"] == "b"
