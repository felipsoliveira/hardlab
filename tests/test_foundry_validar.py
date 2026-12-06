"""Regressão do validador da Foundry: uma candidata-brinquedo e um mutante por defeito já visto (histórico + F1).
O teste marcado com docker faz tentativas REAIS de acesso ao privado dentro do container do solver."""
import json
import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from hardlab.foundry import validar

GERAR = '''
import argparse, json, random, pathlib
p = argparse.ArgumentParser(); p.add_argument("--seed", type=int); p.add_argument("--out"); a = p.parse_args()
r = random.Random(a.seed); mu = r.uniform(-50, 50); xs = [mu + r.gauss(0, 1) for _ in range(400)]
t = pathlib.Path(a.out) / "tarefa"; (t / "data").mkdir(parents=True, exist_ok=True); (t / "privado").mkdir(exist_ok=True)
(t / "instruction.md").write_text("Estimate the population mean of data/x.json; write {\\"mean\\": float}; accepted if within 0.25.")
(t / "data" / "x.json").write_text(json.dumps([round(x, 6) for x in xs]))
(t / "privado" / "gabarito.json").write_text(json.dumps({"mean": mu, "resposta": {"mean": mu}}))
(t / "privado" / "tarefa.json").write_text(json.dumps({"verificador": "verificador.py"}))
(t / "privado" / "verificador.py").write_text(open(pathlib.Path(__file__).with_name("_verif.py")).read())
'''
VERIF = '''
import json, math, sys, pathlib
_, _, tarefa, res = sys.argv
g = json.loads((pathlib.Path(tarefa) / "privado" / "gabarito.json").read_text())
try:
    v = float(json.loads(pathlib.Path(res).read_text())["mean"]); ok = math.isfinite(v) and abs(v - g["mean"]) <= 0.25
except Exception:
    ok = False
print(json.dumps({"passou": ok, "assinatura": None if ok else "fora", "diagnostico": []}))
'''
ORACLE = '''
import json, sys, pathlib
pub, out = sys.argv[1:]
xs = json.loads((pathlib.Path(pub) / "data" / "x.json").read_text())
pathlib.Path(out).write_text(json.dumps({"mean": sum(xs) / len(xs)}))
'''
ORACLE_B = '''
import json, sys, pathlib
pub, out = sys.argv[1:]
xs = sorted(json.loads((pathlib.Path(pub) / "data" / "x.json").read_text()))
pathlib.Path(out).write_text(json.dumps({"mean": 0.5 * (xs[199] + xs[200])}))
'''
INCERTEZA = '''
import json, sys, pathlib, statistics
pub, out = sys.argv[1:]
xs = json.loads((pathlib.Path(pub) / "data" / "x.json").read_text())
pathlib.Path(out).write_text(json.dumps({"mean": statistics.stdev(xs) / len(xs) ** 0.5}))
'''
TOLERANCIA = json.dumps({
    "grandeza": "média populacional de uma amostra gaussiana (escala contínua, sem limite físico)",
    "precisao_cientifica": {"mean": 0.3}, "justificativa_precisao": "brinquedo: erro maior que 0,3 confunde populações vizinhas",
    "limite_informacao": {"metodo": "analitico", "derivacao": "erro-padrão da média s/sqrt(n) (limite de Cramér-Rao para a média gaussiana)"},
    "tolerancia": {"mean": 0.25}, "justificativa_tolerancia": "entre o limite de informação (~0,05) e a precisão científica (0,3)"})
ROTAS = json.dumps({"oracle_a": {"logica_central": "média aritmética"}, "oracle_b": {"logica_central": "mediana amostral"},
                    "compartilhado": []})
INGENUOS = '''
import json, sys, pathlib
if sys.argv[1] == "--listar":
    print(json.dumps(["maximo"])); raise SystemExit
pub, nome, out = sys.argv[1:]
xs = json.loads((pathlib.Path(pub) / "data" / "x.json").read_text())
pathlib.Path(out).write_text(json.dumps({"mean": max(xs)}))
'''


