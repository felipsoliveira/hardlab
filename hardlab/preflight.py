"""PreflightGate (C0): validação não destrutiva de um pacote de experimento ANTES do selo.

Tudo roda numa cópia descartável: hardlab/, o pacote, o histórico CSV e uma cópia do banco (com o id liberado).
O banco real só é lido. Nada de observação científica é registrado. Status:
  READY        todas as checagens passaram (única condição para `selar`)
  BLOCKED      alguma checagem falhou
  INCONCLUSIVE nenhuma falhou, mas alguma não pôde ser avaliada (pane, timeout)
O preflight não substitui auditoria científica nem garante sucesso: ele pega defeitos de preparação
(import, caminho, coluna, vazamento entre critérios, parser incompatível com o formato real, controle vazio).

Manifesto opcional `preflight.json` no pacote:
  {"experimento", "criterio", "tipo", "registrar", "decidir", "executor", "coletor", "orcamento_parede_s",
   "metamorfico": [{"nome", "esperado": "GO"|"NO-GO", "variantes": {nome: {"bruto": arq | {trecho_url: arq}, "real": bool}
                                                                       | {"observacao": arq}}}]}
`bruto` alimenta o coletor com urlopen substituído (rede bloqueada); `observacao` vai direto para o decidir.
"""
import ast
import csv
import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from . import ativo, auditoria, db, evidencia, experimentos

RAIZ = Path(__file__).resolve().parents[1]
BANCO = RAIZ / "data" / "hardlab.db"
HISTORICO = RAIZ / "pesquisa" / "m10-historico-rotulos.csv"
SAIDAS = {"selo-hardlab.json", "observacao.json", "resultado.json"}
ORDEM = ("estrutura", "id_livre", "sintaxe", "caminhos", "interpretes", "schema", "previsao", "vazamento",
         "controles", "metamorfico", "orcamento", "nao_destrutivo")
STUB = r'''import io, json, runpy, socket, sys, urllib.error, urllib.request
mapa = json.load(open(sys.argv[2]))
def _sem_rede(*a, **k):
    raise OSError("preflight: rede bloqueada")
socket.socket = socket.create_connection = _sem_rede
class R(io.BytesIO):
    status = 200
    def __enter__(s): return s
    def __exit__(s, *a): pass
    def getcode(s): return 200
def falso(req, *a, **k):
    url = req if isinstance(req, str) else req.full_url
    for trecho, arq in mapa.items():
        if trecho == "*" or trecho in url:
            return R(open(arq, "rb").read())
    raise urllib.error.URLError("preflight: sem fixture para " + url)
urllib.request.urlopen = falso
sys.argv = [sys.argv[1]]
runpy.run_path(sys.argv[0], run_name="__main__")
'''


def _sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _arvore(p):
    return {f.relative_to(p).as_posix(): _sha(f) for f in sorted(Path(p).rglob("*"))
            if f.is_file() and "__pycache__" not in f.parts and f.name not in SAIDAS}


