"""Revisão humana dos julgamentos do M8: amostra estratificada, apresentação cega, gravação e concordância."""
import csv, json, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hardlab import revisao as rv  # noqa: E402


def _exp():
    d = Path(tempfile.mkdtemp())
    (d / "execucoes/001-piloto").mkdir(parents=True)
    pool = [{"chave": f"q{q:02d}-{i:06x}", "consulta": f"q{q:02d}", "titulo": f"Doc {q}-{i} <b>x</b>", "resumo": "texto"}
            for q in (1, 2) for i in range(6)]
    (d / "execucoes/001-piloto/pool-cego.json").write_text(json.dumps(pool))
    (d / "consultas.json").write_text(json.dumps([{"id": "q01", "consulta": "c1", "relevante_se": "r1"}, {"id": "q02", "consulta": "c2", "relevante_se": "r2"}]))
    with open(d / "julgamentos.csv", "w", newline="") as f:
        w = csv.writer(f); w.writerow(["chave", "consulta", "titulo", "nota", "julgador"])
        for i, p in enumerate(pool):
            w.writerow([p["chave"], p["consulta"], p["titulo"], i % 3, "hermes"])
    return rv.Revisao(d)


def test_amostra_estratificada_deterministica():
    r = _exp()
    a = r.amostra(por_nota=1, semente=0)
    assert len(a) == 6 and a == r.amostra(por_nota=1, semente=0)
    por = {}
    for k in a:
        por.setdefault(k[:3], set()).add(r.agente[k])
    assert por == {"q01": {0, 1, 2}, "q02": {0, 1, 2}}


def test_pagina_cega_e_escapada():
    r = _exp()
    k = r.amostra(por_nota=1)[0]
    html = r.pagina_item(k)
    assert "hermes" not in html and "S0" not in html and "S3" not in html and "nota do agente" not in html.lower()
    assert "&lt;b&gt;" in html and 'name="nota"' in html and ("r1" in html or "r2" in html)


def test_salvar_valida_e_concordancia():
    r = _exp()
    ks = r.amostra(por_nota=1)
    for k in ks:
        r.salvar(k, r.agente[k], "felipe")          # concorda em tudo
    r.salvar(ks[0], (r.agente[ks[0]] + 1) % 3, "felipe")  # depois muda de ideia num item: vale a última
    c = r.concordancia()
    assert c["n"] == 6 and c["iguais"] == 5 and -1 <= c["kappa"] <= 1
    assert r.discordancias() == [ks[0]]
    for ruim in ((ks[1], 3), (ks[1], "x"), ("nao-existe", 1)):
        try:
            r.salvar(ruim[0], ruim[1], "felipe"); assert False, ruim
        except ValueError:
            pass
    final = {row["chave"]: int(row["nota"]) for row in csv.DictReader(open(r.exportar_final()))}
    assert final[ks[0]] == (r.agente[ks[0]] + 1) % 3 and len(final) == 12  # humano sobrepõe; o resto fica do agente


def test_discordancia_escondida_antes_do_julgamento():
    r = _exp()
    assert r.discordancias() == [] and "nenhum item revisado" in r.pagina_lista(filtro="discordancia")
    lst = r.pagina_lista(filtro="consulta", consulta="q02")
    assert "q01-" not in lst and "q02-" in lst


def test_rotas_web():
    from hardlab import web
    r = _exp()
    st, corpo = web.revisao_get("/revisao", {}, pasta=r.p)
    assert st == 200 and "amostra estratificada" in corpo
    k = r.amostra()[0]
    assert web.revisao_get(f"/revisao/{k}", {}, pasta=r.p)[0] == 200 and web.revisao_get("/revisao/zz", {}, pasta=r.p)[0] == 404
    destino = web.revisao_post(f"/revisao/{k}", {"nota": "2", "revisor": "felipe"}, pasta=r.p)
    assert destino.startswith("/revisao/") and destino != f"/revisao/{k}" and r.humano()[k] == 2
    assert (r.p / "julgamentos-final.csv").exists()


