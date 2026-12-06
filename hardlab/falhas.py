"""Inteligência sobre falhas (M1): runs de ladder e gates importados do avaliador, sem reinterpretar nada."""
import json
import statistics

from . import db
from . import trajetoria as tj
from .ponte import av

CLASSES = ("cientifica", "metodologica", "numerica", "infraestrutura", "interpretacao", "verificador", "inconclusiva")


def gravar_caracteristicas(c, run_id, steps, orcamento_s=None):
    f = tj.caracteristicas(steps, orcamento_s)
    if f:
        c.execute("INSERT OR REPLACE INTO caracteristica VALUES (?, ?, ?, ?)", (run_id, tj.VERSAO, json.dumps(f, ensure_ascii=False), db.agora()))
    return f


def importar_runs(c, dirs, orcamento_s=None):
    """Manifests da plataforma e jobs do Harbor (avaliador.coletar_realm + coletar). Idempotente por run_id.
    Grava também as características mecânicas da trajetória (orcamento_s = timeout do agente, se conhecido)."""
    trials = av.coletar_realm(dirs) + av.coletar(dirs)
    with db.tx(c):
        for t in trials:
            c.execute("INSERT OR REPLACE INTO run VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      (t["trial"], t.get("task"), t["versao"], t["modelo"], t["agente"], t["status"], t["motivo"],
                       json.dumps(t.get("reprovados") or []), t.get("digest"), t.get("alerta"), t["n_steps"],
                       ";".join(map(str, dirs)), db.agora()))
            gravar_caracteristicas(c, t["trial"], t.get("_steps"), orcamento_s)
        db.evento(c, "runs_importados", None, n=len(trials), dirs=[str(d) for d in dirs])
    return len(trials)


def importar_gates(c, raizes):
    gs = av.gates(raizes)
    with db.tx(c):
        for g in gs:
            c.execute("INSERT OR REPLACE INTO gate VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      (g["caminho"], g["gate"], g["hipotese"], g["sha_preregistro"], g["veredito"], g["status"],
                       json.dumps(g["problemas"], ensure_ascii=False), json.dumps(g["avisos"], ensure_ascii=False), db.agora()))
        db.evento(c, "gates_importados", None, n=len(gs))
    return len(gs)


def importar_rotulos(c, rotulos, steps_por_run):
    """Rótulos humanos: classe na taxonomia + validação do avaliador (autor, veredito × status, step_id e trecho literal).
    Rejeitados ficam gravados com os erros (aceito=0) e não entram em nenhum relatório de falha."""
    n = {"aceitos": 0, "rejeitados": 0}
    with db.tx(c):
        for r in rotulos:
            run = c.execute("SELECT status FROM run WHERE run_id = ?", (r.get("trial"),)).fetchone()
            erros = [] if r.get("classe") in CLASSES else [f"classe inválida: {r.get('classe')!r} (use {', '.join(CLASSES)})"]
            if run is None:
                erros.append("run desconhecido")
            else:
                erros += av.validar_rotulo(r, {r["trial"]: {"status": run["status"], "_steps": steps_por_run.get(r["trial"])}})
            c.execute("""INSERT INTO rotulo (run_id, classe, categoria, veredito, autor, evidencias, aceito, erros, quando)
                         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                      (r.get("trial"), r.get("classe"), r.get("categoria"), r.get("veredito"), r.get("autor"),
                       json.dumps(r.get("evidencias") or [], ensure_ascii=False), int(not erros), json.dumps(erros, ensure_ascii=False), db.agora()))
            n["aceitos" if not erros else "rejeitados"] += 1
        db.evento(c, "rotulos_importados", None, **n)
    return n


def _med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def comparar(c):
    """Agregados por (versão, modelo, status) sobre as características mecânicas. n < 10 = evidência limitada."""
    grupos = {}
    for r in c.execute("SELECT r.versao, r.modelo, r.status, k.dados FROM run r LEFT JOIN caracteristica k USING (run_id)"):
        grupos.setdefault((r["versao"], r["modelo"], r["status"]), []).append(json.loads(r["dados"]) if r["dados"] else None)
    out = []
    for (v, m, st), fs in sorted(grupos.items(), key=lambda x: tuple(map(str, x[0]))):
        com = [f for f in fs if f]
        out.append({"versao": v, "modelo": m, "status": st, "n": len(fs), "n_com_trajetoria": len(com),
                    "duracao_min_mediana": None if _med([f["duracao_s"] for f in com]) is None else round(_med([f["duracao_s"] for f in com]) / 60, 1),
                    "execucoes_mediana": _med([sum(f["execucoes_por_script"].values()) for f in com]),
                    "reexecucoes_apos_edicao_mediana": _med([f["reexecucoes_apos_edicao"] for f in com]),
                    "ciclos_completos_mediana": _med([f["ciclos_completos"] for f in com]),
                    "frac_validacao_final": round(sum(f["validacao_apos_ultima_execucao"] for f in com) / len(com), 2) if com else None,
                    "erros_mediana": _med([f["erros"] for f in com]), "evidencia_limitada": len(fs) < 10})
    return out


def relatorio_comparativo(c):
    L = ["# Comparativo mecânico por versão × modelo × status", "",
         "Extração mecânica (regras em trajetoria.py), não diagnóstico. Grupos com n < 10 = **evidência limitada**.", "",
         "| versão | modelo | status | n | com trajetória | duração (min, mediana) | execuções | reexec. após edição | ciclos completos | validação final | erros | nota |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    L += [f"| {x['versao']} | {x['modelo']} | {x['status']} | {x['n']} | {x['n_com_trajetoria']} | {x['duracao_min_mediana']} | "
          f"{x['execucoes_mediana']} | {x['reexecucoes_apos_edicao_mediana']} | {x['ciclos_completos_mediana']} | {x['frac_validacao_final']} | "
          f"{x['erros_mediana']} | {'evidência limitada' if x['evidencia_limitada'] else ''} |" for x in comparar(c)]
    return "\n".join(L) + "\n"
