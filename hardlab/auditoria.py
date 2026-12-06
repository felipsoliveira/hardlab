"""M6: auditor de benchmark (task no formato Harbor: instruction.md, environment/, solution/, tests/).

Estático: critério oculto (saída verificada e não pedida), saída pedida e não verificada, vazamento do reservado
(arquivo de tests/ idêntico a um de environment/), comparação exata em assert, dependência do verificador não declarada.
Dinâmico (executor injetável): Oracle tem de passar, nop tem de falhar, cada `alt-*` (alternativa válida) tem de passar,
cada `adv-*` (resposta plausível errada) tem de falhar. Pane de execução = "inconclusivo_infra" (aviso), nunca defeito.
Categorias seguem a taxonomia do BenchGuard (enunciado×verificador, dados, verificador, ambiente, verdade).
O executor local roda fixtures com WORKDIR/TESTS/SOL relativos; task real com caminhos absolutos (/workdir, /tests)
precisa do executor Harbor/Docker (avaliador-local/controles.sh).
Metamórfico: variantes semanticamente equivalentes têm de receber o mesmo veredito (bugs de parser/formato).
auditar_experimento: selo, controles, infra e cronologia da previsão de um experimento X-*.
Nenhum relatório certifica validade: ele só cobre as verificações executadas.
"""
import ast
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import db

SAIDA = re.compile(r"output/[\w.\-]+")
GABARITO = re.compile(r"expected|answer|gabarito|reserv|truth|ref_|_ref|resposta|solution|esperad", re.I)
ALIAS = {"yaml": "pyyaml", "sklearn": "scikit-learn", "cv2": "opencv-python", "PIL": "pillow", "Bio": "biopython",
         "skimage": "scikit-image", "dateutil": "python-dateutil"}
NUM = r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?"
TOL = re.compile(rf"(?:<=?|\b(?:atol|rtol|abs_tol|rel_tol|rel|abs|tol)\s*=)\s*({NUM})")
PREFLIGHT_DESDE = "2026-11-23T18:15:00-0300"  # selos a partir daqui devem passar por preflight.selar
VERIFICACOES = ("estatico", "dinamico", "metamorfico", "ambiguidade_semantica")
RECOMENDA = {
    "saida_nao_mencionada": "declarar a saída no enunciado ou parar de verificá-la",
    "saida_mencionada_nao_verificada": "verificar a saída pedida ou retirá-la do enunciado",
    "entrada_publica_duplicada": "confirmar que o arquivo é entrada pública, não gabarito",
    "vazamento_reservado": "tirar o arquivo reservado do alcance do agente",
    "verificador_invalido": "corrigir a sintaxe do verificador",
    "comparacao_exata": "usar tolerância declarada no enunciado",
    "dependencia_nao_declarada": "declarar a dependência no Dockerfile/requirements do verificador",
    "tolerancia_nao_declarada": "declarar a tolerância/limiar no enunciado com o mesmo valor do verificador",
    "inconclusivo_infra": "repetir a execução; pane não é evidência sobre a tarefa",
    "oracle_falha": "corrigir gabarito, solução de referência ou verificador antes de qualquer avaliação",
    "nop_passa": "o verificador aceita saída vazia: endurecer a verificação do resultado",
    "rejeita_solucao_valida": "aceitar a alternativa válida (critério oculto ou rígido demais)",
    "controle_negativo_passa": "rejeitar a resposta plausível errada",
    "rejeita_equivalente": "o veredito depende da representação, não do conteúdo: corrigir por emenda e reanalisar o artefato preservado",
    "aceita_invalido": "o verificador aceita entrada inválida: endurecer a regra por emenda",
    "selo_violado": "não usar o experimento; criar id/versão nova",
    "controle_invertido": "investigar o pipeline antes de interpretar o veredito",
    "execucao_infra": "veredito INCONCLUSIVO; repetir com recursos adequados",
    "previsao_retrospectiva": "tratar como replay/validação de pipeline, nunca como previsão prospectiva",
    "sem_previsao": "sem previsão selada: não serve para medir aprendizado",
    "sem_preflight": "selar por preflight.selar; selo sem preflight READY não conta como prospectivo limpo",
}


