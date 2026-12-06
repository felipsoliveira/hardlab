import hashlib
import json
import sys

import pytest

from hardlab import db, experimentos


def setup(tmp_path, tentativas=3):
    pasta = tmp_path / 'exp'
    pasta.mkdir()
    (pasta / 'PREREGISTRO.md').write_text('Ensaio interno do laço automático.\n')
    m = pasta / 'refinamento-publico.json'
    m.write_text(json.dumps(dict(problema='Proponha o fator de escala.', max_tentativas=tentativas,
                                 codigos=['ESCALA_INCORRETA'])))
    c = db.conectar(tmp_path / 'm5.sqlite')
    experimentos.preregistrar(c, 'toy', pasta, [m.name])
    return c


class Fixture:
    """Gerador, juiz e crítico determinísticos; contam chamadas."""

    def __init__(self, propostas, critico=None):
        self.propostas, self.n = list(propostas), {'propor': 0, 'julgar': 0, 'criticar': 0}
        self.entradas = {'propor': [], 'criticar': []}
        self.critico = critico or (lambda e, k: {'critica': 'Confira a normalização.', 'contraexemplo': '5'})

    def propor(self, e):
        self.entradas['propor'].append(e)
        self.n['propor'] += 1
        return {'proposta': self.propostas.pop(0)}

    def julgar(self, e):
        self.n['julgar'] += 1
        ok = e['proposta'] == '2'
        return {'veredito': 'passou' if ok else 'reprovou', 'codigos': [] if ok else ['ESCALA_INCORRETA']}

    def criticar(self, e):
        self.entradas['criticar'].append(e)
        self.n['criticar'] += 1
        return self.critico(e, self.n['criticar'])

    @property
    def papeis(self):
        return {'propor': self.propor, 'julgar': self.julgar, 'criticar': self.criticar}


def confirma(proposta, contraexemplo):
    return proposta != '2' and contraexemplo == '5'


def test_laco_completo_sem_operador_e_registra_no_diario(tmp_path):
    from hardlab import laco

    c, f = setup(tmp_path), Fixture(['3', '2'])
    final, log = laco.executar(c, 'toy', f.papeis, confirmar=confirma)
    assert final == {'status': 'aprovado', 'tentativas': 2}
    assert f.n == {'propor': 2, 'julgar': 2, 'criticar': 1}
    assert c.execute('SELECT COUNT(*) FROM refinamento_etapa').fetchone()[0] == 10


def test_critica_sem_contraexemplo_confirmado_e_rejeitada_e_refeita(tmp_path):
    from hardlab import laco

    def critico(e, k):  # 1ª e 2ª chamadas alucinam; a 3ª traz contraexemplo real
        return {'critica': 'O erro é de unidade.', 'contraexemplo': '99'} if k < 3 else \
               {'critica': 'Falha em 5.', 'contraexemplo': '5'}

    c, f = setup(tmp_path), Fixture(['3', '2'], critico)
    final, log = laco.executar(c, 'toy', f.papeis, confirmar=confirma, tentativas_critica=3)
    assert final['status'] == 'aprovado' and f.n['criticar'] == 3 and log['criticas_rejeitadas'] == 2
    revisao = f.entradas['propor'][1]
    assert revisao['critica'] == 'Falha em 5.'


def test_critica_nunca_confirmada_vira_aviso_fixo_sem_texto_do_critico(tmp_path):
    from hardlab import laco

    c = setup(tmp_path)
    f = Fixture(['3', '2'], lambda e, k: {'critica': 'Invenção convincente.', 'contraexemplo': '99'})
    final, log = laco.executar(c, 'toy', f.papeis, confirmar=confirma, tentativas_critica=2)
    texto = f.entradas['propor'][1]['critica']
    assert 'Invenção' not in texto and 'não confirmada' in texto and log['criticas_descartadas'] == 1


def test_proposta_repetida_reaproveita_veredito_sem_chamar_o_juiz(tmp_path):
    from hardlab import laco

    c, f = setup(tmp_path, tentativas=4), Fixture(['3', '3', '2'])
    final, log = laco.executar(c, 'toy', f.papeis, confirmar=confirma)
    assert final == {'status': 'aprovado', 'tentativas': 3}
    assert f.n['julgar'] == 2 and log['vereditos_reaproveitados'] == 1


def test_historico_vai_ao_critico_e_ao_gerador_so_quando_ligado(tmp_path):
    from hardlab import laco

    for ligado in (True, False):
        (tmp_path / str(ligado)).mkdir()
        c = setup(tmp_path / str(ligado))
        f = Fixture(['3', '4', '2'])
        laco.executar(c, 'toy', f.papeis, confirmar=confirma, historico=ligado)
        ultimo = f.entradas['propor'][-1]
        assert ('historico' in ultimo) is ligado
        if ligado:
            assert [h['proposta'] for h in ultimo['historico']] == ['3', '4']
            assert all(set(h) <= {'tentativa', 'proposta', 'codigos', 'critica'} for h in ultimo['historico'])


def test_queda_depois_da_reserva_nao_reenvia_a_etapa(tmp_path):
    from hardlab import laco

    c, f = setup(tmp_path), Fixture(['2'])

    def cai(e):
        raise RuntimeError('rede caiu')

    with pytest.raises(RuntimeError):
        laco.executar(c, 'toy', {**f.papeis, 'propor': cai}, confirmar=confirma, rota='modelo-a')
    with pytest.raises(laco.Pendente):
        laco.executar(c, 'toy', f.papeis, confirmar=confirma, rota='modelo-a')
    assert f.n['propor'] == 0


def test_juiz_subprocesso_so_devolve_veredito_publico(tmp_path):
    from hardlab import laco

    ok = [sys.executable, '-c', 'import sys,json;p=sys.stdin.read();print("segredo-interno",file=sys.stderr);'
          'print(json.dumps({"veredito":"passou" if p=="2" else "reprovou","codigos":[] if p=="2" else ["ESCALA_INCORRETA"]}))']
    j = laco.juiz_subprocesso(ok, timeout=10)
    assert j({'proposta': '2'}) == {'veredito': 'passou', 'codigos': []}
    assert j({'proposta': '3'}) == {'veredito': 'reprovou', 'codigos': ['ESCALA_INCORRETA']}
    for argv in ([sys.executable, '-c', 'import time;time.sleep(5)'], [sys.executable, '-c', 'print("lixo")'],
                 [sys.executable, '-c', 'import sys;sys.exit(3)']):
        r = laco.juiz_subprocesso(argv, timeout=1)({'proposta': '2'})
        assert r == {'veredito': 'infra', 'codigos': []}