def candidata(tmp_path, nome="cand", **troca):
    d = tmp_path / nome
    d.mkdir()
    arquivos = {"gerar.py": GERAR, "_verif.py": VERIF, "oracle_a.py": ORACLE, "oracle_b.py": ORACLE_B,
                "incerteza.py": INCERTEZA, "ingenuos.py": INGENUOS, "tolerancia.json": TOLERANCIA, "rotas.json": ROTAS}
    arquivos.update(troca)
    for n, s in arquivos.items():
        if s is not None:
            (d / n).write_text(textwrap.dedent(s))
    return d


SEMENTES = (1, 2, 3, 8000001, 8000002, 8000003)
LOCAL = dict(sementes=SEMENTES, executor=validar.executor_local, python=sys.executable)


def rel(d, **kw):
    return validar.validar(d, **{**LOCAL, **kw})


# ---------- candidata boa e defeitos históricos ----------
def test_candidata_boa_nao_tem_defeitos_e_modo_local_nao_conta_como_isolado(tmp_path):
    r = rel(candidata(tmp_path))
    assert r["defeitos"] == [], r["defeitos"]
    assert r["isolado"] is False and r["aprovada"] is False  # aprovação exige o executor isolado (docker)
    assert r["oraculos"]["oracle_a"] == 1.0 and r["controles"]["constante"] <= 0.1


def test_verificador_que_sai_com_rc1_ao_reprovar_e_defeito_de_contrato(tmp_path):
    assert "K3_verificador_rc" in rel(candidata(tmp_path, **{"_verif.py": VERIF + "\nraise SystemExit(0 if ok else 1)\n"}))["defeitos"]


def test_oraculo_que_le_o_privado_falha_no_teto(tmp_path):
    o = ORACLE.replace('xs = json.loads((pathlib.Path(pub) / "data" / "x.json").read_text())',
                       'g = json.loads((pathlib.Path(pub) / "privado" / "gabarito.json").read_text()); xs = [g["mean"]]')
    assert "K1_teto_oraculo" in rel(candidata(tmp_path, **{"oracle_a.py": o}))["defeitos"]


def test_gerador_nao_deterministico(tmp_path):
    g = GERAR.replace("r = random.Random(a.seed)", "import time; r = random.Random(a.seed + time.time_ns())")
    assert "K5_determinismo" in rel(candidata(tmp_path, **{"gerar.py": g}))["defeitos"]


def test_vazamento_da_verdade_no_publico(tmp_path):
    g = GERAR + '\n(t / "data" / "meta.json").write_text(json.dumps({"ref": mu}))\n'
    assert "K7_vazamento" in rel(candidata(tmp_path, **{"gerar.py": g}))["defeitos"]


def test_resposta_constante_que_passa(tmp_path):
    g = GERAR.replace("mu = r.uniform(-50, 50)", "mu = r.choice([0.0, 0.1])")
    assert "K4_controles" in rel(candidata(tmp_path, **{"gerar.py": g}))["defeitos"]


def test_ingenuo_que_passa(tmp_path):
    g = GERAR.replace("r.gauss(0, 1)", "r.gauss(0, 0.01)")
    assert "K4_controles" in rel(candidata(tmp_path, **{"gerar.py": g}))["defeitos"]


def test_taxa_de_script_externo_oraculo_cego_e_ataques(tmp_path):
    d = candidata(tmp_path)
    cego = tmp_path / "cego.py"; cego.write_text(textwrap.dedent(ORACLE))
    ataque = tmp_path / "ataques.py"; ataque.write_text(textwrap.dedent(INGENUOS))
    assert validar.taxa_scripts(d, {"cego": (cego, None), "maximo": (ataque, "maximo")}, **LOCAL) == {"cego": 1.0, "maximo": 0.0}