def _a(codigo, severidade, categoria, detalhe, evidencias=None):
    return {"codigo": codigo, "severidade": severidade, "categoria": categoria, "detalhe": detalhe,
            "recomendacao": RECOMENDA.get(codigo, "revisar o achado"), "evidencias": evidencias or [detalhe]}


def _sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _arquivos(d):
    return sorted(f for f in Path(d).rglob("*") if f.is_file() and ".git" not in f.parts) if Path(d).exists() else []


def _textos_testes(task):
    return [(f, f.read_text(errors="replace")) for f in _arquivos(task / "tests") if f.suffix in (".py", ".sh")]


def estatico(task):
    task = Path(task)
    out = []
    instr = (task / "instruction.md").read_text(errors="replace") if (task / "instruction.md").exists() else ""
    pedidas = set(SAIDA.findall(instr))
    nomes_instr = set(re.findall(r"[\w.\-]+\.\w+", instr))  # "deliver to output/: a.xml, b.pdb" pede pelo nome solto
    verificadas = {}
    for f, txt in _textos_testes(task):
        for s in SAIDA.findall(txt):
            verificadas.setdefault(s, f.relative_to(task).as_posix())
    declarados = [float(x) for x in re.findall(NUM, instr)]
    for f, txt in _textos_testes(task):
        for x in sorted({x for x in TOL.findall(txt) if "." in x or "e" in x.lower()}):
            if not any(math.isclose(float(x), d, rel_tol=1e-9) for d in declarados):
                out.append(_a("tolerancia_nao_declarada", "aviso", "enunciado_x_verificador",
                              f"{f.relative_to(task).as_posix()} usa o limiar {x}, que o instruction.md não declara"))
    for s, f in sorted(verificadas.items()):
        if s not in pedidas and s.split("/")[-1] not in nomes_instr:
            out.append(_a("saida_nao_mencionada", "bloqueio", "enunciado_x_verificador",
                          f"{f} verifica {s}, que o instruction.md não pede (critério oculto)"))
    verif_nomes = {v.split("/")[-1] for v in verificadas}
    for s in sorted(p for p in pedidas if p not in verificadas and p.split("/")[-1] not in verif_nomes):
        out.append(_a("saida_mencionada_nao_verificada", "aviso", "enunciado_x_verificador", f"instruction.md pede {s}; nenhum teste a lê"))
    env = {}
    for f in _arquivos(task / "environment"):
        env.setdefault(_sha(f), f.relative_to(task).as_posix())
    for f in _arquivos(task / "tests"):
        if f.stat().st_size >= 16 and _sha(f) in env:
            e = env[_sha(f)]
            rel = f.relative_to(task).as_posix()
            # ponytail: heurística de nome. Mesmo nome e sem cara de gabarito = entrada pública espelhada para o verificador.
            if Path(e).name == f.name and not GABARITO.search(f.name):
                out.append(_a("entrada_publica_duplicada", "aviso", "dados", f"{rel} é idêntico a {e}: confirme que é entrada pública, não reservado"))
            else:
                out.append(_a("vazamento_reservado", "bloqueio", "dados", f"{rel} é idêntico a {e} (visível ao agente)"))
    locais = {f.stem for f in _arquivos(task / "tests") if f.suffix == ".py"} | {p.name for p in (task / "tests").rglob("*") if p.is_dir()}
    declarado = " ".join(f.read_text(errors="replace").lower() for d in ("tests", "environment") for f in _arquivos(task / d)
                         if f.name == "Dockerfile" or f.name.startswith("requirements"))
    tem_decl = any((task / d / "Dockerfile").exists() for d in ("tests", "environment"))
    for f, txt in _textos_testes(task):
        if f.suffix != ".py":
            continue
        try:
            arv = ast.parse(txt)
        except SyntaxError as e:
            out.append(_a("verificador_invalido", "bloqueio", "verificador", f"{f.relative_to(task).as_posix()}: {e}"))
            continue
        mods = set()
        for n in ast.walk(arv):
            if isinstance(n, ast.Import):
                mods |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
                mods.add(n.module.split(".")[0])
            elif isinstance(n, ast.Assert) and isinstance(n.test, ast.Compare):
                lados = [n.test.left, *n.test.comparators]
                if any(isinstance(op, (ast.Eq, ast.NotEq)) for op in n.test.ops) and (
                        any(isinstance(x, ast.Constant) and isinstance(x.value, float) for x in lados)
                        or all(isinstance(x, (ast.Name, ast.Subscript, ast.Attribute)) for x in lados)):
                    out.append(_a("comparacao_exata", "aviso", "verificador",
                                  f"{f.relative_to(task).as_posix()}:{n.lineno} usa ==/!= entre valores (tolerância numérica?)"))
        for m in sorted(mods - set(sys.stdlib_module_names) - locais):
            nomes = {m.lower(), ALIAS.get(m, m).lower(), m.lower().replace("_", "-")}
            if tem_decl and not any(re.search(rf"(?<![\w-]){re.escape(x)}(?![\w-])", declarado) for x in nomes):
                out.append(_a("dependencia_nao_declarada", "aviso", "ambiente",
                              f"{f.relative_to(task).as_posix()} importa {m}, ausente dos Dockerfiles/requirements (pode vir da imagem base)"))
    return out


