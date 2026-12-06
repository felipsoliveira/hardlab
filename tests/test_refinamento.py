import json
from pathlib import Path
import subprocess
import sys

import pytest

from hardlab import db, experimentos


def setup(tmp_path, tentativas=2):
    base = tmp_path / 'm5.sqlite'
    pasta = tmp_path / 'exp'
    pasta.mkdir()
    (pasta / 'PREREGISTRO.md').write_text('Ensaio interno da ferramenta.\n')
    manifesto = pasta / 'refinamento-publico.json'
    manifesto.write_text(json.dumps(dict(problema='Proponha o fator de escala.',
                                         max_tentativas=tentativas,
                                         codigos=['ESCALA_INCORRETA'])))
    c = db.conectar(base)
    experimentos.preregistrar(c, 'toy', pasta, [manifesto.name])
    return c, base, manifesto


def test_refina_somente_depois_de_veredito_e_critica(tmp_path):
    from hardlab import refinamento as r

    c, _, _ = setup(tmp_path)
    fases = []
    for _ in range(5):
        req = r.pedir(c, 'toy')
        fases.append(req['papel'])
        d = req['entrada']
        if req['papel'] == 'propor':
            resposta = {'proposta': '2' if d.get('critica') == 'Confira a normalização.' else '3'}
        elif req['papel'] == 'julgar':
            ok = all(int(d['proposta'])*v == v+v for v in (2, 5, 11))
            resposta = {'veredito': 'passou' if ok else 'reprovou', 'codigos': [] if ok else ['ESCALA_INCORRETA']}
        else:
            assert d['codigos'] == ['ESCALA_INCORRETA']
            resposta = {'critica': 'Confira a normalização.'}
        r.receber(c, 'toy', req['id'], resposta)
    assert fases == ['propor', 'julgar', 'criticar', 'propor', 'julgar']
    assert r.pedir(c, 'toy') == {'status': 'aprovado', 'tentativas': 2}
    assert c.execute('SELECT veredito FROM experimento WHERE id=?', ('toy',)).fetchone()[0] is None


def test_cli_reabre_o_mesmo_pedido_e_nao_reexecuta_a_etapa_com_recibo(tmp_path):
    c, base, _ = setup(tmp_path)
    c.close()
    args = [sys.executable, '-B', '-m', 'hardlab.refinamento', '--db', str(base), 'toy']

    def cli(*params, entrada=None, check=True):
        return subprocess.run([*args, *params], input=entrada, text=True, capture_output=True, check=check,
                              cwd=Path(__file__).resolve().parents[1], timeout=8)

    inicial = json.loads(cli('pedir').stdout)
    assert json.loads(cli('pedir').stdout) == inicial  # processo novo, sem resposta
    rid = inicial['id']
    assert cli('receber', rid, entrada='{"proposta":"2","proposta":"9"}', check=False).returncode != 0
    assert json.loads(cli('pedir').stdout) == inicial
    assert json.loads(cli('receber', rid, entrada='{"proposta":"2"}').stdout) == {'recibo': rid}
    julgar = json.loads(cli('pedir').stdout)
    assert julgar['papel'] == 'julgar' and julgar['entrada'] == {'proposta': '2'}
    assert json.loads(cli('receber', rid, entrada='{"proposta":"2"}').stdout) == {'recibo': rid}
    assert cli('receber', rid, entrada='{"proposta":"9"}', check=False).returncode != 0
    assert json.loads(cli('pedir').stdout) == julgar
    assert cli('receber', julgar['id'], entrada='{"veredito":"passou","codigos":[]}').returncode == 0
    assert json.loads(cli('pedir').stdout) == {'status': 'aprovado', 'tentativas': 1}


def test_critico_nao_recebe_payload_privado_do_juiz(tmp_path):
    from hardlab import refinamento as r

    c, _, _ = setup(tmp_path)
    q = r.pedir(c, 'toy')
    r.receber(c, 'toy', q['id'], {'proposta': '3'})
    j = r.pedir(c, 'toy')
    with pytest.raises(ValueError):
        r.receber(c, 'toy', j['id'], {'veredito':'reprovou', 'codigos':['ESCALA_INCORRETA'], 'gabarito':'CANARIO_UNICO'})
    with pytest.raises(ValueError):
        r.receber(c, 'toy', j['id'], {'veredito':'reprovou', 'codigos':['CANARIO_UNICO']})
    assert r.pedir(c, 'toy') == j
    r.receber(c, 'toy', j['id'], {'veredito':'reprovou', 'codigos':['ESCALA_INCORRETA']})
    feedback = r.pedir(c, 'toy')['entrada']
    assert set(feedback) == {'problema', 'proposta', 'codigos'}
    assert 'CANARIO_UNICO' not in ''.join(x[0] for x in c.execute('SELECT conteudo FROM refinamento_etapa'))


@pytest.mark.parametrize(('limite','veredito','status'), [(1,'reprovou','esgotado'), (2,'infra','infra')])
def test_interrompe_sem_critica_em_ultimo_erro_ou_infra(tmp_path, limite, veredito, status):
    from hardlab import refinamento as r

    c, _, _ = setup(tmp_path, limite)
    q = r.pedir(c, 'toy')
    r.receber(c, 'toy', q['id'], {'proposta': '3'})
    j = r.pedir(c, 'toy')
    r.receber(c, 'toy', j['id'], {'veredito':veredito, 'codigos':[]})
    assert r.pedir(c, 'toy') == {'status': status, 'tentativas': 1}
    assert c.execute('SELECT count(*) FROM refinamento_etapa').fetchone()[0] == 4


