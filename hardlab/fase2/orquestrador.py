"""Orquestrador da Fase II: coordena componentes existentes (gerar → receita → candidata → validade → triagem → análise → decisão → memória).

Não reconstrói nada: cada etapa é um componente injetado (qualificar/preflight, triagem.rodar, taxonomia.classificar, memoria...).
Propriedades garantidas aqui (testes em tests/test_fase2_orquestrador.py):
- RETOMADA: cada passo concluído vira um evento append-only (`orq_passo`, seq, nome, saída JSON). Na retomada o fluxo é reexecutado
  como função pura das saídas gravadas: passos já feitos não são chamados de novo; nome divergente = log corrompido → falha fechada.
- ORÇAMENTO rígido de sessões/rounds/revisões, checado ANTES de gastar.
- A decisão é função fixa (decidir): falha de solver não é objetivo. Se as falhas observadas são de validade (C, D, E) o desfecho é
  corrigir a validade, não endurecer; 0 passes exige auditoria de validade; o orquestrador NUNCA aceita uma task: no máximo
  promove para confirmação cega (que exige selo, sementes novas e portão humano fora daqui).
- Braço sem memória nunca entrega memória ao gerador (mesmo orçamento, mesma sequência).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from . import esquema, memoria

CLASSES_VALIDADE = ("C", "D", "E")
LIMIAR_VALIDADE = 0.30  # fração das falhas classificadas em C/D/E a partir da qual a prioridade é corrigir a validade


@dataclass(frozen=True)
class Orcamento:
    max_sessoes: int
    max_rounds: int
    max_revisoes_receita: int
    n_triagem: int = 8
    n_ampliado: int = 16


def exigir_isolamento_solver(contexto):
    """Falha fechado se o solver não declara o inventário do que enxerga (esquema.exigir_sem_vazamento)."""
    return esquema.exigir_sem_vazamento(contexto)


def decidir(rotulo, passes, pontuadas, falhas, revisoes, max_revisoes, ampliado):
    """Regra fixa de decisão após uma triagem. Devolve uma ação; nunca 'aceitar'."""
    total_f = sum(falhas.values())
    validade = sum(falhas.get(c, 0) for c in CLASSES_VALIDADE)
    if total_f and validade / total_f >= LIMIAR_VALIDADE:
        return "corrigir_validade" if revisoes < max_revisoes else "conceito_esgotado"
    if pontuadas < 6 or rotulo in ("INCERTA", "AMPLIAR ATÉ 16"):
        return "registrar_inconclusivo" if ampliado else "ampliar"
    if rotulo == "PROMISSORA":
        # sem entender por que falha (maioria indeterminada) ou com 0 passes, não há base para promover
        sem_mecanismo = total_f and falhas.get("indeterminada", 0) / total_f >= 0.5
        return "auditar_validade" if passes == 0 or sem_mecanismo else "promover_para_confirmacao"
    if rotulo == "DESCARTAR":
        return "endurecer" if revisoes < max_revisoes else "conceito_esgotado"
    return "registrar_inconclusivo"


class Orquestrador:
    def __init__(self, banco, componentes, orcamento, braco="sem_memoria", memoria_congelada=None):
        if braco not in ("sem_memoria", "com_memoria"):
            raise ValueError("braço deve ser sem_memoria ou com_memoria")
        if braco == "com_memoria" and not (memoria_congelada and memoria_congelada.get("sha256")):
            raise ValueError("braço com_memoria exige snapshot congelado (memoria.congelar), nunca memória viva do ledger")
        if braco == "sem_memoria" and memoria_congelada is not None:
            raise ValueError("braço sem_memoria não pode receber memória")
        self.banco, self.comp, self.orc, self.braco = banco, componentes, orcamento, braco
        self.memoria = memoria_congelada

    # --- log append-only -------------------------------------------------------------------------------------------
    def _carregar(self, run_id):
        linhas = self.banco.conn.execute(
            "SELECT detalhes FROM evento_auditoria WHERE tipo='orq_passo' AND sujeito=? ORDER BY id", (run_id,)).fetchall()
        return {json.loads(r[0])["seq"]: json.loads(r[0]) for r in linhas}

    def _passo(self, nome, fn):
        self.seq += 1
        if self.seq in self.replay:
            gravado = self.replay[self.seq]
            if gravado["passo"] != nome:
                raise RuntimeError(f"log divergente na posição {self.seq}: gravado {gravado['passo']!r}, esperado {nome!r}")
            return gravado["saida"]
        conn = self.banco.conn
        em_transacao = conn.in_transaction  # passo aninhado (ex.: refinamento) herda a transação do passo externo
        if not em_transacao:
            conn.execute("BEGIN IMMEDIATE")  # efeitos no ledger + evento do passo: tudo ou nada
        try:
            saida = json.loads(json.dumps(fn(), default=str))
            conn.execute("INSERT INTO evento_auditoria(tipo,sujeito,detalhes,criado_em) VALUES('orq_passo',?,?,?)",
                         (self.run_id, json.dumps({"seq": self.seq, "passo": nome, "saida": saida}, ensure_ascii=False,
                                                   sort_keys=True), esquema.agora()))
        except BaseException:
            if not em_transacao:
                conn.execute("ROLLBACK")
            raise
        if not em_transacao:
            conn.execute("COMMIT")
        return saida

    # --- fluxo -------------------------------------------------------------------------------------------------------
    def executar(self, run_id, semente_conceito):
        self.run_id, self.seq, self.replay = run_id, 0, self._carregar(run_id)
        b, c, orc = self.banco, self.comp, self.orc
        sessoes, revisoes, desfecho, tri, ana, versao_id = 0, 0, None, None, {}, None

        mem = self._passo("memoria", lambda: self.memoria)  # o snapshot (com hash) fica no log; nunca consulta o ledger vivo
        conceito = self._passo("conceito", lambda: self._novo_conceito(semente_conceito, mem))

        for round_ in range(1, orc.max_rounds + 1):
            rec = self._passo(f"receita:{round_}", lambda: c.planejar_receita(conceito, round_))
            cand = self._passo(f"candidata:{round_}", lambda: self._nova_versao(conceito, rec, round_))
            versao_id = cand["versao_id"]
            val = self._passo(f"validade:{round_}", lambda: c.validar(cand))
            if not val["ok"]:
                if revisoes >= orc.max_revisoes_receita:
                    desfecho = "conceito_esgotado"
                    break
                revisoes = self._refinar(run_id, versao_id, round_, revisoes, "validade_reprovada", val.get("detalhe", ""))
                continue
            if sessoes + orc.n_triagem > orc.max_sessoes:
                desfecho = "orcamento_esgotado"
                break
            self._isolar(cand)
            tri = self._passo(f"triagem:{round_}:{orc.n_triagem}", lambda: c.triar(cand, orc.n_triagem))
            sessoes += orc.n_triagem
            ampliado = False
            while True:
                ana = self._passo(f"analise:{round_}:{'a' if ampliado else 'i'}", lambda: c.analisar(cand, tri))
                acao = decidir(tri["rotulo"], tri["passes"], tri["pontuadas"], ana["falhas"], revisoes, orc.max_revisoes_receita, ampliado)
                if acao != "ampliar":
                    break
                extra = orc.n_ampliado - orc.n_triagem
                if sessoes + extra > orc.max_sessoes:
                    desfecho = "orcamento_esgotado"
                    break
                self._isolar(cand)
                tri = self._passo(f"triagem:{round_}:{orc.n_ampliado}", lambda: c.triar(cand, orc.n_ampliado))
                sessoes += extra
                ampliado = True
            if desfecho:
                break
            if acao in ("corrigir_validade", "endurecer"):
                revisoes = self._refinar(run_id, versao_id, round_, revisoes, acao, json.dumps(ana["falhas"], sort_keys=True))
                continue
            desfecho = acao
            break
        else:
            desfecho = "conceito_esgotado"
        desfecho = desfecho or "conceito_esgotado"

        self._passo("experiencia", lambda: self._registrar(conceito, versao_id, desfecho, tri, ana, sessoes))
        return {"run_id": run_id, "desfecho": desfecho, "aceita": False, "sessoes_usadas": sessoes, "revisoes_receita": revisoes,
                "braco": self.braco, "conceito_id": conceito["conceito_id"], "versao_id": versao_id}

    # --- efeitos persistentes, sempre dentro de um passo (idempotentes pela retomada) ------------------------------------
    def _novo_conceito(self, semente, mem):
        d = self.comp.gerar_conceito(semente, mem)
        cid = self.banco.inserir("conceito", {"nome": d["nome"], "dominio": d["dominio"], "modalidade": d.get("modalidade"),
                                              "abordagem_raciocinio": d.get("abordagem_raciocinio"), "descricao": d.get("descricao")})
        return {**d, "conceito_id": cid}

    def _nova_versao(self, conceito, rec, round_):
        cand = self.comp.construir_candidata(rec, round_)
        rid = self.banco.inserir("receita", {"conceito_id": conceito["conceito_id"], "nome": rec["nome"], "pergunta": rec.get("pergunta")})
        fid = self.banco.inserir("familia", {"conceito_id": conceito["conceito_id"], "receita_id": rid, "nome": f"{conceito['nome']}:{rec['nome']}",
                                             "botoes": rec.get("botoes", {}), "validade_min": 0.0, "validade_max": 1.0})
        vid = self.banco.inserir("versao", {"familia_id": fid, "hash_arquivos": cand["hash"], "selada": 0})
        return {**cand, "receita_id": rid, "familia_id": fid, "versao_id": vid}

    def _refinar(self, run_id, versao_id, round_, revisoes, motivo, diff):
        self._passo(f"refinamento:{round_}", lambda: {"id": self.banco.inserir("refinamento", {
            "versao_id": versao_id, "round": round_, "motivo": motivo, "diff_resumido": {"detalhe": diff},
            "autorizado_por": "orquestrador:regra_prefixada", "valor_juiz": None, "eixo_juiz": "ambiente"})})
        return revisoes + 1

    def _isolar(self, cand):
        ctx = getattr(self.comp, "contexto_solver", None)
        if not callable(ctx):  # falha fechado: sem declaração do que o solver enxerga, não há sessão
            raise PermissionError("componentes sem contexto_solver: isolamento do solver não pode ser verificado")
        exigir_isolamento_solver(ctx(cand))

    def _registrar(self, conceito, versao_id, desfecho, tri, ana, sessoes):
        positiva = desfecho == "promover_para_confirmacao"
        fato = json.dumps({"desfecho": desfecho, "triagem": {k: (tri or {}).get(k) for k in ("pontuadas", "passes", "rotulo")},
                           "falhas": (ana or {}).get("falhas")}, sort_keys=True, ensure_ascii=False)
        hip = (ana or {}).get("hipotese") or "sem hipótese transferível registrada (triagem exploratória; não transferir sem replicação)"
        eid = memoria.registrar_experiencia(self.banco, conceito_id=conceito["conceito_id"], evidencia="positiva" if positiva else "negativa",
                                            hipotese=hip, escopo="familia", confirmacao="observada", sessoes=sessoes, ambiente="exploratorio",
                                            versao_id=versao_id, fato_observado=fato)
        return {"experiencia_id": eid, "sha": hashlib.sha256(fato.encode()).hexdigest()[:12]}
