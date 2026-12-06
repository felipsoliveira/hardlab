"""M5: pré-registro selado e imutável + executor local com limites (CPU, memória, arquivo, parede) + decisão selada.

Classes de execução: ok | falha (rc != 0) | infra_tempo | infra_cpu | infra_memoria | infra_arquivo | infra_sinal | bloqueado_selo.
Qualquer execução infra_* força o veredito INCONCLUSIVO: pane não é resultado científico.
O executor local NÃO isola rede (o host bloqueia namespaces sem root): `rede_isolada` fica False. Isolamento de rede = comando_docker.
"""
import hashlib
import json
import os
import resource
import signal
import stat
import subprocess
import time
from contextlib import ExitStack
from pathlib import Path

from . import db

VEREDITOS = ("GO", "NO-GO", "INCONCLUSIVO")
PADRAO = {"parede_s": 3600, "cpu_s": None, "memoria_mb": None, "arquivo_mb": 1024}


def _sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def preregistrar(c, exp_id, pasta, arquivos):
    """Sela PREREGISTRO.md + arquivos (sha256) em selo-hardlab.json. Imutável: um id ou selo existente não é refeito."""
    pasta = Path(pasta).resolve()
    selo = pasta / "selo-hardlab.json"
    if c.execute("SELECT 1 FROM experimento WHERE id = ?", (exp_id,)).fetchone() or selo.exists():
        raise ValueError(f"experimento {exp_id} já selado: crie um id/versão nova em vez de refazer o selo")
    nomes = ["PREREGISTRO.md", *[a for a in arquivos if a != "PREREGISTRO.md"]]
    conteudo = {"experimento": exp_id, "selado_em": db.agora(), "arquivos": {a: _sha(pasta / a) for a in nomes}}
    selo.write_text(json.dumps(conteudo, indent=1, ensure_ascii=False))
    c.execute("INSERT INTO experimento (id, pasta, selo_sha, selado_em, status) VALUES (?, ?, ?, ?, 'selado')",
              (exp_id, str(pasta), _sha(selo), conteudo["selado_em"]))
    db.evento(c, "experimento_selado", exp_id, arquivos=nomes)


def _violacoes(exp):
    pasta = Path(exp["pasta"])
    selo = pasta / "selo-hardlab.json"
    if not selo.exists() or _sha(selo) != exp["selo_sha"]:
        return ["selo-hardlab.json ausente ou alterado"]
    return [a for a, h in json.loads(selo.read_text())["arquivos"].items() if not (pasta / a).is_file() or _sha(pasta / a) != h]


def exigir_selo(c, exp_id):
    """Gate obrigatório para qualquer operação prospectiva que dependa do experimento."""
    exp = c.execute("SELECT * FROM experimento WHERE id = ?", (exp_id,)).fetchone()
    if exp is None:
        raise ValueError(f"experimento desconhecido: {exp_id}")
    viol = _violacoes(exp)
    if viol:
        raise ValueError(f"{exp_id}: selo violado: {', '.join(viol)}")
    return []


def _limitar(lim):
    def f():
        os.setsid()
        if lim.get("cpu_s"):
            resource.setrlimit(resource.RLIMIT_CPU, (int(lim["cpu_s"]), int(lim["cpu_s"]) + 1))
        if lim.get("memoria_mb"):
            b = int(lim["memoria_mb"]) * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (b, b))
        if lim.get("arquivo_mb"):
            b = int(lim["arquivo_mb"]) * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_FSIZE, (b, b))
    return f


def _classe(rc, err):
    if rc == 0:
        return "ok"
    if rc < 0:
        return {signal.SIGXCPU: "infra_cpu", signal.SIGXFSZ: "infra_arquivo"}.get(-rc, "infra_sinal")
    return "infra_memoria" if "MemoryError" in err else "falha"


