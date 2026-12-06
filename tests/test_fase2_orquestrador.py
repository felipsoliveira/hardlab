import pytest

from hardlab.fase2 import orquestrador as orq
from hardlab.fase2.esquema import Banco


class Fake:
    """Componentes injetáveis; contam chamadas para provar que a retomada não repete passos."""

    def __init__(self, validade=(True,), triagens=None, quebrar_em=None):
        self.chamadas = []
        self.validade = list(validade)
        self.triagens = list(triagens or [{"pontuadas": 8, "passes": 1, "rotulo": "PROMISSORA"}])
        self.quebrar_em = quebrar_em

    def _r(self, nome):
        self.chamadas.append(nome)
        if self.quebrar_em == nome:
            self.quebrar_em = None
            raise RuntimeError(f"queda simulada em {nome}")

    def contexto_solver(self, cand):
        return {"componente": "solver", "acessou_reservado": False, "informacoes_acessiveis": ["instruction.md", "data/"]}

    def gerar_conceito(self, semente, memoria):
        self._r("conceito")
        self.memoria_vista = memoria
        return {"nome": "c1", "dominio": "dinamica", "modalidade": "series"}

    def planejar_receita(self, conceito, round_):
        self._r(f"receita:{round_}")
        return {"nome": f"r{round_}", "pergunta": "q"}

    def construir_candidata(self, receita, round_):
        self._r(f"candidata:{round_}")
        return {"hash": f"h{round_}", "pasta": f"/tmp/c{round_}"}

    def validar(self, cand):
        self._r(f"validade:{cand['hash']}")
        return {"ok": self.validade.pop(0) if self.validade else True, "detalhe": "x"}

    def triar(self, cand, n):
        self._r(f"triagem:{cand['hash']}:{n}")
        return self.triagens.pop(0) if len(self.triagens) > 1 else self.triagens[0]

    def analisar(self, cand, tri):
        self._r(f"analise:{cand['hash']}")
        return {"falhas": {"A": 3, "E": 0}, "indeterminadas": 0}


ORC = orq.Orcamento(max_sessoes=24, max_rounds=3, max_revisoes_receita=2, n_triagem=8, n_ampliado=16)


def _rodar(fake, banco, run="r1", braco="sem_memoria", orc=ORC):
    return orq.Orquestrador(banco, fake, orc, braco=braco).executar(run, semente_conceito="s")


def test_caminho_feliz_promove_para_confirmacao_e_nao_aceita_sozinho():
    b = Banco(":memory:")
    r = _rodar(Fake(), b)
    assert r["desfecho"] == "promover_para_confirmacao" and r["aceita"] is False
    assert r["sessoes_usadas"] == 8


def test_retomada_nao_repete_passos_concluidos(tmp_path):
    caminho = tmp_path / "f2.db"
    f = Fake(quebrar_em="triagem:h1:8")
    with pytest.raises(RuntimeError, match="queda"):
        _rodar(f, Banco(caminho))
    antes = list(f.chamadas)
    f2 = Fake()
    r = _rodar(f2, Banco(caminho))
    assert r["desfecho"] == "promover_para_confirmacao"
    assert not {"conceito", "receita:1", "candidata:1", "validade:h1"} & set(f2.chamadas)
    assert f2.chamadas[0] == "triagem:h1:8" and "conceito" in antes


def test_validade_reprovada_refina_receita_e_nao_conta_como_dificuldade():
    b = Banco(":memory:")
    f = Fake(validade=(False, True))
    r = _rodar(f, b)
    assert "triagem:h1:8" not in f.chamadas and "triagem:h2:8" in f.chamadas
    assert r["revisoes_receita"] == 1
    assert b.conn.execute("SELECT count(*) FROM refinamento").fetchone()[0] == 1


def test_descartar_endurece_ate_o_limite_e_depois_troca_de_conceito():
    b = Banco(":memory:")
    f = Fake(triagens=[{"pontuadas": 8, "passes": 7, "rotulo": "DESCARTAR"}] * 3)
    r = _rodar(f, b)
    assert r["desfecho"] == "conceito_esgotado"
    assert r["revisoes_receita"] == ORC.max_revisoes_receita


