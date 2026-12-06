"""Ledger SQLite isolado, append-only, para conhecimento da Fase II."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

PADRAO = Path("data/pesquisa-fase2.db")
AMBIENTES = {"dev", "exploratorio", "confirmacao_cega"}
NIVEIS = ("observada", "replicada_em_sementes_novas", "confirmada_cega_independente", "refutada")
JSON_FIELDS = {"botoes", "hash_arquivos", "diff_resumido", "ic", "detalhes", "palavras_chave"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS conceito (
 id INTEGER PRIMARY KEY, nome TEXT NOT NULL, dominio TEXT NOT NULL, modalidade TEXT, abordagem_raciocinio TEXT,
 descricao TEXT, palavras_chave TEXT NOT NULL DEFAULT '[]', supersede_id INTEGER REFERENCES conceito(id), criado_em TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS receita (
 id INTEGER PRIMARY KEY, conceito_id INTEGER NOT NULL REFERENCES conceito(id), nome TEXT NOT NULL, pergunta TEXT,
 construcao_ambiente TEXT, construcao_gabarito TEXT, verificacao TEXT, descricao TEXT, supersede_id INTEGER REFERENCES receita(id), criado_em TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS familia (
 id INTEGER PRIMARY KEY, conceito_id INTEGER NOT NULL REFERENCES conceito(id), receita_id INTEGER REFERENCES receita(id), nome TEXT NOT NULL,
 botoes TEXT NOT NULL, validade_min REAL NOT NULL, validade_max REAL NOT NULL, descricao TEXT, supersede_id INTEGER REFERENCES familia(id), criado_em TEXT NOT NULL,
 CHECK(validade_min <= validade_max));
CREATE TABLE IF NOT EXISTS versao (
 id INTEGER PRIMARY KEY, familia_id INTEGER NOT NULL REFERENCES familia(id), hash_arquivos TEXT NOT NULL,
 experimento_hardlab_id TEXT, selada INTEGER NOT NULL CHECK(selada IN (0,1)), criado_em TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS refinamento (
 id INTEGER PRIMARY KEY, versao_id INTEGER NOT NULL REFERENCES versao(id), round INTEGER NOT NULL CHECK(round > 0), motivo TEXT NOT NULL,
 diff_resumido TEXT NOT NULL, autorizado_por TEXT NOT NULL, valor_juiz REAL, eixo_juiz TEXT NOT NULL CHECK(eixo_juiz IN ('ambiente','dado_reservado')),
 supersede_id INTEGER REFERENCES refinamento(id), criado_em TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ambiente (
 id INTEGER PRIMARY KEY, nome TEXT NOT NULL CHECK(nome IN ('dev','exploratorio','confirmacao_cega')),
 versao_id INTEGER NOT NULL REFERENCES versao(id), componente TEXT NOT NULL, selo_validado INTEGER NOT NULL CHECK(selo_validado IN (0,1)),
 semente TEXT, criado_em TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS semente_usada (
 id INTEGER PRIMARY KEY, ambiente TEXT NOT NULL, versao_id INTEGER NOT NULL REFERENCES versao(id), semente TEXT NOT NULL,
 criado_em TEXT NOT NULL, UNIQUE(versao_id,semente));
CREATE TABLE IF NOT EXISTS experiencia (
 id INTEGER PRIMARY KEY, conceito_id INTEGER NOT NULL REFERENCES conceito(id), familia_id INTEGER REFERENCES familia(id), versao_id INTEGER REFERENCES versao(id),
 evidencia TEXT NOT NULL CHECK(evidencia IN ('positiva','negativa')), hipotese TEXT NOT NULL, escopo_transferencia TEXT NOT NULL,
 confirmacao TEXT NOT NULL CHECK(confirmacao IN ('observada','replicada_em_sementes_novas','confirmada_cega_independente','refutada')),
 sessoes INTEGER NOT NULL CHECK(sessoes >= 0), ic TEXT, ambiente TEXT NOT NULL CHECK(ambiente IN ('dev','exploratorio','confirmacao_cega')),
 fato_observado TEXT, veredito_original TEXT, origem TEXT, origem_hash TEXT, origem_chave TEXT UNIQUE, criado_em TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS vazamento (
 id INTEGER PRIMARY KEY, informacao TEXT NOT NULL CHECK(informacao IN ('gabarito','oracle','verificador','sementes_confirmacao')),
 componente TEXT NOT NULL, contexto TEXT NOT NULL, permitido INTEGER NOT NULL CHECK(permitido IN (0,1)), motivo TEXT, criado_em TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ficha_conceito (
 id INTEGER PRIMARY KEY, conceito_id INTEGER NOT NULL REFERENCES conceito(id), ficha TEXT NOT NULL, status TEXT NOT NULL,
 sha256 TEXT NOT NULL, supersede_id INTEGER REFERENCES ficha_conceito(id), criado_em TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS previsao_dificuldade (
 id INTEGER PRIMARY KEY, ficha_id INTEGER NOT NULL REFERENCES ficha_conceito(id), p_passe REAL NOT NULL CHECK(p_passe BETWEEN 0 AND 1),
 fonte TEXT NOT NULL, solver TEXT NOT NULL, criado_em TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS evento_auditoria (
 id INTEGER PRIMARY KEY, tipo TEXT NOT NULL, sujeito TEXT, detalhes TEXT NOT NULL, criado_em TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS semente_confirmatoria_seal BEFORE INSERT ON semente_usada
 WHEN NEW.ambiente='confirmacao_cega' AND NOT EXISTS (SELECT 1 FROM versao WHERE id=NEW.versao_id AND selada=1)
 BEGIN SELECT RAISE(ABORT,'confirmacao_cega exige versão selada'); END;
CREATE TRIGGER IF NOT EXISTS semente_confirmatoria_nova BEFORE INSERT ON semente_usada
 WHEN NEW.ambiente='confirmacao_cega' AND EXISTS (SELECT 1 FROM semente_usada WHERE semente=NEW.semente)
 BEGIN SELECT RAISE(ABORT,'semente confirmatória já usada'); END;
CREATE TRIGGER IF NOT EXISTS ambiente_confirmatorio_seal BEFORE INSERT ON ambiente
 WHEN NEW.nome='confirmacao_cega' AND (NEW.selo_validado != 1 OR NOT EXISTS (SELECT 1 FROM versao WHERE id=NEW.versao_id AND selada=1))
 BEGIN SELECT RAISE(ABORT,'confirmacao_cega exige selo validado'); END;
CREATE TRIGGER IF NOT EXISTS auditoria_insert AFTER INSERT ON experiencia BEGIN
 INSERT INTO evento_auditoria(tipo,sujeito,detalhes,criado_em) VALUES('experiencia',CAST(NEW.id AS TEXT), '{}', NEW.criado_em); END;
"""
TABLES = {"previsao_dificuldade", "ficha_conceito", "conceito", "receita", "familia", "versao", "refinamento", "ambiente", "semente_usada", "experiencia", "vazamento", "evento_auditoria"}


