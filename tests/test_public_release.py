import json
import os
from pathlib import Path
import subprocess
import sys

from hardlab import db, web
from hardlab.ponte import _Avaliador


ROOT = Path(__file__).resolve().parents[1]


def test_public_cli_without_private_evaluator(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != 'HARDLAB_AVALIADOR'}
    path = tmp_path / 'hardlab.db'
    def cli(action):
        return subprocess.check_output(
            [sys.executable, '-B', '-m', 'hardlab', '--db', str(path), action],
            cwd=ROOT, env=env, text=True, timeout=10,
        )
    assert 'schema v' in cli('init')
    assert isinstance(json.loads(cli('status')), dict)
    assert '0 problema(s)' in cli('integridade')
    conn = db.conectar(path)
    try:
        status, page = web.pagina(conn, '/')
        assert status == 200 and 'HardLab' in page
    finally:
        conn.close()


def test_explicit_evaluator_path_accepts_synthetic_module(monkeypatch, tmp_path):
    (tmp_path / 'avaliador.py').write_text('MARKER = 17\n')
    monkeypatch.setenv('HARDLAB_AVALIADOR', str(tmp_path))
    assert _Avaliador().MARKER == 17