def executar(c, exp_id, cmd, papel="piloto", limites=None, cwd=None):
    exp = c.execute("SELECT * FROM experimento WHERE id = ?", (exp_id,)).fetchone()
    if exp is None:
        raise ValueError(f"experimento desconhecido: {exp_id}")
    lim = {**PADRAO, **(limites or {})}
    reg = {"papel": papel, "cmd": cmd, "limites": lim, "rc": None, "motivo": None, "parede_s": None, "cpu_s": None,
           "maxrss_kb": None, "stdout_fim": "", "stderr_fim": "", "artefatos": {}, "rede_isolada": False}
    viol = _violacoes(exp)
    if viol:
        reg.update(classe="bloqueado_selo", motivo="selo violado: " + ", ".join(viol))
    else:
        n = c.execute("SELECT count(*) FROM execucao WHERE experimento_id = ?", (exp_id,)).fetchone()[0] + 1
        run = Path(cwd) if cwd else Path(exp["pasta"]) / "execucoes" / f"{n:03d}-{papel}"
        run.mkdir(parents=True, exist_ok=True)
        antes, t0 = resource.getrusage(resource.RUSAGE_CHILDREN), time.monotonic()
        env = {"PATH": "/usr/bin:/bin", "HOME": str(run), "HARDLAB_EXP": exp["pasta"], "LANG": "C.UTF-8"}
        try:
            p = subprocess.run(cmd, cwd=run, capture_output=True, text=True, timeout=lim["parede_s"], env=env, preexec_fn=_limitar(lim))
            reg.update(rc=p.returncode, classe=_classe(p.returncode, p.stderr), stdout_fim=p.stdout[-2000:], stderr_fim=p.stderr[-2000:])
        except subprocess.TimeoutExpired as x:
            reg.update(classe="infra_tempo", motivo=f"parede > {lim['parede_s']} s", stdout_fim=str(x.stdout or "")[-2000:])
        depois = resource.getrusage(resource.RUSAGE_CHILDREN)
        reg.update(parede_s=round(time.monotonic() - t0, 3), cpu_s=round((depois.ru_utime + depois.ru_stime) - (antes.ru_utime + antes.ru_stime), 3),
                   maxrss_kb=depois.ru_maxrss)  # ponytail: ru_maxrss é o pico de todos os filhos até aqui
        if not cwd:
            reg["artefatos"] = {str(f.relative_to(run)): _sha(f) for f in sorted(run.rglob("*")) if f.is_file()}
    c.execute("""INSERT INTO execucao (experimento_id, papel, cmd, limites, rc, classe, motivo, parede_s, cpu_s, maxrss_kb, stdout_fim,
                 stderr_fim, artefatos, rede_isolada, quando) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
              (exp_id, papel, json.dumps(cmd), json.dumps(lim), reg["rc"], reg["classe"], reg["motivo"], reg["parede_s"], reg["cpu_s"],
               reg["maxrss_kb"], reg["stdout_fim"], reg["stderr_fim"], json.dumps(reg["artefatos"]), 0, db.agora()))
    db.evento(c, "execucao", exp_id, papel=papel, classe=reg["classe"], parede_s=reg["parede_s"])
    return reg


def ler_artefato(c, exp_id, execucao_id, nome, max_bytes=16 << 20):
    """Lê um artefato de execução bem-sucedida pelos bytes do recibo, sem seguir links."""
    if type(max_bytes) is not int or max_bytes < 0:
        raise ValueError('limite de leitura inválido')
    exigir_selo(c, exp_id)
    partes = nome.split('/')
    if any(p in ('', '.', '..') for p in partes):
        raise ValueError('nome de artefato inválido')
    r = c.execute("""SELECT e.pasta, x.papel, x.artefatos,
                 (SELECT count(*) FROM execucao WHERE experimento_id=x.experimento_id AND n<=x.n) AS ordinal
                 FROM execucao x JOIN experimento e ON e.id=x.experimento_id
                 WHERE x.n=? AND x.experimento_id=? AND x.classe='ok'""", (execucao_id, exp_id)).fetchone()
    esperado = json.loads(r['artefatos']).get(nome) if r else None
    if not r or not esperado or not isinstance(r['papel'], str) or '/' in r['papel']:
        raise ValueError('artefato ausente em recibo bem-sucedido')
    try:
        with ExitStack() as stack:
            def abrir(p, flags, pai=None):
                fd = os.open(p, flags | os.O_NOFOLLOW, dir_fd=pai)
                stack.callback(os.close, fd)
                return fd

            pasta = abrir(r['pasta'], os.O_RDONLY | os.O_DIRECTORY)
            for parte in ('execucoes', f"{r['ordinal']:03d}-{r['papel']}", *partes[:-1]):
                pasta = abrir(parte, os.O_RDONLY | os.O_DIRECTORY, pasta)
            fd = abrir(partes[-1], os.O_RDONLY | os.O_NONBLOCK, pasta)
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError('artefato não é arquivo regular')
            with os.fdopen(fd, 'rb', closefd=False) as f:
                dados = f.read(max_bytes + 1)
    except OSError as e:
        raise ValueError('artefato indisponível ou caminho não regular') from e
    if len(dados) > max_bytes:
        raise ValueError('artefato excede o limite de leitura')
    if hashlib.sha256(dados).hexdigest() != esperado:
        raise ValueError('hash do artefato difere do recibo')
    return dados


def decidir(c, exp_id, cmd):
    """Roda o script de decisão SELADO (na pasta do experimento). Infra em qualquer execução => INCONCLUSIVO."""
    infra = c.execute("SELECT count(*) FROM execucao WHERE experimento_id = ? AND classe LIKE 'infra%'", (exp_id,)).fetchone()[0]
    if infra:
        v, motivo = "INCONCLUSIVO", f"{infra} execução(ões) com pane de infraestrutura"
    else:
        exp = c.execute("SELECT pasta FROM experimento WHERE id = ?", (exp_id,)).fetchone()
        r = executar(c, exp_id, cmd, papel="decisao", limites={"parede_s": 600}, cwd=exp["pasta"])
        ultima = (r["stdout_fim"].strip().splitlines() or [""])[-1].strip()
        v = ultima if r["classe"] == "ok" and ultima in VEREDITOS else "INCONCLUSIVO"
        motivo = None if v == ultima else f"decisão {r['classe']}, saída {ultima!r}"
    c.execute("UPDATE experimento SET veredito = ?, motivo = ?, status = 'decidido' WHERE id = ?", (v, motivo, exp_id))
    db.evento(c, "experimento_decidido", exp_id, veredito=v, motivo=motivo)
    return v


def checar_controles(c, exp_id):
    erros = []
    for r in c.execute("SELECT n, papel, classe FROM execucao WHERE experimento_id = ? AND papel IN ('controle_pos', 'controle_neg')", (exp_id,)):
        if r["papel"] == "controle_pos" and r["classe"] != "ok":
            erros.append(f"execução {r['n']}: controle_pos deveria passar ({r['classe']})")
        if r["papel"] == "controle_neg" and r["classe"] != "falha":
            erros.append(f"execução {r['n']}: controle_neg deveria falhar ({r['classe']})")
    return erros


def comando_docker(imagem, cmd, pasta, limites):
    """Comando com rede desligada e recursos limitados (o isolamento de rede real deste host)."""
    return ["docker", "run", "--rm", "--network", "none", "--cpus", str(limites.get("cpus", 2)),
            "--memory", f"{int(limites.get('memoria_mb', 4096))}m", "-v", f"{pasta}:/work", "-w", "/work", imagem, *cmd]
