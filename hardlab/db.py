"""SQLite (WAL) do HardLab: schema versionado por PRAGMA user_version, transações explícitas e log de eventos."""
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

VERSAO = 15
SCHEMA = [None, """
CREATE TABLE fonte (id INTEGER PRIMARY KEY, tipo TEXT NOT NULL, ident TEXT NOT NULL, titulo TEXT, ano TEXT, licenca TEXT,
  url TEXT, extra TEXT, status TEXT, motivo TEXT, verificada_em TEXT, hash TEXT, criada_em TEXT NOT NULL, UNIQUE (tipo, ident));
CREATE TABLE fonte_versao (id INTEGER PRIMARY KEY, fonte_id INTEGER NOT NULL REFERENCES fonte(id), quando TEXT NOT NULL,
  status TEXT, meta TEXT, hash TEXT);
CREATE TABLE busca (id INTEGER PRIMARY KEY, consulta TEXT NOT NULL, conector TEXT NOT NULL, quando TEXT NOT NULL, n INTEGER);
CREATE TABLE busca_resultado (busca_id INTEGER NOT NULL REFERENCES busca(id), fonte_id INTEGER NOT NULL REFERENCES fonte(id),
  posicao INTEGER, PRIMARY KEY (busca_id, fonte_id));
CREATE TABLE hipotese (id TEXT PRIMARY KEY, titulo TEXT, competencia TEXT, dificuldade TEXT, dados TEXT, oracle TEXT,
  verificacao TEXT, status TEXT, autor TEXT, atualizada_em TEXT);
CREATE TABLE hipotese_versao (id INTEGER PRIMARY KEY, hipotese_id TEXT NOT NULL REFERENCES hipotese(id), quando TEXT,
  autor TEXT, snapshot TEXT);
CREATE TABLE evidencia (hipotese_id TEXT NOT NULL REFERENCES hipotese(id), ev_id TEXT NOT NULL,
  origem TEXT NOT NULL CHECK (origem IN ('publica', 'interna')), fonte_id INTEGER REFERENCES fonte(id), ref_interna TEXT,
  nota TEXT, PRIMARY KEY (hipotese_id, ev_id), CHECK ((origem = 'publica') = (fonte_id IS NOT NULL)));
CREATE TABLE criterio (hipotese_id TEXT NOT NULL REFERENCES hipotese(id), nome TEXT NOT NULL, valor TEXT, evidencias TEXT,
  nota TEXT, PRIMARY KEY (hipotese_id, nome));
CREATE TABLE run (run_id TEXT PRIMARY KEY, task TEXT, versao TEXT, modelo TEXT, agente TEXT, status TEXT, motivo TEXT,
  reprovados TEXT, digest TEXT, alerta TEXT, passos INTEGER, origem_dir TEXT, importado_em TEXT);
CREATE TABLE gate (caminho TEXT PRIMARY KEY, nome TEXT, hipotese TEXT, sha_preregistro TEXT, veredito TEXT, status TEXT,
  problemas TEXT, avisos TEXT, importado_em TEXT);
CREATE TABLE job (id INTEGER PRIMARY KEY, tipo TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'fila',
  tentativas INTEGER NOT NULL DEFAULT 0, erro TEXT, resultado TEXT, criado_em TEXT, iniciado_em TEXT, terminado_em TEXT);
CREATE TABLE evento (id INTEGER PRIMARY KEY, quando TEXT NOT NULL, tipo TEXT NOT NULL, sujeito TEXT, detalhe TEXT);
CREATE INDEX job_fila ON job (status, id);
""", """
CREATE TABLE fonte_ident (tipo TEXT NOT NULL, ident TEXT NOT NULL, fonte_id INTEGER NOT NULL REFERENCES fonte(id),
  PRIMARY KEY (tipo, ident));
INSERT INTO fonte_ident SELECT tipo, ident, id FROM fonte;
CREATE INDEX fonte_ident_fonte ON fonte_ident (fonte_id);
ALTER TABLE fonte ADD COLUMN natureza TEXT;
ALTER TABLE fonte ADD COLUMN resumo TEXT;
ALTER TABLE fonte_versao ADD COLUMN metodo TEXT;
ALTER TABLE busca ADD COLUMN pagina TEXT;
ALTER TABLE busca ADD COLUMN rejeitados INTEGER NOT NULL DEFAULT 0;
ALTER TABLE busca ADD COLUMN url TEXT;
ALTER TABLE busca_resultado ADD COLUMN novo INTEGER;
CREATE TABLE cache_http (url TEXT PRIMARY KEY, quando REAL NOT NULL, corpo BLOB NOT NULL);
CREATE TABLE agenda (id INTEGER PRIMARY KEY, consulta TEXT NOT NULL, conector TEXT NOT NULL, n INTEGER NOT NULL,
  intervalo_h REAL NOT NULL, proxima REAL NOT NULL, ativa INTEGER NOT NULL DEFAULT 1, UNIQUE (consulta, conector));
""", """
CREATE TABLE caracteristica (run_id TEXT PRIMARY KEY REFERENCES run(run_id), versao_extrator INTEGER NOT NULL,
  dados TEXT NOT NULL, quando TEXT);
CREATE TABLE rotulo (id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES run(run_id), classe TEXT, categoria TEXT,
  veredito TEXT, autor TEXT, evidencias TEXT NOT NULL, aceito INTEGER NOT NULL, erros TEXT, quando TEXT);
""", """
ALTER TABLE hipotese ADD COLUMN ficha TEXT;
""", """
CREATE TABLE mensagem_agente (n INTEGER PRIMARY KEY, id TEXT, papel TEXT, tarefa TEXT, revisa TEXT, recebida_em TEXT,
  json TEXT NOT NULL, valida INTEGER NOT NULL, erros TEXT);
CREATE UNIQUE INDEX mensagem_valida ON mensagem_agente (id) WHERE valida = 1;
CREATE TABLE afirmacao (msg_id TEXT NOT NULL, id TEXT NOT NULL, tipo TEXT, texto TEXT, evidencias TEXT, status TEXT,
  PRIMARY KEY (msg_id, id));
CREATE TABLE experimento (id TEXT PRIMARY KEY, pasta TEXT NOT NULL, selo_sha TEXT NOT NULL, selado_em TEXT NOT NULL,
  status TEXT NOT NULL, veredito TEXT, motivo TEXT);
CREATE TABLE execucao (n INTEGER PRIMARY KEY, experimento_id TEXT NOT NULL REFERENCES experimento(id), papel TEXT, cmd TEXT,
  limites TEXT, rc INTEGER, classe TEXT NOT NULL, motivo TEXT, parede_s REAL, cpu_s REAL, maxrss_kb INTEGER,
  stdout_fim TEXT, stderr_fim TEXT, artefatos TEXT, rede_isolada INTEGER, quando TEXT);
""", """
CREATE TABLE auditoria (id INTEGER PRIMARY KEY, alvo TEXT NOT NULL, arvore_sha TEXT NOT NULL, quando TEXT, achados TEXT NOT NULL,
  bloqueios INTEGER NOT NULL);
""", """
CREATE TABLE descarte (origem TEXT PRIMARY KEY, tema TEXT, veredito TEXT, motivo TEXT, texto TEXT, importado_em TEXT);
CREATE TABLE sinal (fonte_id INTEGER NOT NULL REFERENCES fonte(id), tipo TEXT NOT NULL, frase TEXT NOT NULL,
  PRIMARY KEY (fonte_id, tipo, frase));
""", """
CREATE TABLE tarefa_publica (ident TEXT PRIMARY KEY, tipo TEXT, titulo TEXT, corpo TEXT, estado TEXT, subarea TEXT,
  passou INTEGER, trials INTEGER, url TEXT, origem TEXT NOT NULL, gerado_em TEXT);
""", """
CREATE TABLE previsao (sha TEXT PRIMARY KEY, experimento_id TEXT NOT NULL REFERENCES experimento(id), versao TEXT NOT NULL,
  conteudo TEXT NOT NULL, criada_em TEXT NOT NULL);
""", """
CREATE TABLE conclusao (sha TEXT PRIMARY KEY, experimento_id TEXT NOT NULL REFERENCES experimento(id), veredito TEXT NOT NULL,
  enunciado TEXT NOT NULL, nivel TEXT, avaliacao TEXT NOT NULL, criada_em TEXT NOT NULL);
""", """
CREATE TABLE observacao (id INTEGER PRIMARY KEY, sha TEXT NOT NULL UNIQUE, experimento_id TEXT NOT NULL REFERENCES experimento(id),
  eixo TEXT CHECK (eixo IS NULL OR eixo IN ('dados_disponiveis', 'licenca', 'metodologia_referencia', 'oracle_viavel', 'dificuldade_observada')),
  tipo TEXT, fonte TEXT NOT NULL CHECK (fonte IN ('experimento', 'agente_real', 'simulacao')), artefato_sha TEXT NOT NULL,
  resultado_bruto TEXT, resultado_validado TEXT NOT NULL CHECK (resultado_validado IN ('GO', 'NO-GO', 'INCONCLUSIVO', 'INVALIDO')),
  origem INTEGER REFERENCES observacao(id), independente INTEGER NOT NULL, hipotese TEXT, nao_atualiza TEXT NOT NULL,
  conteudo TEXT NOT NULL, criada_em TEXT NOT NULL);
CREATE TABLE diagnostico (id INTEGER PRIMARY KEY, sha TEXT NOT NULL UNIQUE, alvo TEXT NOT NULL, autor TEXT NOT NULL,
  conteudo TEXT NOT NULL, criada_em TEXT NOT NULL);
CREATE TRIGGER observacao_u BEFORE UPDATE ON observacao BEGIN SELECT RAISE(ABORT, 'observacao: append-only'); END;
CREATE TRIGGER observacao_d BEFORE DELETE ON observacao BEGIN SELECT RAISE(ABORT, 'observacao: append-only'); END;
CREATE TRIGGER diagnostico_u BEFORE UPDATE ON diagnostico BEGIN SELECT RAISE(ABORT, 'diagnostico: append-only'); END;
CREATE TRIGGER diagnostico_d BEFORE DELETE ON diagnostico BEGIN SELECT RAISE(ABORT, 'diagnostico: append-only'); END;
CREATE TRIGGER previsao_u BEFORE UPDATE ON previsao BEGIN SELECT RAISE(ABORT, 'previsao: append-only'); END;
CREATE TRIGGER previsao_d BEFORE DELETE ON previsao BEGIN SELECT RAISE(ABORT, 'previsao: append-only'); END;
CREATE TRIGGER conclusao_u BEFORE UPDATE ON conclusao BEGIN SELECT RAISE(ABORT, 'conclusao: append-only'); END;
CREATE TRIGGER conclusao_d BEFORE DELETE ON conclusao BEGIN SELECT RAISE(ABORT, 'conclusao: append-only'); END;
CREATE TRIGGER experimento_u BEFORE UPDATE ON experimento WHEN OLD.veredito IS NOT NULL OR NEW.selo_sha IS NOT OLD.selo_sha
  OR NEW.pasta IS NOT OLD.pasta OR NEW.selado_em IS NOT OLD.selado_em
  BEGIN SELECT RAISE(ABORT, 'experimento: selo e veredito decidido são imutáveis'); END;
CREATE TRIGGER experimento_d BEFORE DELETE ON experimento BEGIN SELECT RAISE(ABORT, 'experimento: append-only'); END;
""", """
CREATE TABLE competencia (id TEXT PRIMARY KEY, nome TEXT NOT NULL, definicao TEXT NOT NULL, evidencia_necessaria TEXT NOT NULL,
  confusores TEXT NOT NULL, criada_em TEXT NOT NULL);
CREATE TABLE tarefa_competencia (id INTEGER PRIMARY KEY, tarefa TEXT NOT NULL, competencia TEXT NOT NULL REFERENCES competencia(id),
  papel TEXT NOT NULL CHECK (papel IN ('exigida', 'isolada')), contraste TEXT,
  status TEXT NOT NULL CHECK (status IN ('hipotese', 'sustentada', 'refutada', 'inconclusiva')),
  modelo TEXT, scaffold TEXT, justificativa TEXT NOT NULL, criada_em TEXT NOT NULL);
CREATE TABLE tentativa (id INTEGER PRIMARY KEY, sha TEXT NOT NULL UNIQUE, experimento_id TEXT REFERENCES experimento(id),
  tarefa TEXT NOT NULL, modelo TEXT NOT NULL, scaffold TEXT NOT NULL, repeticao INTEGER NOT NULL, semente INTEGER,
  fonte TEXT NOT NULL CHECK (fonte IN ('agente_real', 'simulacao')), passou INTEGER, assinatura TEXT, motivo_fim TEXT NOT NULL,
  parede_s REAL, tokens_gerados INTEGER, traco TEXT NOT NULL, conteudo TEXT NOT NULL, criada_em TEXT NOT NULL);
CREATE TRIGGER competencia_u BEFORE UPDATE ON competencia BEGIN SELECT RAISE(ABORT, 'competencia: append-only'); END;
CREATE TRIGGER competencia_d BEFORE DELETE ON competencia BEGIN SELECT RAISE(ABORT, 'competencia: append-only'); END;
CREATE TRIGGER tarefa_competencia_u BEFORE UPDATE ON tarefa_competencia BEGIN SELECT RAISE(ABORT, 'tarefa_competencia: append-only'); END;
CREATE TRIGGER tarefa_competencia_d BEFORE DELETE ON tarefa_competencia BEGIN SELECT RAISE(ABORT, 'tarefa_competencia: append-only'); END;
CREATE TRIGGER tentativa_u BEFORE UPDATE ON tentativa BEGIN SELECT RAISE(ABORT, 'tentativa: append-only'); END;
CREATE TRIGGER tentativa_d BEFORE DELETE ON tentativa BEGIN SELECT RAISE(ABORT, 'tentativa: append-only'); END;
""", """
CREATE TABLE refinamento_etapa (
  experimento_id TEXT NOT NULL REFERENCES experimento(id),
  etapa INTEGER NOT NULL CHECK (etapa > 0),
  direcao TEXT NOT NULL CHECK (direcao IN ('pedido', 'resposta')),
  conteudo TEXT NOT NULL, quando TEXT NOT NULL,
  PRIMARY KEY (experimento_id, etapa, direcao));
CREATE TRIGGER refinamento_etapa_u BEFORE UPDATE ON refinamento_etapa BEGIN SELECT RAISE(ABORT, 'refinamento_etapa: append-only'); END;
CREATE TRIGGER refinamento_etapa_d BEFORE DELETE ON refinamento_etapa BEGIN SELECT RAISE(ABORT, 'refinamento_etapa: append-only'); END;
CREATE TRIGGER refinamento_etapa_i BEFORE INSERT ON refinamento_etapa WHEN EXISTS (
  SELECT 1 FROM refinamento_etapa WHERE experimento_id=NEW.experimento_id AND etapa=NEW.etapa AND direcao=NEW.direcao)
  BEGIN SELECT RAISE(ABORT, 'refinamento_etapa: append-only'); END;
""", """
CREATE TABLE refinamento_despacho (
  experimento_id TEXT NOT NULL REFERENCES experimento(id),
  etapa INTEGER NOT NULL CHECK (etapa > 0),
  tipo TEXT NOT NULL CHECK (tipo IN ('reserva', 'comprovante')),
  conteudo TEXT NOT NULL, quando TEXT NOT NULL,
  PRIMARY KEY (experimento_id, etapa, tipo));
CREATE TRIGGER refinamento_despacho_u BEFORE UPDATE ON refinamento_despacho
  BEGIN SELECT RAISE(ABORT, 'refinamento_despacho: append-only'); END;
CREATE TRIGGER refinamento_despacho_d BEFORE DELETE ON refinamento_despacho
  BEGIN SELECT RAISE(ABORT, 'refinamento_despacho: append-only'); END;
CREATE TRIGGER refinamento_despacho_i BEFORE INSERT ON refinamento_despacho WHEN EXISTS (
  SELECT 1 FROM refinamento_despacho WHERE experimento_id=NEW.experimento_id AND etapa=NEW.etapa AND tipo=NEW.tipo)
  BEGIN SELECT RAISE(ABORT, 'refinamento_despacho: append-only'); END;
""", """
CREATE TABLE frontier_event (
  experimento_id TEXT NOT NULL REFERENCES experimento(id),
  slot INTEGER NOT NULL,
  tipo TEXT NOT NULL CHECK ((slot=0 AND tipo='gate') OR (slot>0 AND tipo IN ('reserva','recibo'))),
  trial_id TEXT UNIQUE CHECK ((tipo='recibo') = (trial_id IS NOT NULL)),
  conteudo TEXT NOT NULL, quando TEXT NOT NULL,
  PRIMARY KEY (experimento_id, slot, tipo));
CREATE TRIGGER frontier_event_u BEFORE UPDATE ON frontier_event
  BEGIN SELECT RAISE(ABORT, 'frontier_event: append-only'); END;
CREATE TRIGGER frontier_event_d BEFORE DELETE ON frontier_event
  BEGIN SELECT RAISE(ABORT, 'frontier_event: append-only'); END;
CREATE TRIGGER frontier_event_i BEFORE INSERT ON frontier_event WHEN EXISTS (
  SELECT 1 FROM frontier_event WHERE (experimento_id=NEW.experimento_id AND slot=NEW.slot AND tipo=NEW.tipo)
  OR trial_id=NEW.trial_id) BEGIN SELECT RAISE(ABORT, 'frontier_event: append-only'); END;
"""]