def executor_local(task, sol, timeout=120):
    """'passou' | 'falhou' | 'infra'. Copia environment/workdir, roda sol/solve.sh (se houver) e tests/test.sh."""
    task = Path(task)
    tmp = Path(tempfile.mkdtemp(prefix="audit-"))
    w = tmp / "workdir"
    if (task / "environment/workdir").exists():
        shutil.copytree(task / "environment/workdir", w)
    else:
        w.mkdir()
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp), "WORKDIR": str(w), "TESTS": str(task / "tests"), "LANG": "C.UTF-8"}
    try:
        if sol is not None:
            subprocess.run(["bash", str(Path(sol) / "solve.sh")], cwd=w, env={**env, "SOL": str(sol)}, capture_output=True, timeout=timeout)
        r = subprocess.run(["bash", str(task / "tests/test.sh")], cwd=w, env=env, capture_output=True, timeout=timeout)
        return "passou" if r.returncode == 0 else "falhou"
    except (subprocess.TimeoutExpired, OSError):
        return "infra"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def dinamico(task, controles=None, executor=executor_local):
    task = Path(task)
    out = []
    casos = [("oracle", task / "solution", "passou"), ("nop", None, "falhou")]
    if controles and Path(controles).exists():
        casos += [(p.name, p, "passou" if p.name.startswith("alt-") else "falhou")
                  for p in sorted(Path(controles).iterdir()) if p.is_dir() and p.name.startswith(("alt-", "adv-"))]
    for nome, sol, esperado in casos:
        r = executor(task, sol)
        if r == "infra":
            out.append(_a("inconclusivo_infra", "aviso", "infraestrutura", f"{nome}: execução não concluiu (timeout/erro do executor)"))
        elif r != esperado:
            cod = {"oracle": "oracle_falha", "nop": "nop_passa"}.get(nome) or ("rejeita_solucao_valida" if nome.startswith("alt-")
                                                                                 else "controle_negativo_passa")
            cat = "verdade" if nome == "oracle" else "verificador"
            out.append(_a(cod, "bloqueio", cat, f"{nome}: esperado {esperado}, obtido {r}"))
    return out


def auditar(task, controles=None, dinamico=False, executor=executor_local):
    return estatico(task) + (globals()["dinamico"](task, controles, executor) if dinamico else [])


