"""Extração mecânica de fases e ciclos de uma trajetória ATIF (M3).

Regras explícitas e versionadas (VERSAO): nada aqui é diagnóstico científico. As `sugestoes` são pistas para a leitura
humana; o rótulo (classe de falha) só entra com step_id + trecho literal conferidos (falhas.importar_rotulos).
  edicao     apply_patch/write/edit
  validacao  bash cujo comando casa VALIDACAO (check/verify/valid/compare/assert/sanity/test...)
  preparacao inspeção (read/glob/grep/list/todowrite ou bash só com comandos de INSPECAO) antes da 1ª execução
  analise    a mesma inspeção depois da 1ª execução
  execucao   qualquer outro bash
Ciclo completo: execução → (validação|análise) → edição → execução.
"""
import os
import re

from .ponte import av

VERSAO = 1
VALIDACAO = re.compile(r"\b(check|verif|valid|compar|assert|sanity|test)\w*", re.I)
INSPECAO = set("ls cat head tail find grep rg wc file du nproc free which echo pwd cd mkdir sed awk sort uniq less stat tree env "
               "printf true export source".split())
SCRIPT = re.compile(r"(?:python3?|bash|sh)\s+(?:-\S+\s+)*([\w./-]+\.(?:py|sh))|(?:^|[\s;&|])\./([\w.-]+)")
PATCH = re.compile(r"\*\*\* (?:Add|Update|Delete) File: (.+)")


def _so_inspecao(cmd):
    segs = [s.strip() for s in re.split(r"&&|\|\||;|\|", cmd) if s.strip()]
    return bool(segs) and all(s.split()[0] in INSPECAO for s in segs)


def eventos(steps):
    """Uma entrada por chamada de ferramenta: step_id, t, ferramenta, fase, script, editados, erro."""
    out, executou = [], False
    for s in steps or []:
        obs = " ".join(str(r.get("content", "")) for r in ((s.get("observation") or {}).get("results") or []))
        for tc in s.get("tool_calls") or []:
            fn, ag = tc.get("function_name"), tc.get("arguments") or {}
            cmd = str(ag.get("command") or "")
            e = {"step_id": s.get("step_id"), "t": av._ts(s), "ferramenta": fn, "script": None, "editados": [],
                 "erro": bool(av.SINAL_ERRO.search(obs))}
            if fn == "apply_patch":
                e["fase"], e["editados"] = "edicao", [os.path.basename(p.strip()) for p in PATCH.findall(str(ag.get("patchText", "")))]
            elif fn in ("write", "edit"):
                e["fase"], e["editados"] = "edicao", [os.path.basename(str(ag.get("filePath", "")))]
            elif fn == "bash" and not _so_inspecao(cmd):
                m = SCRIPT.search(cmd)
                e["script"] = os.path.basename(m[1] or m[2]) if m else None
                e["fase"] = "validacao" if VALIDACAO.search(cmd) else "execucao"
                executou = True
            else:
                e["fase"] = "analise" if executou else "preparacao"
            out.append(e)
    return out


def caracteristicas(steps, orcamento_s=None):
    """Agregados mecânicos de uma trajetória; {} sem trajetória."""
    if not steps:
        return {}
    ev = eventos(steps)
    execs, por_script, reexec, err_corr, ciclos, estado = {}, {}, 0, 0, 0, 0
    editado_desde = set()
    for e in ev:
        if e["fase"] == "edicao":
            editado_desde.update(e["editados"])
            if estado == 2:
                estado = 3
        elif e["fase"] in ("validacao", "analise"):
            if estado == 1:
                estado = 2
        if e["fase"] in ("execucao", "validacao") and e["script"]:
            sc = e["script"]
            por_script[sc] = por_script.get(sc, 0) + 1
            if sc in execs and sc in editado_desde:
                reexec += 1
                err_corr += execs[sc]["erro"]
            execs[sc] = e
            editado_desde.discard(sc)
        if e["fase"] == "execucao":
            if estado == 3:
                ciclos += 1
            estado = 1
    fases = {}
    for e in ev:
        fases[e["fase"]] = fases.get(e["fase"], 0) + 1
    i_ult_exec = max((i for i, e in enumerate(ev) if e["fase"] == "execucao"), default=None)
    val_final = i_ult_exec is not None and any(e["fase"] == "validacao" for e in ev[i_ult_exec + 1:])
    ult_ev = [e for e in ev if e["fase"] in ("execucao", "validacao")]
    ts = [e["t"] for e in ev if e["t"] is not None]
    dur = round(max(ts) - min(ts), 3) if ts else None
    tokens = sum(int((s.get("metrics") or {}).get(k) or 0) for s in steps for k in ("prompt_tokens", "completion_tokens"))
    sug = []
    if i_ult_exec is not None and not val_final:
        sug.append("sem validação após a última execução")
    if not reexec:
        sug.append("nenhuma reexecução após edição")
    if ult_ev and ult_ev[-1]["erro"]:
        sug.append("terminou com sinal de erro na última execução/validação")
    return {"versao_extrator": VERSAO, "chamadas": len(ev), "fases": fases, "execucoes_por_script": por_script,
            "reexecucoes_apos_edicao": reexec, "ciclos_erro_correcao": int(err_corr), "ciclos_completos": ciclos,
            "n_validacao": fases.get("validacao", 0), "validacao_apos_ultima_execucao": val_final,
            "erros": sum(e["erro"] for e in ev), "terminou_com_erro": bool(ult_ev and ult_ev[-1]["erro"]),
            "duracao_s": dur, "fracao_orcamento": round(dur / orcamento_s, 4) if dur is not None and orcamento_s else None,
            "tokens": tokens, "sugestoes": sug}