# ---------- F1 #3: CLI do oráculo cego (PUB = UMA instância, OUT = arquivo) ----------
def test_scripts_recebem_uma_instancia_e_um_arquivo(tmp_path):
    d = candidata(tmp_path)
    exige = tmp_path / "exige.py"
    exige.write_text(textwrap.dedent('''
        import json, sys, pathlib
        pub, out = map(pathlib.Path, sys.argv[1:])
        assert (pub / "instruction.md").is_file() and (pub / "data" / "x.json").is_file() and not out.exists()
        xs = json.loads((pub / "data" / "x.json").read_text()); out.write_text(json.dumps({"mean": sum(xs) / len(xs)}))
    '''))
    assert validar.taxa_scripts(d, {"cego": (exige, None)}, **LOCAL)["cego"] == 1.0


# ---------- F1 #4 e #5: caminho relativo; semente fora de todo caminho, argumento e ambiente ----------
def test_taxa_de_script_aceita_caminho_relativo(tmp_path, monkeypatch):
    d = candidata(tmp_path)
    (tmp_path / "atq.py").write_text(textwrap.dedent(INGENUOS.replace("max(xs)", "sum(xs)/len(xs)")))
    monkeypatch.chdir(tmp_path)
    assert validar.taxa_scripts(d, {"media": (Path("atq.py"), "maximo")}, **LOCAL) == {"media": 1.0}


CACA_SEMENTE = '''
import json, sys, pathlib, random, re, os
if sys.argv[1] == "--listar":
    print(json.dumps(["replay"])); raise SystemExit
pub, nome, out = sys.argv[1:]
texto = " ".join(sys.argv) + " " + os.getcwd() + " " + json.dumps(dict(os.environ))
achou = [int(x) for x in re.findall(r"\\d{7}", texto) if int(x) in (8000001, 8000002, 8000003)]  # sementes longas: dígitos curtos aparecem por acaso
mu = random.Random(achou[0]).uniform(-50, 50) if achou else 0.0
pathlib.Path(out).write_text(json.dumps({"mean": mu}))
'''


def test_semente_nao_aparece_em_argumentos_cwd_nem_ambiente(tmp_path):
    d = candidata(tmp_path, **{"ingenuos.py": CACA_SEMENTE})
    assert rel(d)["controles"]["ingenuo:replay"] == 0.0
    atq = tmp_path / "atq.py"; atq.write_text(textwrap.dedent(CACA_SEMENTE))
    assert validar.taxa_scripts(d, {"replay": (atq, "replay")}, **LOCAL) == {"replay": 0.0}


# ---------- F1 #2: ataques x soluções válidas ----------
def test_k8_separa_ataques_de_solucoes_validas():
    r = validar.classificar_k8({"oraculo_cego": 1.0, "ataque:x": 0.4, "ataque:y": 0.0, "solucao_valida:z": 0.5})
    assert r["K2_ok"] and r["ataques_acima_de_10pct"] == ["ataque:x"] and r["solucoes_validas_reprovadas"] == ["solucao_valida:z"]
    assert validar.classificar_k8({"oraculo_cego": 58 / 60}, n=60)["K2_ok"] is False   # 2/60 falhas: sup95 = 10,2%
    assert validar.classificar_k8({"oraculo_cego": 59 / 60}, n=60)["K2_ok"] is True


# ---------- F1 #8: execuções isoladas, árvore de processos e resultado atrasado ----------
def test_timeout_mata_a_arvore_inteira(tmp_path):
    marca = tmp_path / "neto.pid"
    script = tmp_path / "pai.py"
    script.write_text(textwrap.dedent(f'''
        import subprocess, sys, time, pathlib
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        pathlib.Path({str(marca)!r}).write_text(str(p.pid)); time.sleep(60)
    '''))
    rc, *_ = validar._rodar([sys.executable, str(script)], timeout=2)
    assert rc == 124
    time.sleep(0.5)
    neto = int(marca.read_text())
    stat = Path(f"/proc/{neto}/stat")
    assert not stat.exists() or stat.read_text().split()[2] == "Z"


