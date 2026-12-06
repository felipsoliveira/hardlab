"""Memória de experiências: fatos observados e hipóteses transferíveis separados."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .esquema import agora

NIVEIS = {"observada": 0, "replicada_em_sementes_novas": 1, "confirmada_cega_independente": 2, "refutada": 3}


def registrar_experiencia(banco, *, conceito_id, evidencia, hipotese, escopo, confirmacao="observada", sessoes=0,
                          ic=None, ambiente="exploratorio", familia_id=None, versao_id=None, fato_observado=None,
                          origem=None, origem_hash=None, origem_chave=None, veredito_original=None):
    if evidencia not in {"positiva", "negativa"}:
        raise ValueError("evidencia deve ser positiva ou negativa")
    if confirmacao not in NIVEIS:
        raise ValueError("nível de confirmação inválido")
    payload = {"conceito_id":conceito_id,"familia_id":familia_id,"versao_id":versao_id,"evidencia":evidencia,
               "hipotese":hipotese,"escopo_transferencia":escopo,"confirmacao":confirmacao,"sessoes":sessoes,
               "ic":ic,"ambiente":ambiente,"fato_observado":fato_observado,"veredito_original":veredito_original,"origem":origem,
               "origem_hash":origem_hash,"origem_chave":origem_chave,"criado_em":agora()}
    try:
        return banco.inserir("experiencia", payload)
    except Exception as exc:
        if origem_chave and "UNIQUE" in str(exc):
            return None
        raise


def _ambientes_visiveis(ambiente):
    if ambiente == "dev":
        return ("dev", "exploratorio")
    if ambiente == "exploratorio":
        return ("dev", "exploratorio")
    if ambiente == "confirmacao_cega":
        return ("dev", "exploratorio", "confirmacao_cega")
    raise ValueError("ambiente inválido")


def recuperar(banco, conceito=None, familia=None, palavras_chave=None, ambiente="dev", min_confirmacao="observada"):
    if min_confirmacao not in NIVEIS:
        raise ValueError("min_confirmacao inválido")
    visiveis = _ambientes_visiveis(ambiente)
    rows = banco.conn.execute("SELECT e.*, c.nome AS conceito_nome, f.nome AS familia_nome, c.palavras_chave AS termos FROM experiencia e JOIN conceito c ON c.id=e.conceito_id LEFT JOIN familia f ON f.id=e.familia_id ORDER BY e.id").fetchall()
    termos = [str(x).casefold() for x in (palavras_chave or [])]
    out = []
    for row in rows:
        r = dict(row)
        if r["ambiente"] not in visiveis or NIVEIS[r["confirmacao"]] < NIVEIS[min_confirmacao]:
            continue
        if conceito is not None and str(conceito) not in (str(r["conceito_id"]), r["conceito_nome"]):
            continue
        if familia is not None and str(familia) not in (str(r["familia_id"]), r["familia_nome"]):
            continue
        if termos:
            hay = " ".join([r["conceito_nome"], r["familia_nome"] or "", r["hipotese"], r["escopo_transferencia"], r["termos"] or ""]).casefold()
            if not all(t in hay for t in termos):
                continue
        for field in ("ic", "termos"):
            if r.get(field):
                try: r[field] = json.loads(r[field])
                except (TypeError, json.JSONDecodeError): pass
        out.append(r)
    return out


def congelar(banco, *, excluir_conceitos=(), ate_id=None, ambiente="dev", min_confirmacao="observada"):
    """Snapshot IMUTÁVEL de memória para o braço com memória: só experiências com id <= ate_id (default: o maior id atual), sem os
    conceitos excluídos (conceitos-semente do estudo). Devolve o objeto entregue ao gerador, com hash; não muda se o ledger crescer."""
    excl = {str(x) for x in excluir_conceitos}
    teto = ate_id if ate_id is not None else (banco.conn.execute("SELECT COALESCE(MAX(id),0) FROM experiencia").fetchone()[0])
    rows = [r for r in recuperar(banco, ambiente=ambiente, min_confirmacao=min_confirmacao)
            if r["id"] <= teto and r["conceito_nome"] not in excl and str(r["conceito_id"]) not in excl]
    evid = [{"id": r["id"], "evidencia": r["evidencia"], "fato_observado": r["fato_observado"], "hipotese_transferivel": r["hipotese"],
             "escopo_transferencia": r["escopo_transferencia"], "confirmacao": r["confirmacao"], "sessoes": r["sessoes"], "ic": r["ic"],
             "familia": r["familia_nome"]} for r in rows]
    corpo = {"ambiente": ambiente, "ate_id": teto, "excluidos": sorted(excl), "total": len(evid),
             "positivas": sum(e["evidencia"] == "positiva" for e in evid), "negativas": sum(e["evidencia"] == "negativa" for e in evid),
             "evidencias": evid}
    sha = hashlib.sha256(json.dumps(corpo, sort_keys=True, default=str).encode()).hexdigest()
    return {**corpo, "sha256": sha}


def resumir_para_gerador(banco, *, ambiente="dev", conceito=None, familia=None, palavras_chave=None, min_confirmacao="observada", componente="gerador"):
    if ambiente == "dev" and componente == "solver":
        raise PermissionError("solver não pode acessar memória de desenvolvimento")
    if ambiente == "confirmacao_cega" and componente == "solver":
        raise PermissionError("solver não pode receber memória durante confirmação cega")
    rows = recuperar(banco, conceito=conceito, familia=familia, palavras_chave=palavras_chave,
                     ambiente=ambiente, min_confirmacao=min_confirmacao)
    return {"ambiente":ambiente,"total":len(rows),"positivas":sum(r["evidencia"] == "positiva" for r in rows),
            "negativas":sum(r["evidencia"] == "negativa" for r in rows),
            "evidencias":[{"evidencia":r["evidencia"],"fato_observado":r["fato_observado"],
                           "hipotese_transferivel":r["hipotese"],"escopo_transferencia":r["escopo_transferencia"],
                           "confirmacao":r["confirmacao"],"sessoes":r["sessoes"],"ic":r["ic"],"familia":r["familia_nome"]} for r in rows]}


def _classificar(ident, obj):
    v = str(obj.get("veredito", obj.get("rotulo", ""))).upper()
    if "GKT-DOSE" in ident:
        return ("positiva" if v in {"SUSTENTADO", "GO"} else "negativa", "observada", "Taxas de passe decresceram entre prefixos GK-T; resultado local ao modelo/versão.")
    if "DUAL-CTMC" in ident:
        return ("negativa" if v in {"NO-GO", "FALHA"} else "positiva", "observada", "A especificação explícita coincide com passes nesta versão; não generalizar para CTMCs.")
    if "X-C5.1" in ident:
        tentativas = obj.get("tentativas", {})
        d_falhas = sum(1 for k, item in tentativas.items() if str(k).startswith("gk-D") and item.get("passou_verificador") == 0) if isinstance(tentativas, dict) else 0
        return ("positiva" if d_falhas >= 2 else "negativa", "replicada_em_sementes_novas", "D1/D4/D5 foram reprovadas como confiança indevida em 3 de 5 instâncias D; replicação inicial em sementes novas, não confirmação cega independente.")
    if "X-C5" in ident:
        return ("positiva" if v in {"SUSTENTADO", "GO"} else "negativa", "observada", "Resultado de piloto exploratório C5; não é confirmação independente.")
    return ("negativa" if v in {"NO-GO", "FALHA"} else "positiva", "observada", "Resultado histórico registrado sem alegação de generalização.")


def importar_historico(banco, identificador, caminho, *, conceito_id, familia_id=None):
    """Lê resultado.json/RESUMO sem alterar fonte; importação repetida é idempotente."""
    path = Path(caminho)
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if path.suffix.lower() == ".json":
        obj = json.loads(raw.decode("utf-8"))
    else:
        text = raw.decode("utf-8", errors="replace")
        obj = {"veredito": next((line.split(":",1)[1].strip() for line in text.splitlines() if "veredito" in line.casefold()), ""), "resumo":text[:4000]}
    evidencia, nivel, hipotese = _classificar(identificador, obj)
    origem_chave = f"{identificador}:{digest}"
    n = obj.get("n_pontuadas", {})
    passes = obj.get("passes", {})
    sessoes = sum(n.values()) if isinstance(n, dict) else int(obj.get("pontuaveis", 0) or 0)
    if not sessoes and isinstance(passes, (int, float)):
        sessoes = int(obj.get("pontuaveis", 0) or 0)
    fato = json.dumps({"veredito_original":obj.get("veredito", ""),"resultado":obj}, ensure_ascii=False, sort_keys=True)
    cur = banco.conn.execute("SELECT id FROM experiencia WHERE origem_chave=?", (origem_chave,)).fetchone()
    if cur:
        return 0
    registrar_experiencia(banco, conceito_id=conceito_id, familia_id=familia_id, evidencia=evidencia, hipotese=hipotese,
                          escopo=f"Somente {identificador} e configuração original", confirmacao=nivel, sessoes=sessoes,
                          ambiente="exploratorio", fato_observado=fato, veredito_original=str(obj.get("veredito", "")), origem=str(path), origem_hash=digest,
                          origem_chave=origem_chave)
    return 1
