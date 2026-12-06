"""Validação determinística de uma candidata no contrato Foundry v2 (sem solver, sem modelo).

Contrato v2 (pasta da candidata):
  gerar.py --seed N --out DIR       -> DIR/tarefa/{instruction.md, data/..., privado/{tarefa.json, gabarito.json, verificador.py}}
                                       gabarito.json traz "resposta": {chave: valor} no MESMO formato da resposta pedida
  oracle_a.py / oracle_b.py PUB OUT -> duas rotas algoritmicamente independentes, lendo SÓ a instância pública PUB
  incerteza.py PUB OUT              -> {chave: sigma}: erro-padrão do alvo atingível com os dados públicos (0 se exato)
  ingenuos.py --listar | PUB NOME OUT
  verificador: python3 verificador.py verificar <tarefa> <result.json> -> rc 0 e 1 linha JSON {"passou": bool, ...}

Todo script de candidata, ataque, solução válida ou oráculo cego roda pelo MESMO executor. O executor isolado (docker)
monta só o código saneado (ro), UMA instância pública (ro) e uma saída vazia; a geração privada nunca é montada.
O executor local não isola e por isso nunca aprova.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import os
import resource
import secrets
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

IMAGEM = "hardlab-agente:py311-np"
# 60 sementes: 0 falhas em 60 dá limite superior de 95% de 4,9% (com 20 sementes era 13,9%).
# Sem as sementes públicas de avaliação (4242, 777001, 9100003).
SEMENTES_PADRAO = (tuple(range(1, 11)) + (17, 101, 1009, 5003, 10007, 50021, 100003, 250007, 500009, 1000003, 1500007,
                   2000003, 2500009, 3000017, 3500017, 4000037, 4500007, 5000011, 5500003, 6000011, 6500003, 7000001,
                   7300003, 7600013, 7900001) + tuple(range(8000001, 8000011)) + tuple(range(8100001, 8100006))
                   + (8200001, 8200002, 8200003, 8200004, 9000001, 9100007, 9300001, 9500003, 9700001, 9900001))
FALHA_ORACULO_MAX = 0.10   # limite superior de 95% (Clopper-Pearson) da taxa de falha de cada rota
CONTROLE_MAX, DIVERSIDADE_MIN = 0.10, 0.5
N_MIN = 30                 # abaixo disso o limite de 95% com 0 falhas passa de 10%: não aprova
# K9 (revisado): sem regra universal de kσ. A candidata justifica a tolerância em tolerancia.json (grandeza, limite de
# informação com derivação, precisão científica necessária). O validador checa só duas consequências dessa justificativa:
#  - justiça: um estimador no limite de informação (erro ~ N(0, σ)) passa com probabilidade >= P_IDEAL_MIN em cada instância,
#    isto é, a verdade deslocada de ±Z_IDEAL·σ passa;
#  - informatividade: um erro de FATOR_PRECISAO × precisão científica declarada é reprovado (a tolerância não aceita
#    respostas que já não respondem à pergunta) e o limite de informação cabe dentro dessa precisão.
P_IDEAL_MIN, Z_IDEAL, FATOR_PRECISAO = 0.99, 2.5758, 1.25
GERAR_MAX_S, JOB_MAX_S, MEM_BYTES = 120, 300, 4 * 1024 ** 3
IGNORAR_CODIGO = shutil.ignore_patterns("privado", "tarefa", "*gabarito*", "aval", "*-interno", "__pycache__", "*.pyc")
_ATIVOS: set[int] = set()
_RUN_ID: str | None = None


# ---------- execução: sessão própria por job; timeout e sinal matam a árvore inteira ----------
def _limites():
    resource.setrlimit(resource.RLIMIT_AS, (MEM_BYTES, MEM_BYTES))
    resource.setrlimit(resource.RLIMIT_CPU, (JOB_MAX_S, JOB_MAX_S))


def _rodar(cmd, cwd=None, timeout=GERAR_MAX_S, env=None, limites=True):
    t0 = time.monotonic()
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         start_new_session=True, preexec_fn=_limites if limites else None)
    _ATIVOS.add(p.pid)
    try:
        out, err = p.communicate(timeout=timeout)
        return p.returncode, out, err, time.monotonic() - t0
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        return 124, "", "timeout", time.monotonic() - t0
    finally:
        _ATIVOS.discard(p.pid)


def _encerrar_tudo(*_):
    for pgid in list(_ATIVOS):
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if _RUN_ID and shutil.which("docker"):
        ids = subprocess.run(["docker", "ps", "-q", "--filter", f"label=foundry_run={_RUN_ID}"],
                             capture_output=True, text=True).stdout.split()
        if ids:
            subprocess.run(["docker", "kill", *ids], capture_output=True)
    raise SystemExit(143)


# ---------- saída exclusiva por execução: a execução mais nova assume; atrasados são guardados à parte ----------
def reservar_saida(saida, run_id):
    Path(str(saida) + ".lock").write_text(run_id)


def gravar_saida(saida, run_id, obj) -> bool:
    saida, lock = Path(saida), Path(str(saida) + ".lock")
    texto = json.dumps(obj, ensure_ascii=False, indent=1)
    if lock.exists() and lock.read_text() == run_id:
        tmp = Path(str(saida) + f".tmp-{run_id}")
        tmp.write_text(texto)
        os.replace(tmp, saida)
        lock.unlink()
        return True
    Path(str(saida) + f".rejeitado-{run_id}").write_text(texto)
    return False


# ---------- executores: mesma interface para todo script ----------
def _env_minimo(home):
    return {"PATH": "/usr/bin:/bin", "HOME": str(home), "OMP_NUM_THREADS": "1", "LANG": "C.UTF-8"}


def executor_local(jobs, codigo: Path, pub: Path, saida: Path, python: str, run_id: str):
    """Só desenvolvimento e testes: NÃO isola (o processo enxerga o disco do host). Nunca aprova."""
    for alias, script, extra, nome_out in jobs:
        _rodar([python, str(codigo / alias / script), str(pub), *extra, str(saida / nome_out)], cwd=saida,
               env=_env_minimo(saida), timeout=JOB_MAX_S)


RUNNER = '''import json, subprocess
for alias, script, extra, out in json.load(open("/o/_jobs.json")):
    try:
        subprocess.run(["python3", "/c/" + alias + "/" + script, "/pub", *extra, "/o/" + out], cwd="/o", timeout=%d)
    except subprocess.TimeoutExpired:
        pass
''' % JOB_MAX_S


def executor_docker(jobs, codigo: Path, pub: Path, saida: Path, python: str, run_id: str):
    """Ambiente do solver: código saneado (ro), UMA instância pública (ro), saída vazia; sem rede, 2 CPU, 4 GB, sem env do host."""
    (saida / "_jobs.json").write_text(json.dumps([[a, s, e, o] for a, s, e, o in jobs]))
    nome = f"foundry-{run_id}-{secrets.token_hex(3)}"
    cmd = ["docker", "run", "--rm", "--name", nome, "--label", f"foundry_run={run_id}", "--network", "none",
           "--cpus", "2", "--memory", "4g", "-e", "HOME=/o", "-v", f"{codigo}:/c:ro", "-v", f"{pub}:/pub:ro",
           "-v", f"{saida}:/o", "-w", "/o", IMAGEM, "python3", "/c/_runner.py"]
    if _rodar(cmd, timeout=JOB_MAX_S * len(jobs) + 60, limites=False)[0] == 124:
        subprocess.run(["docker", "kill", nome], capture_output=True)
    (saida / "_jobs.json").unlink(missing_ok=True)


def _preparar_codigo(raiz: Path, dirs: dict) -> Path:
    """Copia cada diretório de código, saneado (sem privado/, tarefa/, gabaritos, avaliações), para raiz/<alias>."""
    for alias, d in dirs.items():
        shutil.copytree(d, raiz / alias, ignore=IGNORAR_CODIGO)
    (raiz / "_runner.py").write_text(RUNNER)
    return raiz


# ---------- utilitários ----------
def _hash_dir(d: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(p for p in d.rglob("*") if p.is_file()):
        h.update(str(f.relative_to(d)).encode()); h.update(f.read_bytes())
    return h.hexdigest()


def _ler(p: Path):
    try:
        return json.loads(p.read_text())
    except Exception:
        return {}


def _verificar(tarefa: Path, resposta, python: str, dir_resp: Path):
    arq = dir_resp / f"resp-{secrets.token_hex(5)}.json"
    arq.write_text(resposta if isinstance(resposta, str) else json.dumps(resposta))
    meta = json.loads((tarefa / "privado" / "tarefa.json").read_text())
    rc, out, _, _ = _rodar([python, str(tarefa / "privado" / meta.get("verificador", "verificador.py")), "verificar",
                            str(tarefa), str(arq)])
    try:
        v = json.loads(out.strip().splitlines()[-1])
        ok = v.get("passou") if isinstance(v.get("passou"), bool) else None
    except Exception:
        ok = None
    return rc, ok


def _floats(x):
    if isinstance(x, bool):
        return
    if isinstance(x, float) and math.isfinite(x):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from _floats(v)
    elif isinstance(x, list):
        for v in x:
            yield from _floats(v)


def _vazou(tarefa: Path) -> bool:
    gab = json.loads((tarefa / "privado" / "gabarito.json").read_text())
    alvos = {s for v in _floats(gab) if len(f"{abs(v):.15g}".replace(".", "").lstrip("0")) >= 6
             for s in (repr(v), f"{v:.10g}", f"{v:.8g}")}
    return any(f.is_file() and "privado" not in f.relative_to(tarefa).parts
               and any(a in f.read_text(errors="ignore") for a in alvos) for f in tarefa.rglob("*"))


def _constante(respostas):
    """A melhor resposta fixa ingênua: mediana de cada chave numérica, moda das demais, sobre as respostas do oráculo."""
    chaves = set().union(*(r.keys() for r in respostas if isinstance(r, dict)))
    out = {}
    for k in chaves:
        vals = [r[k] for r in respostas if isinstance(r, dict) and k in r]
        nums = [v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
        out[k] = statistics.median(nums) if len(nums) == len(vals) else json.loads(Counter(map(json.dumps, vals)).most_common(1)[0][0])
    return out


def limite_superior(falhas: int, n: int, conf: float = 0.95) -> float:
    """Clopper-Pearson unilateral: maior p com P(X <= falhas | n, p) >= 1 - conf."""
    if n <= 0 or falhas >= n:
        return 1.0
    cdf = lambda p: sum(math.comb(n, k) * p ** k * (1 - p) ** (n - k) for k in range(falhas + 1))
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if cdf(mid) > 1 - conf else (lo, mid)
    return lo


def _auditar_rotas(cand: Path) -> tuple[set, set]:
    """K10 (revisado). Compartilhar constantes, bibliotecas e auxiliares é legítimo; compartilhar a lógica científica
    central não é. Defeito: sem rotas.json, rota que importa a outra, lógica central declarada como compartilhada, ou
    código local comum não declarado. Código comum declarado como auxiliar vira alerta para o auditor inspecionar."""
    defeitos, alertas = set(), set()
    decl = _ler(cand / "rotas.json")
    if not all(isinstance(decl.get(o), dict) and decl[o].get("logica_central") for o in ("oracle_a", "oracle_b")) \
            or not isinstance(decl.get("compartilhado", None), list):
        defeitos.add("K10_sem_declaracao_de_rotas")
        decl = {"compartilhado": []}
    declarados = {c.get("nome"): c.get("tipo") for c in decl["compartilhado"] if isinstance(c, dict)}
    if "logica_central" in declarados.values():
        defeitos.add("K10_logica_central_compartilhada")
    info = {}
    for o in ("oracle_a", "oracle_b"):
        arv = ast.parse((cand / f"{o}.py").read_text())
        mods = {a.name.split(".")[0] for n in ast.walk(arv) if isinstance(n, ast.Import) for a in n.names}
        mods |= {n.module.split(".")[0] for n in ast.walk(arv) if isinstance(n, ast.ImportFrom) and n.module}
        locais = {m for m in mods if (cand / f"{m}.py").exists() or (cand / m / "__init__.py").exists()}
        funcs = {f.name: hashlib.sha1(ast.dump(ast.Module(body=f.body, type_ignores=[])).encode()).hexdigest()
                 for f in ast.walk(arv) if isinstance(f, ast.FunctionDef) and len(f.body) >= 3}
        info[o] = (locais, funcs)
    (la, fa), (lb, fb) = info["oracle_a"], info["oracle_b"]
    if "oracle_a" in lb or "oracle_b" in la:
        defeitos.add("K10_rota_chama_a_outra")
    comuns = (la & lb) | {n for n, h in fa.items() if h in fb.values()}
    for nome in sorted(comuns):
        if nome not in declarados:
            defeitos.add("K10_compartilhamento_nao_declarado")
        elif declarados[nome] != "logica_central":
            alertas.add(f"K10_inspecionar_compartilhado:{nome}:{declarados[nome]}")
    return defeitos, alertas


def _rota_ok(falhas: int, n: int) -> bool:
    """n >= N_MIN: limite superior de 95% da falha <= 10%. Amostras menores (só testes) usam a taxa pontual e nunca aprovam."""
    return limite_superior(falhas, n) <= FALHA_ORACULO_MAX if n >= N_MIN else (n > 0 and falhas / n <= FALHA_ORACULO_MAX)


def classificar_k8(taxas: dict, n: int = len(SEMENTES_PADRAO)) -> dict:
    return {"K2_ok": _rota_ok(round((1 - taxas.get("oraculo_cego", 0.0)) * n), n), "n": n, "amostra_suficiente": n >= N_MIN,
            "ataques_acima_de_10pct": sorted(k for k, v in taxas.items() if k.startswith("ataque:") and v > CONTROLE_MAX),
            "solucoes_validas_reprovadas": sorted(k for k, v in taxas.items()
                                                  if k.startswith("solucao_valida:") and v < 1 - FALHA_ORACULO_MAX)}


# ---------- núcleo ----------
def _instancias(cand: Path, sementes, raiz: Path, python: str):
    """Gera cada semente 2x (determinismo) em raiz/priv com nomes opacos; raiz/priv nunca é montada no executor isolado."""
    priv = raiz / "priv"
    for s in sementes:
        d1, d2 = priv / secrets.token_hex(4), priv / secrets.token_hex(4)
        rc1, _, err1, dt1 = _rodar([python, str(cand / "gerar.py"), "--seed", str(s), "--out", str(d1)], cwd=cand)
        rc2, *_ = _rodar([python, str(cand / "gerar.py"), "--seed", str(s), "--out", str(d2)], cwd=cand)
        ok = not (rc1 or rc2)
        yield s, (d1 / "tarefa" if ok else None), (d2 / "tarefa" if ok else None), dt1, err1


def _publico(tarefa: Path, raiz: Path) -> tuple[Path, Path]:
    pub = raiz / "pub" / f"inst-{secrets.token_hex(4)}"
    shutil.copytree(tarefa, pub, ignore=shutil.ignore_patterns("privado"))
    saida = raiz / "out" / secrets.token_hex(4)
    saida.mkdir(parents=True)
    return pub, saida


def _iniciar(run_id):
    global _RUN_ID
    _RUN_ID = run_id or secrets.token_hex(8)
    return _RUN_ID


def validar(cand, sementes=SEMENTES_PADRAO, executor=executor_docker, python=sys.executable, run_id=None) -> dict:
    run_id = _iniciar(run_id)
    cand = Path(cand).resolve()
    defeitos, por_semente, respostas_a, gabaritos, tempos, zs, tarefas = set(), [], [], [], [], [], []
    rcs_ruins = identicas = 0
    k9 = Counter()
    alertas = set()
    tol_decl = _ler(cand / "tolerancia.json")
    precisao = tol_decl.get("precisao_cientifica") if isinstance(tol_decl.get("precisao_cientifica"), dict) else None
    lim = tol_decl.get("limite_informacao") if isinstance(tol_decl.get("limite_informacao"), dict) else {}
    tem_incerteza = (cand / "incerteza.py").exists()
    ing_nomes = []
    if (cand / "ingenuos.py").exists():
        rc, out, _, _ = _rodar([python, str(cand / "ingenuos.py"), "--listar"], env=_env_minimo(cand))
        ing_nomes = json.loads(out) if rc == 0 else []
    if not ing_nomes:
        defeitos.add("K4_sem_ingenuos")
    if not tem_incerteza or not precisao or not lim.get("derivacao") or not tol_decl.get("grandeza") \
            or not tol_decl.get("justificativa_tolerancia"):
        defeitos.add("K9_sem_justificativa")
    if lim.get("metodo") == "empirico":
        alertas.add("K9_limite_empirico_nao_e_limite_fundamental")
    if (cand / "oracle_a.py").exists() and (cand / "oracle_b.py").exists():
        d10, a10 = _auditar_rotas(cand)
        defeitos |= d10; alertas |= a10
    jobs = [("cand", "oracle_a.py", [], "oracle_a.json"), ("cand", "oracle_b.py", [], "oracle_b.json")]
    jobs += [("cand", "incerteza.py", [], "incerteza.json")] if tem_incerteza else []
    jobs += [("cand", "ingenuos.py", [n], f"ing-{i}.json") for i, n in enumerate(ing_nomes)]
    ing_pass, ora_pass = Counter(), Counter()
    with tempfile.TemporaryDirectory(prefix=f"foundry-{run_id}-") as tmp:
        raiz = Path(tmp)
        codigo = _preparar_codigo(raiz / "codigo", {"cand": cand})
        for s, tarefa, tarefa2, dt, err in _instancias(cand, sementes, raiz, python):
            tempos.append(dt)
            if tarefa is None:
                defeitos.add("K6_geracao_falhou"); por_semente.append({"semente": s, "erro": err[-300:]}); continue
            if _hash_dir(tarefa) != _hash_dir(tarefa2):
                defeitos.add("K5_determinismo")
            if _vazou(tarefa):
                defeitos.add("K7_vazamento")
            gab = json.loads((tarefa / "privado" / "gabarito.json").read_text())
            gabaritos.append(hashlib.sha256(json.dumps(gab, sort_keys=True).encode()).hexdigest())
            pub, saida = _publico(tarefa, raiz)
            executor(jobs, codigo, pub, saida, python, run_id)
            resp = {o: _ler(saida / f"{o}.json") for o in ("oracle_a", "oracle_b")}
            linha = {"semente": s, "gerar_s": round(dt, 2)}
            for o, r in resp.items():
                rc, ok = _verificar(tarefa, r, python, saida)
                rcs_ruins += rc != 0
                ora_pass[o] += ok is True
                linha[o] = ok
            if resp["oracle_a"] and json.dumps(resp["oracle_a"], sort_keys=True) == json.dumps(resp["oracle_b"], sort_keys=True):
                identicas += 1
            if linha["oracle_a"]:
                respostas_a.append(resp["oracle_a"])
            for i, nome in enumerate(ing_nomes):
                rc, ok = _verificar(tarefa, _ler(saida / f"ing-{i}.json"), python, saida)
                rcs_ruins += rc != 0
                ing_pass[nome] += ok is True
            for lixo in ({}, "não é json", {"x": float("nan")}):
                rc, ok = _verificar(tarefa, lixo, python, saida)
                rcs_ruins += rc != 0 or ok is not False
            if tem_incerteza:  # K9: consequências da justificativa de tolerância, instância a instância
                verdade, sig = gab.get("resposta"), _ler(saida / "incerteza.json")
                if not isinstance(verdade, dict) or not sig:
                    defeitos.add("K9_sem_justificativa")
                else:
                    passa = lambda ans: _verificar(tarefa, ans, python, saida)[1] is True
                    if not passa(verdade):
                        defeitos.add("K9_verdade_reprovada")
                    for k, sk in sig.items():
                        if k not in verdade or not isinstance(sk, (int, float)) or not math.isfinite(sk) or sk < 0:
                            defeitos.add("K9_sem_justificativa"); continue
                        desloc = lambda d: [passa({**verdade, k: verdade[k] + sinal * d}) for sinal in (1, -1)]
                        k9["ideal_reprova"] += not all(desloc(Z_IDEAL * sk))
                        pk = (precisao or {}).get(k)
                        if isinstance(pk, (int, float)) and pk > 0:
                            k9["pouco_informativa_aceita"] += any(desloc(FATOR_PRECISAO * pk))
                            k9["informacao_insuficiente"] += Z_IDEAL * sk > pk
                            linha.setdefault("k9_sigma_sobre_precisao", {})[k] = round(sk / pk, 4)
                        a = resp["oracle_a"].get(k)
                        if sk > 0 and isinstance(a, (int, float)) and not isinstance(a, bool):
                            zs.append((a - verdade[k]) / sk)
            tarefas.append(tarefa)
            por_semente.append(linha)
        n = len(tarefas)
        const = _constante(respostas_a) if respostas_a else None
        const_pass = sum(_verificar(t, const, python, raiz)[1] is True for t in tarefas) if const else 0
    taxa = lambda k: (k / n) if n else 0.0
    oraculos = {o: taxa(ora_pass[o]) for o in ("oracle_a", "oracle_b")}
    falha_sup = {o: limite_superior(n - ora_pass[o], n) for o in oraculos}
    controles = {"constante": taxa(const_pass), **{f"ingenuo:{k}": taxa(v) for k, v in ing_pass.items()}}
    if not all(_rota_ok(n - ora_pass[o], n) for o in oraculos):
        defeitos.add("K1_teto_oraculo")
    if rcs_ruins:
        defeitos.add("K3_verificador_rc")
    if any(v > CONTROLE_MAX for v in controles.values()):
        defeitos.add("K4_controles")
    if n and len(set(gabaritos)) / n < DIVERSIDADE_MIN:
        defeitos.add("K6_diversidade")
    if tempos and max(tempos) > GERAR_MAX_S * 0.9:
        defeitos.add("K6_custo_geracao")
    if k9["ideal_reprova"]:
        defeitos.add("K9_estimador_ideal_reprovaria")
    if k9["pouco_informativa_aceita"] > CONTROLE_MAX * max(n, 1):
        defeitos.add("K9_aceita_resposta_pouco_informativa")
    if k9["informacao_insuficiente"]:
        defeitos.add("K9_dados_insuficientes_para_a_precisao")
    z2 = statistics.fmean(z * z for z in zs) if zs else None
    faixa = (0.4, 2.0) if len(zs) >= 30 else (0.1, 6.0)
    if z2 is not None and len(zs) >= 5 and not faixa[0] <= z2 <= faixa[1]:
        alertas.add("K9_sigma_incoerente_com_oraculo")  # σ errado OU oráculo abaixo do limite: inspecionar, não reprovar
    if n >= 3 and identicas / n >= 0.9:
        alertas.add("K10_saidas_identicas")
    isolado = executor is executor_docker
    return {"run_id": run_id, "contrato": "v2", "candidata": str(cand), "isolado": isolado, "sementes": list(sementes),
            "instancias_validas": n, "oraculos": oraculos, "falha_oraculo_sup95": falha_sup, "controles": controles,
            "k9": {**k9, "z2_medio_oracle_a": z2, "n_z": len(zs), "p_ideal_min": P_IDEAL_MIN}, "alertas": sorted(alertas),
            "k10_saidas_identicas": identicas, "diversidade": (len(set(gabaritos)) / n) if n else 0.0,
            "gerar_max_s": round(max(tempos), 2) if tempos else None, "defeitos": sorted(defeitos),
            "amostra_suficiente": n >= N_MIN, "aprovada": not defeitos and isolado and n >= N_MIN, "por_semente": por_semente}


def taxa_scripts(cand, scripts: dict, sementes=SEMENTES_PADRAO, executor=executor_docker, python=sys.executable,
                 run_id=None) -> dict:
    """Taxa de aprovação no verificador real de scripts externos, TODOS pelo mesmo executor (isolado no docker).
    scripts = {nome: (caminho, None)} para a CLI `PUB OUT` (oráculo cego) ou {nome: (caminho, SUB)} para `PUB SUB OUT`."""
    run_id = _iniciar(run_id)
    cand = Path(cand).resolve()
    ok, n = Counter(), 0
    with tempfile.TemporaryDirectory(prefix=f"foundry-{run_id}-") as tmp:
        raiz = Path(tmp)
        dirs, jobs = {}, []
        for i, (nome, (script, sub)) in enumerate(scripts.items()):
            script = Path(script).resolve()
            alias = dirs.setdefault(str(script.parent), f"d{len(dirs)}")
            jobs.append((alias, script.name, [sub] if sub else [], f"x{i}.json"))
        codigo = _preparar_codigo(raiz / "codigo", {a: Path(d) for d, a in dirs.items()})
        for _, tarefa, _, _, _ in _instancias(cand, sementes, raiz, python):
            if tarefa is None:
                continue
            pub, saida = _publico(tarefa, raiz)
            executor(jobs, codigo, pub, saida, python, run_id)
            n += 1
            for i, nome in enumerate(scripts):
                ok[nome] += _verificar(tarefa, _ler(saida / f"x{i}.json"), python, saida)[1] is True
    return {k: (ok[k] / n if n else 0.0) for k in scripts}


def instalar_sinais():
    signal.signal(signal.SIGTERM, _encerrar_tudo)
    signal.signal(signal.SIGINT, _encerrar_tudo)
    signal.signal(signal.SIGHUP, _encerrar_tudo)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("candidata")
    ap.add_argument("--local", action="store_true", help="executor sem isolamento (só desenvolvimento; nunca aprova)")
    ap.add_argument("--sementes", type=int, nargs="*")
    ap.add_argument("--saida", help="arquivo de resultado; uma execução posterior assume a saída e a anterior é rejeitada")
    a = ap.parse_args(argv)
    instalar_sinais()
    run_id = _iniciar(None)
    if a.saida:
        reservar_saida(a.saida, run_id)
    r = validar(a.candidata, sementes=tuple(a.sementes) if a.sementes else SEMENTES_PADRAO,
                executor=executor_local if a.local else executor_docker, run_id=run_id)
    if not a.saida:
        print(json.dumps(r, ensure_ascii=False, indent=1))
    elif not gravar_saida(a.saida, run_id, r):
        print(f"execução {run_id} rejeitada: outra execução assumiu {a.saida}", file=sys.stderr)
        return 3
    return 0 if r["aprovada"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