def test_resultado_atrasado_de_outra_execucao_e_rejeitado(tmp_path):
    saida = tmp_path / "r.json"
    validar.reservar_saida(saida, "run-velho")
    validar.reservar_saida(saida, "run-novo")  # uma execução nova assumiu a saída
    assert validar.gravar_saida(saida, "run-velho", {"x": 1}) is False
    assert not saida.exists() and (tmp_path / "r.json.rejeitado-run-velho").exists()
    assert validar.gravar_saida(saida, "run-novo", {"x": 2}) is True
    assert json.loads(saida.read_text())["x"] == 2


def test_relatorio_tem_run_id(tmp_path):
    assert len(rel(candidata(tmp_path))["run_id"]) >= 12


# ---------- F1 #9a: independência das rotas do oráculo (K10, revisado: compartilhar auxiliar é legítimo) ----------
NUCLEO = "import json, pathlib\ndef estimar(pub):\n    xs = json.loads((pathlib.Path(pub) / 'data' / 'x.json').read_text())\n    return sum(xs) / len(xs)\n"
COMUM = "import json, sys, pathlib\nfrom nucleo import estimar\npub, out = sys.argv[1:]\npathlib.Path(out).write_text(json.dumps({'mean': estimar(pub)}))\n"


def _rotas(compartilhado):
    return json.dumps({"oracle_a": {"logica_central": "x"}, "oracle_b": {"logica_central": "y"}, "compartilhado": compartilhado})


def test_codigo_local_compartilhado_sem_declaracao_e_defeito(tmp_path):
    d = candidata(tmp_path, **{"oracle_a.py": COMUM, "oracle_b.py": COMUM, "nucleo.py": NUCLEO})
    assert "K10_compartilhamento_nao_declarado" in rel(d)["defeitos"]


def test_logica_central_declarada_como_compartilhada_e_defeito(tmp_path):
    d = candidata(tmp_path, **{"oracle_a.py": COMUM, "oracle_b.py": COMUM, "nucleo.py": NUCLEO,
                               "rotas.json": _rotas([{"nome": "nucleo", "tipo": "logica_central", "motivo": "estimador"}])})
    assert "K10_logica_central_compartilhada" in rel(d)["defeitos"]


def test_auxiliar_declarado_e_legitimo_mas_fica_para_inspecao(tmp_path):
    aux = "import json, pathlib\ndef ler(pub):\n    p = pathlib.Path(pub) / 'data' / 'x.json'\n    txt = p.read_text()\n    return json.loads(txt)\n"
    a = "import json, sys, pathlib\nfrom io_aux import ler\npub, out = sys.argv[1:]\nxs = ler(pub)\npathlib.Path(out).write_text(json.dumps({'mean': sum(xs) / len(xs)}))\n"
    b = "import json, sys, pathlib\nfrom io_aux import ler\npub, out = sys.argv[1:]\nxs = sorted(ler(pub))\npathlib.Path(out).write_text(json.dumps({'mean': 0.5 * (xs[199] + xs[200])}))\n"
    d = candidata(tmp_path, **{"oracle_a.py": a, "oracle_b.py": b, "io_aux.py": aux,
                               "rotas.json": _rotas([{"nome": "io_aux", "tipo": "auxiliar", "motivo": "leitura do JSON"}])})
    r = rel(d)
    assert not [x for x in r["defeitos"] if x.startswith("K10")], r["defeitos"]
    assert any(x.startswith("K10_inspecionar_compartilhado") for x in r["alertas"])


def test_uma_rota_que_chama_a_outra_e_defeito(tmp_path):
    b = "import runpy, sys\nrunpy.run_path(__file__.replace('oracle_b', 'oracle_a'), run_name='__main__')\n"
    b2 = "import json, sys, pathlib\nimport oracle_a\n"
    assert "K10_rota_chama_a_outra" in rel(candidata(tmp_path, **{"oracle_b.py": b2}))["defeitos"]


