"""Fila persistente no SQLite + worker. Falha de handler = infraestrutura (job 'falhou'), nunca resultado científico."""
import json
import re
import time
import xml.etree.ElementTree as ET

from . import db
from . import conhecimento as kb
from . import conectores as cn
from .ponte import av

HANDLERS = {}
PRIVADO = re.compile(r"(/home/|~/|file:|\\)")  # ponytail: guarda mínima de saída; ampliar com lista de termos privados se preciso


def handler(tipo):
    def reg(f):
        HANDLERS[tipo] = f
        return f
    return reg


def enfileirar(c, tipo, payload):
    if tipo not in HANDLERS:
        raise ValueError(f"tipo de job desconhecido: {tipo}")
    if tipo == "buscar" and PRIVADO.search(str(payload.get("consulta", ""))):
        raise ValueError("consulta com caminho local: conteúdo interno não sai do host")
    with db.tx(c):
        cur = c.execute("INSERT INTO job (tipo, payload, criado_em) VALUES (?, ?, ?)", (tipo, json.dumps(payload), db.agora()))
        db.evento(c, "job_enfileirado", str(cur.lastrowid), tipo=tipo)
    return cur.lastrowid


def enfileirar_verificacoes(c):
    """Um job por fonte citada em evidência pública (as que pesam na triagem)."""
    ids = [r[0] for r in c.execute("SELECT DISTINCT fonte_id FROM evidencia WHERE fonte_id IS NOT NULL ORDER BY fonte_id")]
    return [enfileirar(c, "verificar", {"fonte_id": i}) for i in ids]


@handler("verificar")
def _verificar(c, p, get):
    f = c.execute("SELECT * FROM fonte WHERE id = ?", (p["fonte_id"],)).fetchone()
    try:
        titulo, ano, lic, extra, url = cn.consultar(f["tipo"], f["ident"], get)
        kb.registrar_verificacao(c, f["id"], "ok", titulo, ano, lic, extra, url)
        return {"status": "ok"}
    except av.NaoEncontrado:
        kb.registrar_verificacao(c, f["id"], "nao_encontrado")
        return {"status": "nao_encontrado"}
    except (OSError, ValueError, KeyError, ET.ParseError) as e:
        kb.registrar_verificacao(c, f["id"], "erro_rede", motivo=f"{type(e).__name__}: {e}"[:300])
        return {"status": "erro_rede"}


@handler("buscar")
def _buscar(c, p, get):
    out = cn.buscar(p["fonte"], p["consulta"], int(p.get("n", 10)), p.get("pagina", 1), cn.cacheado(c, get, p.get("ttl_s", 86400)))
    with db.tx(c):
        bid = c.execute("INSERT INTO busca (consulta, conector, quando, n, pagina, rejeitados, url) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (p["consulta"], p["fonte"], db.agora(), len(out["registros"]), str(p.get("pagina", 1)),
                         out["rejeitados"], out["url"])).lastrowid
        for i, r in enumerate(out["registros"]):
            fid, nova = kb.upsert_registro_novo(c, r)
            c.execute("INSERT OR IGNORE INTO busca_resultado (busca_id, fonte_id, posicao, novo) VALUES (?, ?, ?, ?)",
                      (bid, fid, i, int(nova)))
    return {"busca_id": bid, "n": len(out["registros"]), "rejeitados": out["rejeitados"], "proxima": out["proxima"]}


def _reivindicar(c):
    with db.tx(c):
        j = c.execute("SELECT * FROM job WHERE status = 'fila' ORDER BY id LIMIT 1").fetchone()
        if j:
            c.execute("UPDATE job SET status = 'rodando', tentativas = tentativas + 1, iniciado_em = ? WHERE id = ?", (db.agora(), j["id"]))
    return j


def worker(c, uma_vez=False, get=None, pausa=2.0):
    """Processa a fila. uma_vez=True: esvazia e volta. Devolve quantos jobs terminaram (feitos ou falhos)."""
    get = get or av._get
    n = 0
    cn.disparar_agendadas(c)
    while True:
        j = _reivindicar(c)
        if j is None:
            if uma_vez:
                return n
            time.sleep(pausa)
            cn.disparar_agendadas(c)
            continue
        t0 = time.monotonic()
        try:
            res = HANDLERS[j["tipo"]](c, json.loads(j["payload"]), get)
            c.execute("UPDATE job SET status = 'feito', resultado = ?, terminado_em = ? WHERE id = ?", (json.dumps(res), db.agora(), j["id"]))
            db.evento(c, "job_feito", str(j["id"]), tipo=j["tipo"], s=round(time.monotonic() - t0, 3), **res)
        except Exception as e:  # infraestrutura: registra e segue
            c.execute("UPDATE job SET status = 'falhou', erro = ?, terminado_em = ? WHERE id = ?",
                      (f"{type(e).__name__}: {e}"[:500], db.agora(), j["id"]))
            db.evento(c, "job_falhou", str(j["id"]), tipo=j["tipo"], erro=f"{type(e).__name__}: {e}"[:300])
        n += 1