def test_orcamento_de_sessoes_e_rigido():
    f = Fake(triagens=[{"pontuadas": 8, "passes": 7, "rotulo": "DESCARTAR"}] * 5)
    r = _rodar(f, Banco(":memory:"), orc=orq.Orcamento(max_sessoes=12, max_rounds=5, max_revisoes_receita=4, n_triagem=8, n_ampliado=16))
    assert r["desfecho"] == "orcamento_esgotado" and r["sessoes_usadas"] <= 12


def test_incerta_amplia_uma_vez_e_depois_registra_inconclusivo():
    f = Fake(triagens=[{"pontuadas": 8, "passes": 4, "rotulo": "INCERTA"}, {"pontuadas": 16, "passes": 8, "rotulo": "INCERTA"}])
    r = _rodar(f, Banco(":memory:"))
    assert [c for c in f.chamadas if c.startswith("triagem")] == ["triagem:h1:8", "triagem:h1:16"]
    assert r["desfecho"] == "registrar_inconclusivo" and r["sessoes_usadas"] == 16


def test_zero_passes_exige_auditoria_de_validade_antes_de_promover():
    f = Fake(triagens=[{"pontuadas": 8, "passes": 0, "rotulo": "PROMISSORA"}])
    assert _rodar(f, Banco(":memory:"))["desfecho"] == "auditar_validade"


def test_falhas_de_verificador_ou_enunciado_corrigem_validade_em_vez_de_endurecer():
    f = Fake(triagens=[{"pontuadas": 8, "passes": 1, "rotulo": "PROMISSORA"}, {"pontuadas": 8, "passes": 1, "rotulo": "PROMISSORA"}])
    f.analisar = lambda cand, tri: {"falhas": {"A": 2, "E": 4, "D": 1}, "indeterminadas": 0}
    r = _rodar(f, Banco(":memory:"))
    assert r["desfecho"] != "promover_para_confirmacao"
    assert r["revisoes_receita"] >= 1


def test_braco_sem_memoria_nunca_entrega_memoria_ao_gerador():
    b = Banco(":memory:")
    c = b.inserir("conceito", {"nome": "antigo", "dominio": "d"})
    from hardlab.fase2 import memoria
    memoria.registrar_experiencia(b, conceito_id=c, evidencia="negativa", hipotese="hipotese-unica-xyz", escopo="familia", confirmacao="observada",
                                  sessoes=8, fato_observado="f", ambiente="dev")
    snap = memoria.congelar(b)
    f0, f1 = Fake(), Fake()
    orq.Orquestrador(b, f0, ORC, braco="sem_memoria").executar("a", "s")
    orq.Orquestrador(b, f1, ORC, braco="com_memoria", memoria_congelada=snap).executar("b", "s")
    assert f0.memoria_vista is None
    assert f1.memoria_vista and "hipotese-unica-xyz" in str(f1.memoria_vista)


def test_solver_sem_inventario_de_informacao_falha_fechado():
    with pytest.raises(PermissionError):
        orq.exigir_isolamento_solver({"componente": "solver", "acessou_reservado": False})
    assert orq.exigir_isolamento_solver({"componente": "solver", "acessou_reservado": False, "informacoes_acessiveis": []})


def test_log_e_append_only_e_rastreavel():
    b = Banco(":memory:")
    _rodar(Fake(), b)
    ev = b.conn.execute("SELECT detalhes FROM evento_auditoria WHERE tipo='orq_passo' AND sujeito='r1' ORDER BY id").fetchall()
    assert len(ev) >= 6
    import json
    assert [json.loads(e[0])["seq"] for e in ev] == list(range(1, len(ev) + 1))


def test_passo_que_falha_no_meio_nao_deixa_linhas_orfas_no_ledger(tmp_path):
    caminho = tmp_path / "f2.db"
    f = Fake()
    f.construir_candidata = lambda receita, round_: {"sem_hash": True}  # KeyError só ao inserir a versão, depois de receita e família
    with pytest.raises(KeyError):
        _rodar(f, Banco(caminho))
    b = Banco(caminho)
    assert [b.conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("receita", "familia", "versao")] == [0, 0, 0]
    assert b.conn.execute("SELECT count(*) FROM conceito").fetchone()[0] == 1  # o passo 'conceito' concluiu e foi gravado
    r = _rodar(Fake(), b)  # retomada completa sem duplicar o conceito
    assert b.conn.execute("SELECT count(*) FROM conceito").fetchone()[0] == 1 and r["desfecho"] == "promover_para_confirmacao"
