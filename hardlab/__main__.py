"""CLI: python -m hardlab <comando>. Banco padrão: ./data/hardlab.db."""
import argparse
import json
from pathlib import Path

from . import conectores as cn
from . import db, fila, falhas, web
from . import conhecimento as kb

DB = Path("data/hardlab.db")


def main():
    ap = argparse.ArgumentParser(prog="hardlab")
    ap.add_argument("--db", default=str(DB))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    dsc = sub.add_parser("descartes", help="importa decisões negativas e avisa repetição (comparar no idioma dos descartes: pt-BR)")
    dsc.add_argument("--raiz", nargs="*", default=[]); dsc.add_argument("--similar")
    nv = sub.add_parser("novidade", help="compara um candidato com tarefas públicas do TB-Science (escreva em inglês)")
    nv.add_argument("texto", nargs="?"); nv.add_argument("--importar", help="data.json do tb-science-task-dashboard")
    sn = sub.add_parser("sinais", help="extrai sinais de dificuldade (frase literal) dos resumos públicos"); sn.add_argument("-k", type=int, default=20)
    i = sub.add_parser("importar"); i.add_argument("--hipoteses"); i.add_argument("--autor", default="local")
    i.add_argument("--runs", nargs="*", default=[]); i.add_argument("--gates", nargs="*", default=[])
    i.add_argument("--orcamento-s", type=float, help="timeout do agente (para fração do orçamento usada)")
    ro = sub.add_parser("importar-rotulos"); ro.add_argument("rotulos"); ro.add_argument("--runs", nargs="+", required=True)
    sub.add_parser("comparar")
    b = sub.add_parser("buscar"); b.add_argument("consulta"); b.add_argument("--fonte", default="arxiv", choices=cn.CONECTORES)
    b.add_argument("--n", type=int, default=10); b.add_argument("--pagina", default="1")
    ag = sub.add_parser("agendar"); ag.add_argument("consulta"); ag.add_argument("--fonte", default="openalex", choices=cn.CONECTORES)
    ag.add_argument("--n", type=int, default=25); ag.add_argument("--intervalo-h", type=float, default=168)
    co = sub.add_parser("consultar"); co.add_argument("texto"); co.add_argument("-k", type=int, default=10)
    sub.add_parser("metricas")
    inte = sub.add_parser("integridade", help="verifica selos, chaves e observações")
    inte.add_argument("--historico", type=Path, help="CSV legado opcional")
    au_ = sub.add_parser("auditar"); au_.add_argument("task"); au_.add_argument("--controles"); au_.add_argument("--dinamico", action="store_true")
    se_ = sub.add_parser("semantico"); se_.add_argument("texto"); se_.add_argument("-k", type=int, default=10)
    se_.add_argument("--modo", default="hibrido", choices=("hibrido", "lsa", "bm25"))
    pe = sub.add_parser("perguntar"); pe.add_argument("chave", choices=list(kb.PERGUNTAS))
    sub.add_parser("verificar")
    w = sub.add_parser("worker"); w.add_argument("--uma-vez", action="store_true")
    sub.add_parser("triagem"); sub.add_parser("status")
    s = sub.add_parser("web"); s.add_argument("--porta", type=int, default=8765)
    a = ap.parse_args()
    c = db.conectar(a.db)
    if a.cmd == "init":
        print(f"schema v{db.VERSAO} em {a.db}")
    elif a.cmd == "importar":
        if a.hipoteses:
            print("hipóteses:", kb.importar_hipoteses(c, a.hipoteses, a.autor))
        if a.runs:
            print("runs:", falhas.importar_runs(c, a.runs, a.orcamento_s))
        if a.gates:
            print("gates:", falhas.importar_gates(c, a.gates))
    elif a.cmd == "importar-rotulos":
        from .ponte import av
        steps = {t["trial"]: t.get("_steps") for t in av.coletar_realm(a.runs) + av.coletar(a.runs)}
        rot = [json.loads(x) for x in Path(a.rotulos).read_text().splitlines() if x.strip()]
        print(falhas.importar_rotulos(c, rot, steps))
    elif a.cmd == "comparar":
        print(falhas.relatorio_comparativo(c))
    elif a.cmd == "buscar":
        print("job", fila.enfileirar(c, "buscar", {"consulta": a.consulta, "fonte": a.fonte, "n": a.n, "pagina": a.pagina}))
    elif a.cmd == "agendar":
        cn.agendar(c, a.consulta, a.fonte, a.n, a.intervalo_h); print("agendada")
    elif a.cmd == "consultar":
        for r in kb.consultar(c, a.texto, a.k):
            print(f"{r['score']:.3f} | {r['tipo']}:{r['ident']} | {r['titulo']}")
    elif a.cmd == "perguntar":
        print(kb.PERGUNTAS[a.chave][0])
        for r in kb.perguntar(c, a.chave):
            print(json.dumps(r, ensure_ascii=False))
    elif a.cmd == "semantico":
        from . import semantica as se
        pasta = Path(a.db).parent / "indices"
        meta = se.construir(c, pasta)  # reconstrói só se o corpus mudou
        idx = se.carregar(c, pasta, exigir_atual=True)
        tit = dict(c.execute("SELECT id, titulo FROM fonte"))
        ident = {r[0]: f"{r[1]}:{r[2]}" for r in c.execute("SELECT id, tipo, ident FROM fonte")}
        print(f"# índice {meta['corpus_sha'][:12]} ({meta['n_docs']} docs, k={meta['k']}{', reutilizado' if meta['reutilizado'] else ''})")
        for d, sc in getattr(idx, a.modo)(a.texto, a.k):
            print(f"{sc:.4f} | {ident[d]} | {tit[d]}")
    elif a.cmd == "auditar":
        from . import auditoria as aud
        ach = aud.auditar(a.task, a.controles, a.dinamico)
        print("auditoria", aud.registrar(c, a.task, ach), f"bloqueios={sum(x['severidade'] == 'bloqueio' for x in ach)} avisos={sum(x['severidade'] == 'aviso' for x in ach)}")
        for x in ach:
            print(f"[{x['severidade']}] {x['codigo']} ({x['categoria']}): {x['detalhe']}")
    elif a.cmd == "metricas":
        print(json.dumps(kb.metricas_pesquisa(c), ensure_ascii=False, indent=1))
    elif a.cmd == "integridade":
        import csv
        from . import auditoria as aud, evidencia as evd
        leg = []
        if a.historico:
            with a.historico.open(encoding="utf-8") as f:
                leg = list(csv.DictReader(f))
        probs = evd.integridade(c, leg)
        print(f"integridade: {len(probs)} problema(s)")
        for p in probs:
            print("-", p)
        for (e,) in c.execute("SELECT id FROM experimento ORDER BY selado_em").fetchall():
            ach = aud.auditar_experimento(c, e)
            print(f"{e}: {evd.cronologia(c, e)}; " + (", ".join(f"[{x['severidade']}] {x['codigo']}" for x in ach) or "sem achados"))
    elif a.cmd == "verificar":
        print("jobs", fila.enfileirar_verificacoes(c))
    elif a.cmd == "worker":
        print("jobs processados:", fila.worker(c, uma_vez=a.uma_vez))
    elif a.cmd == "triagem":
        for r in kb.triagem(c):
            print(json.dumps(r, ensure_ascii=False))
    elif a.cmd == "status":
        print(web.pagina(c, "/saude")[1])
    elif a.cmd == "descartes":
        from . import descoberta as dc
        if a.similar:
            for x in dc.similares(c, a.similar):
                print(f"{x['score']:.3f} {'AVISO' if x['score'] >= dc.LIMIAR else '     '} {x['veredito']} | {x['origem']} | {x['motivo'][:100]}")
        else:
            print("descartes:", dc.importar_descartes(c, a.raiz))
    elif a.cmd == "novidade":
        from . import descoberta as dc
        if a.importar:
            man = json.loads((Path(a.importar).parent / "MANIFESTO.json").read_text())
            print("tarefas públicas:", dc.importar_tb_science(c, json.loads(Path(a.importar).read_text()), origem=f"{man['repo']}@{man['commit'][:12]}"))
        for x in dc.novidade(c, a.texto) if a.texto else []:
            tr = "" if x["trials"] is None else f" trials {x['passou']}/{x['trials']}"
            print(f"{x['score']:.3f} {'PARECIDO' if x['score'] >= dc.LIMIAR_NOVIDADE else '        '} {x['ident']} [{x['estado']}{tr}] {x['titulo'][:80]}")
    elif a.cmd == "sinais":
        from . import descoberta as dc
        print("fontes com resumo:", dc.extrair_sinais(c))
        for r in dc.ranking(c, a.k):
            print(r["tipos"], r["lista"], "|", r["ident"], "|", (r["titulo"] or "")[:90])
    elif a.cmd == "web":
        web.servir(a.db, a.porta)


if __name__ == "__main__":
    main()
