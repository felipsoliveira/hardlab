"""Execução isolada de pacotes de candidatas e de soluções de solvers (entradas e saídas em JSON).

Cada chamada roda em processo próprio, diretório temporário, ambiente mínimo e limites de CPU e memória.
Não bloqueia rede nem escrita no disco do usuário: use apenas com código revisado ou em contêiner sem rede.
"""
import json
import resource
import subprocess
import sys
import tempfile
from pathlib import Path

AQUI = Path(__file__).resolve().parent
RAIZ = str(AQUI.parent)
INFRA = {'veredito': 'infra', 'codigos': []}
_rodar_motivo = ''


def _rodar(script, payload, timeout, memoria=3 * 2**30):
    def limites():
        resource.setrlimit(resource.RLIMIT_AS, (memoria, memoria))
        resource.setrlimit(resource.RLIMIT_CPU, (timeout + 1, timeout + 1))

    with tempfile.TemporaryDirectory() as pasta:
        try:
            p = subprocess.run([sys.executable, '-I', str(AQUI / script)], input=json.dumps(payload), text=True,
                               capture_output=True, timeout=timeout, cwd=pasta, preexec_fn=limites,
                               env={'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1'})
            if p.returncode != 0 or len(p.stdout) > 2_000_000:
                _rodar.motivo = f'rc={p.returncode}: ' + (p.stderr.strip().splitlines() or [''])[-1][:160]
                return None
            return json.loads(p.stdout)
        except subprocess.TimeoutExpired:
            _rodar.motivo = f'timeout after {timeout}s'
            return None
        except (subprocess.SubprocessError, OSError, ValueError) as e:
            _rodar.motivo = type(e).__name__
            return None


def qualificar_fonte(fonte, timeout=120):
    """Veredito público da qualificação; qualquer falha do pacote é `infra`."""
    r = _rodar('_pacote_exec.py', {'modo': 'qualificar', 'fonte': fonte, 'raiz': RAIZ}, timeout)
    if (isinstance(r, dict) and set(r) in ({'veredito', 'codigos'}, {'veredito', 'codigos', 'dica'})
            and r['veredito'] in ('passou', 'reprovou', 'infra') and isinstance(r['codigos'], list)):
        return r
    return {**INFRA, 'dica': getattr(_rodar, 'motivo', '')}


def avaliar_solucao(fonte, codigo_solver, timeout=60):
    """Roda `solve` do solver nas entradas ocultas e verifica em outro processo. Devolve aprovadas/total."""
    xs = _rodar('_pacote_exec.py', {'modo': 'ocultas', 'fonte': fonte}, timeout)
    if not isinstance(xs, list) or not xs:
        raise ValueError('pacote sem entradas ocultas')
    ys = _rodar('_solver_exec.py', {'codigo': codigo_solver, 'entradas': xs}, timeout)
    if not isinstance(ys, list) or len(ys) != len(xs):
        return {'aprovadas': 0, 'total': len(xs)}
    ok = _rodar('_pacote_exec.py', {'modo': 'verificar', 'fonte': fonte, 'saidas': ys}, timeout)
    return {'aprovadas': sum(ok) if isinstance(ok, list) else 0, 'total': len(xs)}


def confirmar_contraexemplo(fonte, entrada_json, timeout=30):
    """True só se a entrada faz o verificador rejeitar a referência ou a segunda rota (ou elas falharem)."""
    try:
        x = json.loads(entrada_json)
    except (TypeError, ValueError):
        return False
    return _rodar('_pacote_exec.py', {'modo': 'contra', 'fonte': fonte, 'entrada': x}, timeout) is True