def test_recusa_receber_e_pedir_apos_mudanca_no_selo(tmp_path):
    from hardlab import refinamento as r

    c, _, manifesto = setup(tmp_path)
    q = r.pedir(c, 'toy')
    manifesto.write_text('{}')
    with pytest.raises(ValueError, match='selo violado'):
        r.receber(c, 'toy', q['id'], {'proposta':'2'})
    with pytest.raises(ValueError, match='selo violado'):
        r.pedir(c, 'toy')


def test_dois_operadores_recebem_o_mesmo_pedido_sem_reserva_duplicada(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import closing
    from hardlab import refinamento as r

    c, base, _ = setup(tmp_path)

    def pedido(_):
        with closing(db.conectar(base)) as outro:
            return r.pedir(outro, 'toy')

    with ThreadPoolExecutor(max_workers=4) as pool:
        pedidos = list(pool.map(pedido, range(8)))
    assert len({p['id'] for p in pedidos}) == 1
    assert c.execute('SELECT count(*) FROM refinamento_etapa').fetchone()[0] == 1


def test_diario_append_only(tmp_path):
    import sqlite3
    from hardlab import refinamento as r

    c, _, _ = setup(tmp_path)
    r.pedir(c, 'toy')
    for sql in ('DELETE FROM refinamento_etapa', "UPDATE refinamento_etapa SET conteudo='{}'",
                "INSERT OR REPLACE INTO refinamento_etapa VALUES ('toy',1,'pedido','{}','agora')"):
        with pytest.raises(sqlite3.IntegrityError, match='append-only'):
            c.execute(sql)


def test_so_um_processo_pode_despachar_e_o_pendente_nao_redispara(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from hardlab import refinamento as r

    c, base, _ = setup(tmp_path)
    q = r.pedir(c, 'toy')
    c.close()
    args = [sys.executable, '-B', '-m', 'hardlab.refinamento', '--db', str(base), 'toy']

    def reservar(_):
        p = subprocess.run([*args, 'reservar', q['id'], 'codex'], text=True, capture_output=True, timeout=8)
        assert p.returncode == 0, p.stderr
        return json.loads(p.stdout)

    with ThreadPoolExecutor(max_workers=4) as pool:
        lotes = list(pool.map(reservar, range(8)))
    assert [x['status'] for x in lotes].count('reservado') == 1
    assert [x['status'] for x in lotes].count('pendente') == 7
    assert all(x['id'] == q['id'] for x in lotes)
    assert all('entrada' not in x for x in lotes if x['status'] == 'pendente')
    assert reservar(None)['status'] == 'pendente'


def test_conciliacao_atomica_vincula_comprovante_e_nao_o_envia_ao_critico(tmp_path):
    import sqlite3
    from hardlab import refinamento as r

    c, base, _ = setup(tmp_path)
    q = r.pedir(c, 'toy')
    r.receber(c, 'toy', q['id'], {'proposta': '3'})
    j = r.pedir(c, 'toy')
    with db.tx(c), pytest.raises(ValueError, match='transação própria'):
        r.reservar(c, 'toy', j['id'], 'harbor')
    r.reservar(c, 'toy', j['id'], 'harbor')
    c.close()
    c = db.conectar(base)
    assert r.reservar(c, 'toy', j['id'], 'outro') == {'status':'pendente', 'id':j['id'], 'rota':'harbor'}
    d = {'veredito':'reprovou', 'codigos':['ESCALA_INCORRETA']}
    ev = {'referencia':'trial:CANARIO_PRIVADO', 'sha256':'a'*64}
    with pytest.raises(ValueError, match='comprovante'):
        r.receber(c, 'toy', j['id'], d)
    with pytest.raises(ValueError, match='comprovante'):
        r.conciliar(c, 'toy', j['id'], d, {**ev, 'sha256':'inválido'})
    c.execute("CREATE TEMP TRIGGER interromper BEFORE INSERT ON refinamento_despacho WHEN NEW.tipo='comprovante' BEGIN SELECT RAISE(ABORT,'interrompido'); END")
    with pytest.raises(sqlite3.IntegrityError, match='interrompido'):
        r.conciliar(c, 'toy', j['id'], d, ev)
    assert r.pedir(c, 'toy') == j
    c.execute('DROP TRIGGER interromper')
    assert r.conciliar(c, 'toy', j['id'], d, ev) == {'recibo':j['id']}
    assert r.conciliar(c, 'toy', j['id'], d, ev) == {'recibo':j['id']}
    with pytest.raises(ValueError, match='conflito'):
        r.conciliar(c, 'toy', j['id'], d, {**ev, 'sha256':'b'*64})
    with pytest.raises(ValueError, match='etapa atual'):
        r.reservar(c, 'toy', j['id'], 'harbor')
    assert set(r.pedir(c, 'toy')['entrada']) == {'problema','proposta','codigos'}
    assert c.execute('SELECT count(*) FROM refinamento_despacho').fetchone()[0] == 2
    assert 'CANARIO_PRIVADO' not in ''.join(row[0] for row in c.execute('SELECT conteudo FROM refinamento_etapa'))
    for sql in ('DELETE FROM refinamento_despacho', "UPDATE refinamento_despacho SET conteudo='{}'",
                "INSERT OR REPLACE INTO refinamento_despacho VALUES ('toy',2,'reserva','{}','agora')"):
        with pytest.raises(sqlite3.IntegrityError, match='append-only'):
            c.execute(sql)