def _rodar(cmd, cwd, extra=None, timeout=120):
    env = {"PATH": "/usr/bin:/bin", "HOME": str(cwd), "LANG": "C.UTF-8", **(extra or {})}
    try:
        r = subprocess.run([str(x) for x in cmd], cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return None, "", f"timeout > {timeout} s"


def _ultima(err):
    linhas = [x for x in (err or "").strip().splitlines() if x.strip()]
    return linhas[-1] if linhas else "sem stderr"


def _constantes(py):
    try:
        return [n.value for n in ast.walk(ast.parse(Path(py).read_text())) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    except SyntaxError:
        return []


def _modulos(py):
    mods = set()
    for n in ast.walk(ast.parse(Path(py).read_text())):
        if isinstance(n, ast.Import):
            mods |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
            mods.add(n.module.split(".")[0])
    return mods - {"hardlab"}  # hardlab é testado dinamicamente (depende do sys.path montado pelo script)


def _sandbox(pasta, banco, historico, exp_id):
    tmp = Path(tempfile.mkdtemp(prefix="hardlab-preflight-"))
    repo = tmp / "repo"
    shutil.copytree(RAIZ / "hardlab", repo / "hardlab", ignore=shutil.ignore_patterns("__pycache__"))
    pkg = repo / "experimentos" / pasta.name
    shutil.copytree(pasta, pkg, ignore=shutil.ignore_patterns("__pycache__", *SAIDAS))
    (repo / "pesquisa").mkdir()
    shutil.copy2(historico, repo / "pesquisa" / "m10-historico-rotulos.csv")
    (repo / "data").mkdir()
    alvo = repo / "data" / "hardlab.db"
    src, dst = sqlite3.connect(f"file:{banco}?mode=ro", uri=True), sqlite3.connect(alvo)
    src.backup(dst)
    src.close(), dst.close()
    db.conectar(alvo).close()  # migra a cópia, se preciso
    x = sqlite3.connect(alvo)  # cópia descartável: libera o id para o ensaio
    for t in ("experimento_d", "previsao_d", "observacao_d", "conclusao_d"):
        x.execute(f"DROP TRIGGER IF EXISTS {t}")
    for t in ("previsao", "execucao", "observacao", "conclusao"):
        x.execute(f"DELETE FROM {t} WHERE experimento_id = ?", (exp_id,))
    x.execute("DELETE FROM experimento WHERE id = ?", (exp_id,))
    x.commit()
    x.close()
    return tmp, repo, pkg


def verificar(pasta, exp_id=None, banco=BANCO, historico=HISTORICO, python=sys.executable):
    pasta, banco = Path(pasta).resolve(), Path(banco).resolve()
    man = json.loads((pasta / "preflight.json").read_text()) if (pasta / "preflight.json").exists() else {}
    exp_id = exp_id or man.get("experimento") or pasta.name
    nomes = {k: man.get(k, d) for k, d in (("registrar", "registrar_previsao.py"), ("decidir", "decidir.py"),
                                            ("executor", "executar_piloto.py"), ("coletor", "coletar.py"))}
    R = {}

    def res(nome, ok, *ev):
        R[nome] = {"ok": ok, "evidencias": [e for e in ev if e]}

    antes = (_sha(banco), _arvore(pasta))
    py = sorted(pasta.rglob("*.py"))

    faltam = [a for a in ("PREREGISTRO.md", "controle_pos.py", "controle_neg.py", *nomes.values()) if not (pasta / a).exists()]
    res("estrutura", not faltam and not (pasta / "selo-hardlab.json").exists(), *[f"falta {a}" for a in faltam],
        "já selado: selo-hardlab.json existe" if (pasta / "selo-hardlab.json").exists() else None)
    rc = sqlite3.connect(f"file:{banco}?mode=ro", uri=True)
    usado = rc.execute("SELECT 1 FROM experimento WHERE id = ?", (exp_id,)).fetchone()
    rc.close()
    res("id_livre", not usado, f"id {exp_id} já existe no banco real: crie id/versão nova" if usado else None)

    erros = []
    for f in py:
        try:
            ast.parse(f.read_text())
        except SyntaxError as e:
            erros.append(f"{f.name}:{e.lineno}: {e.msg}")
    res("sintaxe", not erros, *erros)

    viol = []
    for f in py:
        for s in _constantes(f):
            if s.startswith("/") and not s.startswith("//") and "\n" not in s and len(s) < 300:
                if str(banco) in s or str(RAIZ / "data") in s:
                    viol.append(f"{f.name}: acesso direto ao banco real ({s})")
                elif not Path(s).exists():
                    viol.append(f"{f.name}: caminho absoluto inexistente {s}")
    res("caminhos", not viol, *viol)

    interp = sorted({s for s in _constantes(pasta / nomes["executor"]) if Path(s).name.startswith("python") and s.startswith("/")}) \
        if (pasta / nomes["executor"]).exists() else []
    interp = interp or [python]
    ev, ok = [], True
    for i in interp:
        if not Path(i).exists():
            ok = False
            ev.append(f"interpretador inexistente: {i}")
            continue
        for f in [nomes["coletor"], nomes["decidir"], "controle_pos.py", "controle_neg.py"]:
            if not (pasta / f).exists() or "sintaxe" in R and not R["sintaxe"]["ok"]:
                continue
            mods = sorted(_modulos(pasta / f))
            code, out, err = _rodar([i, "-c", "import importlib.util, json, sys; print(json.dumps({m: importlib.util.find_spec(m) is not None "
                                     "for m in sys.argv[1:]}))", *mods], pasta, timeout=60)
            falta = [m for m, achou in json.loads(out or "{}").items() if not achou] if code == 0 else [_ultima(err)]
            if falta:
                ok = False
                ev.append(f"{f} com {i}: módulos ausentes {falta}")
    res("interpretes", ok, *ev, f"interpretadores: {interp}")

    tmp, repo, pkg = _sandbox(pasta, banco, historico, exp_id)
    try:
        sc = db.conectar(repo / "data" / "hardlab.db")
        versao = sc.execute("PRAGMA user_version").fetchone()[0]
        tabelas = {r[0] for r in sc.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        falta_t = {"experimento", "execucao", "previsao", "observacao"} - tabelas
        res("schema", versao == db.VERSAO and not falta_t, f"user_version {versao} (código: {db.VERSAO})",
            f"tabelas ausentes: {sorted(falta_t)}" if falta_t else None)

        payload = None
        if not (pkg / nomes["registrar"]).exists():
            res("previsao", False, f"falta {nomes['registrar']}")
        else:
            experimentos.preregistrar(sc, exp_id, pkg, sorted(_arvore(pkg)))
            sc.commit()
            code, out, err = _rodar([python, pkg / nomes["registrar"]], pkg, {"HARDLAB_EXP": str(pkg)})
            linhas = sc.execute("SELECT sha, conteudo FROM previsao WHERE experimento_id = ?", (exp_id,)).fetchall()
            ida = [r for r in linhas if json.dumps(json.loads(r["conteudo"]), sort_keys=True, ensure_ascii=False) == r["conteudo"]
                   and hashlib.sha256(r["conteudo"].encode()).hexdigest() == r["sha"]]
            if code is None:
                res("previsao", None, f"{nomes['registrar']}: {err}")
            elif code != 0:
                res("previsao", False, f"{nomes['registrar']} falhou: {_ultima(err)}")
            else:
                res("previsao", bool(linhas) and len(ida) == len(linhas), f"{len(linhas)} previsão(ões) gravada(s) na cópia",
                    "conteúdo/sha não sobrevivem à ida e volta" if len(ida) != len(linhas) else None)
                payload = json.loads(linhas[-1]["conteudo"])["previsao"] if linhas else None

        if payload is None:
            res("vazamento", None, "sem previsão para inspecionar")
        else:
            with (repo / "pesquisa" / "m10-historico-rotulos.csv").open(newline="", encoding="utf-8") as fh:
                hist = evidencia.historico(sc, list(csv.DictReader(fh)))
            cands, v = payload.get("candidatos") or [], []
            ids = [x.get("id") for x in cands]
            if not cands:
                v.append("previsão sem lista de candidatos")
            if payload.get("selecao") not in ids:
                v.append(f"seleção {payload.get('selecao')!r} fora dos candidatos")
            for x in cands:
                if x.get("criterio") not in ativo.EIXOS:
                    v.append(f"{x.get('id')}: critério {x.get('criterio')!r} fora dos eixos {ativo.EIXOS}")
                    continue
                e = ativo.posterior_beta(hist, x["criterio"], x.get("tipo"))
                p = x.get("p", (payload.get("posteriors_por_candidato") or {}).get(x.get("id"), {}).get("media"))
                if p is None or abs(p - e["media"]) > 1e-9:
                    v.append(f"{x['id']}: p={p} ≠ posterior exato de ({x['criterio']}, {x.get('tipo')}) = {e['media']:.4f} (n={e['n']})")
            for eixo, post in (payload.get("criterios") or {}).items():
                tipos = {x.get("tipo") for x in cands if x.get("criterio") == eixo}
                if eixo in ativo.EIXOS and tipos and isinstance(post, dict) and post.get("n"):
                    ok_ = [ativo.posterior_beta(hist, eixo, t) for t in tipos]
                    if not any(post["n"] == e["n"] and abs(post["media"] - e["media"]) < 1e-9 for e in ok_):
                        v.append(f"posterior de {eixo} (n={post['n']}, média {post['media']:.4f}) usa evidência de tipo fora dos candidatos {sorted(tipos)}")
            res("vazamento", not v, *v)

        ev, ok = [], True
        for nome, deve_passar in (("controle_pos.py", True), ("controle_neg.py", False)):
            if not (pkg / nome).exists():
                continue
            fonte = (pkg / nome).read_text()
            # ponytail: heurística textual; controle que não toca regra, coletor ou observação não testa nada
            if not any(k in fonte for k in ("decidir", "coletar", "observacao", "resultado", "runpy", "subprocess", "import ")):
                ok = False
                ev.append(f"{nome} não exercita a regra (não lê dados nem chama decidir/coletor)")
            code, _, err = _rodar([interp[0], pkg / nome], pkg, {"HARDLAB_EXP": str(pkg)})
            if code is None:
                ok = ok and None
                ev.append(f"{nome}: {err}")
            elif (code == 0) != deve_passar:
                ok = False
                ev.append(f"{nome}: rc={code}, esperado {'0' if deve_passar else '≠0'} ({_ultima(err)})")
        res("controles", ok, *ev)

        grupos = man.get("metamorfico") or []
        if not grupos:
            res("metamorfico", False, "sem grupos metamórficos no preflight.json: regra de formato/parser não testada")
        else:
            falta = []
            if not any(g["esperado"] == "GO" and len(g["variantes"]) >= 2 for g in grupos):
                falta.append("falta grupo positivo com ≥2 representações equivalentes")
            if not any(g["esperado"] == "NO-GO" for g in grupos):
                falta.append("falta grupo negativo")
            if not any(v.get("real") for g in grupos for v in g["variantes"].values()):
                falta.append("nenhuma variante é amostra real do formato")
            eixo_ev = []

            def decidir(var):
                d = Path(tempfile.mkdtemp(dir=repo / "experimentos", prefix=pkg.name + "--"))
                shutil.copytree(pkg, d, dirs_exist_ok=True)
                if "bruto" in var:
                    mapa = var["bruto"] if isinstance(var["bruto"], dict) else {"*": var["bruto"]}
                    (d / "_mapa.json").write_text(json.dumps({k: str((pasta / a).resolve()) for k, a in mapa.items()}))
                    (d / "_stub.py").write_text(STUB)
                    code, _, err = _rodar([interp[0], d / "_stub.py", d / nomes["coletor"], d / "_mapa.json"], d, {"HARDLAB_EXP": str(d)})
                    if code != 0:
                        raise RuntimeError(f"coletor: {_ultima(err)}")
                else:
                    shutil.copy2(pasta / var["observacao"], d / "observacao.json")
                code, _, err = _rodar([interp[0], d / nomes["decidir"]], d, {"HARDLAB_EXP": str(d)})
                if code != 0:
                    raise RuntimeError(f"decidir: {_ultima(err)}")
                r = json.loads((d / "resultado.json").read_text())
                if r.get("criterio") not in ativo.EIXOS or (man.get("criterio") and r.get("criterio") != man["criterio"]):
                    eixo_ev.append(f"resultado decide {r.get('criterio')!r}, pré-registro declara {man.get('criterio')!r}")
                outros = [k for k in ativo.EIXOS if k != r.get("criterio") and r.get(k) in ("GO", "NO-GO")]
                if outros:
                    eixo_ev.append(f"resultado decide eixos não testados: {outros}")
                return r.get("veredito")

            ach = auditoria.metamorfico(decidir, [{**g, "variantes": dict(g["variantes"])} for g in grupos])
            bloq = [a for a in ach if a["severidade"] == "bloqueio"]
            ok = False if (falta or bloq or eixo_ev) else (None if ach else True)
            res("metamorfico", ok, *falta, *[f"[{a['codigo']}] {a['detalhe']}" for a in ach], *sorted(set(eixo_ev)))

        lim = {}
        if (pasta / nomes["executor"]).exists():
            for n in ast.walk(ast.parse((pasta / nomes["executor"]).read_text())):
                if isinstance(n, ast.Dict):
                    for k, val in zip(n.keys, n.values):
                        if isinstance(k, ast.Constant) and k.value in ("parede_s", "arquivo_mb") and isinstance(val, ast.Constant):
                            lim[k.value] = val.value
        teto = man.get("orcamento_parede_s", 1200)
        res("orcamento", {"parede_s", "arquivo_mb"} <= set(lim) and lim["parede_s"] <= teto, f"limites no executor: {lim}",
            f"teto declarado: {teto} s" if lim.get("parede_s", 0) <= teto else f"parede_s {lim['parede_s']} > teto {teto}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    depois = (_sha(banco), _arvore(pasta))
    res("nao_destrutivo", antes == depois, None if antes == depois else "banco real ou pacote mudaram durante o preflight")
    oks = [R[k]["ok"] for k in ORDEM]
    status = "BLOCKED" if False in oks else "INCONCLUSIVE" if None in oks else "READY"
    return {"experimento": exp_id, "status": status, "checagens": {k: R[k] for k in ORDEM}, "arquivos": antes[1]}


def selar(c, exp_id, pasta, arquivos, **kw):
    """Único caminho de selo prospectivo: preflight READY na cópia e, depois, os mesmos bytes selados no banco real."""
    banco = c.execute("PRAGMA database_list").fetchone()[2]
    rep = verificar(pasta, exp_id, banco=banco, **kw)
    falhas = {k: v["evidencias"] for k, v in rep["checagens"].items() if v["ok"] is not True}
    db.evento(c, "preflight", exp_id, status=rep["status"], falhas=falhas, arquivos=rep["arquivos"])
    c.commit()
    if rep["status"] != "READY":
        raise ValueError(f"preflight {rep['status']}: {falhas}")
    if _arvore(Path(pasta).resolve()) != rep["arquivos"]:
        raise ValueError("pacote mudou entre o preflight e o selo")
    experimentos.preregistrar(c, exp_id, pasta, arquivos)
    return rep