def agora():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def conectar(caminho):
    """Abre (e migra até VERSAO) o banco. Autocommit; operações compostas usam tx()."""
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(caminho, isolation_level=None, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    for n in range(c.execute("PRAGMA user_version").fetchone()[0] + 1, VERSAO + 1):
        c.executescript(f"BEGIN; {SCHEMA[n]} PRAGMA user_version={n}; COMMIT;")
    return c


_SP = iter(range(10 ** 12))


@contextmanager
def tx(c):
    """Transação: BEGIN IMMEDIATE por fora (trava de escrita já na entrada); SAVEPOINT quando aninhada."""
    if c.in_transaction:
        sp = f"sp{next(_SP)}"
        c.execute(f"SAVEPOINT {sp}")
        try:
            yield
            c.execute(f"RELEASE {sp}")
        except BaseException:
            c.execute(f"ROLLBACK TO {sp}")
            c.execute(f"RELEASE {sp}")
            raise
        return
    c.execute("BEGIN IMMEDIATE")
    try:
        yield
        c.execute("COMMIT")
    except BaseException:
        c.execute("ROLLBACK")
        raise


def evento(c, _tipo, _sujeito=None, **detalhe):
    c.execute("INSERT INTO evento (quando, tipo, sujeito, detalhe) VALUES (?, ?, ?, ?)",
              (agora(), _tipo, _sujeito, json.dumps(detalhe, ensure_ascii=False, default=str)))