def metamorfico(decidir, grupos):
    """grupos: [{nome, esperado, variantes: {nome: entrada}}]. Toda variante de um grupo tem de receber `esperado`.
    Esperado positivo divergente = rejeita_equivalente; negativo aceito = aceita_invalido; exceção = pane (aviso)."""
    out = []
    for g in grupos:
        for nome, x in g["variantes"].items():
            try:
                v = decidir(x)
            except Exception as e:  # noqa: BLE001 — pane do pipeline não é evidência sobre a regra
                out.append(_a("inconclusivo_infra", "aviso", "infraestrutura", f"{g['nome']}/{nome}: {type(e).__name__}: {e}"))
                continue
            if v != g["esperado"]:
                cod = "rejeita_equivalente" if g["esperado"] in ("GO", "passou") else "aceita_invalido"
                out.append(_a(cod, "bloqueio", "verificador", f"{g['nome']}/{nome}: esperado {g['esperado']}, obtido {v}",
                              [f"grupo {g['nome']}", f"variante {nome}", f"veredito {v}"]))
    return out


def auditar_experimento(c, exp_id):
    from . import evidencia, experimentos
    exp = c.execute("SELECT * FROM experimento WHERE id = ?", (exp_id,)).fetchone()
    if exp is None:
        raise ValueError(f"experimento desconhecido: {exp_id}")
    out = []
    viol = experimentos._violacoes(exp)
    if viol:
        out.append(_a("selo_violado", "bloqueio", "protocolo", f"{exp_id}: {', '.join(viol)}"))
    out += [_a("controle_invertido", "bloqueio", "verificador", e) for e in experimentos.checar_controles(c, exp_id)]
    out += [_a("execucao_infra", "aviso", "infraestrutura", f"execução {r['n']} ({r['papel']}): {r['classe']}")
            for r in c.execute("SELECT n, papel, classe FROM execucao WHERE experimento_id = ? AND classe LIKE 'infra%'", (exp_id,))]
    cr = evidencia.cronologia(c, exp_id)
    if exp["selado_em"] >= PREFLIGHT_DESDE and not any(
            json.loads(r[0]).get("status") == "READY" for r in c.execute("SELECT detalhe FROM evento WHERE tipo = 'preflight' AND sujeito = ?", (exp_id,))):
        out.append(_a("sem_preflight", "aviso", "protocolo", f"{exp_id}: selado sem preflight READY (use preflight.selar)"))
    if cr == "retrospectivo":
        out.append(_a("previsao_retrospectiva", "aviso", "protocolo", f"{exp_id}: primeira previsão depois da primeira execução"))
    elif cr == "sem_previsao":
        out.append(_a("sem_previsao", "aviso", "protocolo", f"{exp_id}: nenhuma previsão selada"))
    return out


def relatorio(achados, executadas):
    sev = {s: sum(a["severidade"] == s for a in achados) for s in ("bloqueio", "aviso")}
    return {"status": "bloqueado" if sev["bloqueio"] else "com_avisos" if achados else "sem_defeitos_detectados",
            "certifica_validade": False, "por_severidade": sev, "verificacoes_executadas": sorted(executadas),
            "verificacoes_nao_executadas": [v for v in VERIFICACOES if v not in executadas],
            "nota": "ausência de achados cobre só as verificações executadas; ambiguidade semântica exige revisor independente",
            "achados": achados}


def arvore_sha(task):
    h = hashlib.sha256()
    for f in _arquivos(task):
        h.update(f"{f.relative_to(task).as_posix()}\0{_sha(f)}\n".encode())
    return h.hexdigest()


def registrar(c, task, achados):
    cur = c.execute("INSERT INTO auditoria (alvo, arvore_sha, quando, achados, bloqueios) VALUES (?, ?, ?, ?, ?)",
                    (str(Path(task).resolve()), arvore_sha(Path(task)), db.agora(), json.dumps(achados, ensure_ascii=False),
                     sum(a["severidade"] == "bloqueio" for a in achados)))
    db.evento(c, "auditoria", str(task), bloqueios=sum(a["severidade"] == "bloqueio" for a in achados), achados=len(achados))
    return cur.lastrowid