def test_pool_em_qualquer_execucao_e_exp_na_lista():
    from hardlab import web
    r = _exp()
    (r.p / "execucoes/001-piloto/pool-cego.json").rename(r.p / "execucoes/pool.tmp")
    (r.p / "execucoes/002-piloto").mkdir(); (r.p / "execucoes/pool.tmp").rename(r.p / "execucoes/002-piloto/pool-cego.json")
    assert len(rv.Revisao(r.p).pool) == 12
    assert web.pasta_revisao({"exp": "X-M8b-bge"}).endswith("/X-M8b-bge")
    assert web.pasta_revisao({}).endswith("/X-M8-busca") and web.pasta_revisao({"exp": "../../etc"}) is None


def test_estrato_de_consenso_entre_sistemas_cego():
    r = _exp()
    ks = sorted(r.pool)
    q1 = [k for k in ks if k.startswith("q01-")]
    chave = {k: 100 + i for i, k in enumerate(ks)}
    rk = {"q01": {"S0": [chave[q1[0]], chave[q1[1]]], "S1": [chave[q1[0]]], "S2": [chave[q1[2]]],
                   "S3": [1, 2, 3, 4, 5, chave[q1[1]]]},  # 6ª posição: fora do pool de profundidade 5
          "q02": {"S0": [chave[k] for k in ks if k.startswith("q02-")]}}
    (r.p / "execucoes/001-piloto/chave-pool.json").write_text(json.dumps(chave))
    (r.p / "execucoes/001-piloto/rankings.json").write_text(json.dumps({"rankings": rk}))
    r = rv.Revisao(r.p)
    assert r.consenso[q1[0]] == 2 and r.consenso[q1[1]] == 1 and r.consenso[q1[3]] == 0
    a = r.amostra(por_nota=1, semente=0)
    celulas = {(r.agente[k], min(r.consenso[k], 2)) for k in a if k.startswith("q01-")}
    disponiveis = {(r.agente[k], min(r.consenso[k], 2)) for k in q1}
    assert celulas == disponiveis  # uma por célula (nota × nº de sistemas) existente
    html = r.pagina_item(a[0]) + r.pagina_lista()
    assert "consenso" not in html.lower() and "S1" not in html


def test_canal_separado_nao_contamina_o_humano():
    r = _exp()
    k = r.amostra()[0]
    h2 = rv.Revisao(r.p, canal="hermes2")
    h2.salvar(k, 2, "hermes")
    assert not (r.p / "revisao-humana.csv").exists() and (r.p / "revisao-hermes2.csv").exists()
    assert rv.Revisao(r.p).humano() == {} and h2.humano() == {k: 2}
    f = h2.exportar_final()
    assert f.name == "julgamentos-final-hermes2.csv" and not (r.p / "julgamentos-final.csv").exists()
    lin = {row["chave"]: row for row in csv.DictReader(open(f))}
    assert lin[k]["julgador"] == "hermes2" and {row["julgador"] for c, row in lin.items() if c != k} == {"hermes-cego"}
    for ruim in ("humano", "../x", ""):
        try:
            rv.Revisao(r.p, canal=ruim); assert False, ruim
        except ValueError:
            pass


def test_item_um_clique_atalhos_e_progresso():
    r = _exp()
    a = r.amostra()
    r.salvar(a[0], 1, "felipe")
    html = r.pagina_item(a[1])
    for g, nome in ((0, "irrelevante"), (1, "parcial"), (2, "relevante")):
        assert f'<button type="submit" name="nota" value="{g}"' in html and nome in html
    assert 'aria-keyshortcuts="2"' in html and "keydown" in html
    assert f"1 de {len(a)}" in html  # progresso da amostra
    assert 'aria-pressed="true"' not in html and 'aria-pressed="true"' in r.pagina_item(a[0])
    lst = r.pagina_lista()
    assert lst.count('class="feito"') == 1 and 'class="filtros"' in lst
    assert 'class="acao"' in lst and "Revisar o próximo item" in lst
    assert "0 de 0" not in rv.Revisao(_exp().p).pagina_lista()  # sem notas ainda: não mostra concordância vazia
    assert "hermes" not in html.lower() and "consenso" not in (html + lst).lower()


def test_kappa_valores_conhecidos():
    assert rv.kappa([0, 1, 2, 0], [0, 1, 2, 0]) == 1.0
    assert abs(rv.kappa([0, 0, 1, 1], [0, 1, 0, 1]) - 0.0) < 1e-12


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f(); print("ok", n)