def agora() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def exigir_sem_vazamento(contexto_do_solver):
    """Rejeita contexto suspeito/incompleto; uso do solver não pode alcançar reservas."""
    if not isinstance(contexto_do_solver, dict):
        raise PermissionError("vazamento: contexto do solver inválido")
    componente = contexto_do_solver.get("componente")
    if componente != "solver":
        return True
    if contexto_do_solver.get("acessou_reservado") is not False:
        raise PermissionError("vazamento: solver com acesso reservado ou estado desconhecido")
    reservadas = {"gabarito", "oracle", "verificador", "sementes_confirmacao"}
    informacoes = contexto_do_solver.get("informacoes_acessiveis")
    if not isinstance(informacoes, (list, tuple, set)):
        raise PermissionError("vazamento: inventário de informação do solver ausente")
    if reservadas.intersection(informacoes) or contexto_do_solver.get("informacao") in reservadas:
        raise PermissionError("vazamento: informação reservada para solver")
    return True


class Banco:
    """Banco independente; não importa nem abre hardlab.db."""
    def __init__(self, caminho=PADRAO):
        self.caminho = str(caminho)
        if self.caminho != ":memory:":
            Path(self.caminho).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.caminho, isolation_level=None, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        if self.caminho != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        for table in TABLES:  # inclui evento_auditoria: a trilha de auditoria também é imutável
            self.conn.executescript(f"CREATE TRIGGER IF NOT EXISTS {table}_u BEFORE UPDATE ON {table} BEGIN SELECT RAISE(ABORT,'{table}: append-only'); END; CREATE TRIGGER IF NOT EXISTS {table}_d BEFORE DELETE ON {table} BEGIN SELECT RAISE(ABORT,'{table}: append-only'); END;")

    def fechar(self):
        self.conn.close()

    def inserir(self, tabela, dados):
        if tabela not in TABLES - {"evento_auditoria"}:
            raise ValueError(f"tabela não gravável: {tabela}")
        d = dict(dados)
        for k in JSON_FIELDS & d.keys():
            if not isinstance(d[k], str):
                d[k] = json.dumps(d[k], ensure_ascii=False, sort_keys=True)
        d.setdefault("criado_em", agora())
        cols = ",".join(d)
        marks = ",".join("?" for _ in d)
        cur = self.conn.execute(f"INSERT INTO {tabela} ({cols}) VALUES ({marks})", tuple(d.values()))
        self.conn.execute("INSERT INTO evento_auditoria(tipo,sujeito,detalhes,criado_em) VALUES(?,?,?,?)",
                          (f"inserir_{tabela}", str(cur.lastrowid), json.dumps({k:v for k,v in d.items() if k not in JSON_FIELDS}, ensure_ascii=False, default=str), agora()))
        return cur.lastrowid

    def obter(self, tabela, ident):
        if tabela not in TABLES:
            raise ValueError("tabela desconhecida")
        row = self.conn.execute(f"SELECT * FROM {tabela} WHERE id=?", (ident,)).fetchone()
        return dict(row) if row else None

    def registrar_semente(self, ambiente, versao_id, semente, selada=False):
        if ambiente not in AMBIENTES:
            raise ValueError("ambiente inválido")
        if ambiente == "confirmacao_cega" and not selada:
            raise ValueError("confirmação cega exige selo")
        try:
            self.conn.execute("INSERT INTO semente_usada(ambiente,versao_id,semente,criado_em) VALUES(?,?,?,?)",
                              (ambiente, versao_id, str(semente), agora()))
        except sqlite3.IntegrityError as exc:
            if "UNIQUE" in str(exc):
                raise ValueError("semente já usada; confirmação exige sementes novas") from exc
            if "semente confirmatória" in str(exc):
                raise ValueError("semente já usada antes; confirmação exige sementes inéditas") from exc
            if "selad" in str(exc):
                raise ValueError("confirmação cega exige versão selada") from exc
            raise
        self.conn.execute("INSERT INTO evento_auditoria(tipo,sujeito,detalhes,criado_em) VALUES('semente',?,?,?)",
                          (str(versao_id), json.dumps({"ambiente":ambiente,"semente":str(semente)}), agora()))
        return True

    def registrar_ambiente(self, nome, versao_id, componente, *, selo_validado=False, semente=None):
        if nome not in AMBIENTES:
            raise ValueError("ambiente inválido")
        if nome == "confirmacao_cega" and (not selo_validado or semente is None):
            raise ValueError("confirmação cega exige selo validado e semente inédita")
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            if nome == "confirmacao_cega":
                self.registrar_semente(nome, versao_id, semente, selada=selo_validado)
            cur = self.conn.execute("INSERT INTO ambiente(nome,versao_id,componente,selo_validado,semente,criado_em) VALUES(?,?,?,?,?,?)",
                                    (nome, versao_id, componente, int(selo_validado), None if semente is None else str(semente), agora()))
            self.conn.execute("INSERT INTO evento_auditoria(tipo,sujeito,detalhes,criado_em) VALUES('ambiente',?,?,?)",
                              (str(cur.lastrowid), json.dumps({"nome":nome,"versao_id":versao_id,"componente":componente}, ensure_ascii=False), agora()))
            self.conn.execute("COMMIT")
            return cur.lastrowid
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise

    def registrar_vazamento(self, informacao, componente, contexto, permitido=False, motivo=None):
        return self.inserir("vazamento", {"informacao":informacao,"componente":componente,"contexto":contexto,"permitido":int(permitido),"motivo":motivo})