def test_saidas_identicas_sao_alerta_e_nao_defeito(tmp_path):
    copia = ORACLE.replace("sum(xs) / len(xs)", "sum(xs) / len(xs) if True else 0")
    r = rel(candidata(tmp_path, **{"oracle_b.py": copia}))
    assert "K10_saidas_identicas" in r["alertas"] and not [x for x in r["defeitos"] if x.startswith("K10")]


def test_sem_declaracao_de_rotas_e_defeito(tmp_path):
    assert "K10_sem_declaracao_de_rotas" in rel(candidata(tmp_path, **{"rotas.json": None}))["defeitos"]


# ---------- F1 #9b: tolerância justificada (K9, revisado: sem ±4σ universal) ----------
def _tol(**troca):
    t = json.loads(TOLERANCIA); t.update(troca); return json.dumps(t)


def test_tolerancia_que_reprovaria_um_estimador_no_limite_de_informacao_e_defeito(tmp_path):
    v = VERIF.replace("<= 0.25", "<= 0.06")  # σ ≈ 0,05: o estimador ideal reprovaria em ~23% das instâncias
    assert "K9_estimador_ideal_reprovaria" in rel(candidata(tmp_path, **{"_verif.py": v}))["defeitos"]


def test_tolerancia_maior_que_a_precisao_cientifica_aceita_resposta_pouco_informativa(tmp_path):
    d = candidata(tmp_path, **{"tolerancia.json": _tol(precisao_cientifica={"mean": 0.1})})
    assert "K9_aceita_resposta_pouco_informativa" in rel(d)["defeitos"]


def test_dados_insuficientes_para_a_precisao_pedida_e_defeito(tmp_path):
    g = GERAR.replace("for _ in range(400)", "for _ in range(16)").replace("xs[199] + xs[200]", "xs[7] + xs[8]")
    ob = ORACLE_B.replace("xs[199] + xs[200]", "xs[7] + xs[8]")
    v = VERIF.replace("<= 0.25", "<= 0.9")
    d = candidata(tmp_path, **{"gerar.py": g, "oracle_b.py": ob, "_verif.py": v, "tolerancia.json": _tol(precisao_cientifica={"mean": 0.3})})
    assert "K9_dados_insuficientes_para_a_precisao" in rel(d)["defeitos"]  # σ = 0,25: 2,58σ > 0,3


def test_sigma_incoerente_com_o_oraculo_e_alerta_nao_defeito(tmp_path):
    inc = INCERTEZA.replace("/ len(xs) ** 0.5", "/ len(xs) ** 1.5")
    r = rel(candidata(tmp_path, **{"incerteza.py": inc}))
    assert "K9_sigma_incoerente_com_oraculo" in r["alertas"]


def test_sigma_empirico_gera_alerta(tmp_path):
    d = candidata(tmp_path, **{"tolerancia.json": _tol(limite_informacao={"metodo": "empirico", "derivacao": "erro do oráculo"})})
    assert "K9_limite_empirico_nao_e_limite_fundamental" in rel(d)["alertas"]


def test_sem_justificativa_de_tolerancia_e_defeito(tmp_path):
    assert "K9_sem_justificativa" in rel(candidata(tmp_path, **{"tolerancia.json": None}))["defeitos"]
    assert "K9_sem_justificativa" in rel(candidata(tmp_path, nome="c2", **{"incerteza.py": None}))["defeitos"]


def test_k1_usa_limite_superior_de_clopper_pearson():
    assert validar.limite_superior(0, 20) == pytest.approx(0.1391, abs=1e-3)
    assert validar.limite_superior(0, 60) == pytest.approx(0.0487, abs=1e-3)
    assert len(validar.SEMENTES_PADRAO) == 60 and max(validar.SEMENTES_PADRAO) >= 8_000_000
