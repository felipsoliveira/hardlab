import random

import pytest

from hardlab import qualificar as q

ENTRADAS = [[1, 2, 3], [5, -2, 8, 1], [10], [0, 0, 7], [4, 4, 4, 4], [-3, -9], [100, 200, 300], [2, 7, 1, 8, 2, 8]]


def referencia(x):
    return sum(x)


def rota2(x):  # segunda rota independente: laço manual
    t = 0
    for v in x:
        t += v
    return t


def verificador(entrada, saida):
    return isinstance(saida, (int, float)) and abs(saida - sum(entrada)) < 1e-9


def candidata(**kw):
    base = dict(entradas=ENTRADAS, referencia=referencia, rota2=rota2, verificador=verificador, mutantes=[])
    base.update(kw)
    return base


def test_candidata_correta_passa():
    r = q.qualificar(candidata(mutantes=[lambda x: sum(x) + 1, lambda x: sum(x[:-1]), lambda x: max(x)]))
    assert r['passou'] and r['codigos'] == []
    assert r['detalhe']['mutantes_mortos'] == 3


def test_referencia_rejeitada_pelo_proprio_verificador():
    r = q.qualificar(candidata(referencia=lambda x: sum(x) + 1))
    assert not r['passou'] and 'REF_REJEITADA' in r['codigos']


def test_segunda_rota_discordante():
    r = q.qualificar(candidata(rota2=lambda x: sum(x) if len(x) != 3 else sum(x) + 1))
    assert 'ROTA2_DISCORDA' in r['codigos']


def test_verificador_que_aceita_tudo_nao_passa():
    r = q.qualificar(candidata(verificador=lambda e, s: True, mutantes=[lambda x: sum(x) + 1]))
    assert not r['passou'] and {'ATALHO_ACEITO', 'MUTANTE_VIVO'} <= set(r['codigos'])


def test_tolerancia_frouxa_deixa_perturbacao_viva():
    frouxo = lambda e, s: isinstance(s, (int, float)) and abs(s - sum(e)) < 5
    r = q.qualificar(candidata(verificador=frouxo))
    assert 'MUTANTE_VIVO' in r['codigos']


def test_mutante_equivalente_nao_conta_como_vivo():
    r = q.qualificar(candidata(mutantes=[lambda x: sum(sorted(x))]))
    assert r['passou'] and r['detalhe']['mutantes_equivalentes'] == 1


def test_mutante_vivo_do_autor_reprova():
    r = q.qualificar(candidata(verificador=lambda e, s: isinstance(s, (int, float)) and s >= sum(e),
                               mutantes=[lambda x: sum(x) + 1]))
    assert 'MUTANTE_VIVO' in r['codigos']


def test_verificador_nao_deterministico_reprova():
    rng = random.Random(0)
    r = q.qualificar(candidata(verificador=lambda e, s: verificador(e, s) and rng.random() > 0.3))
    assert 'NAO_DETERMINISTICO' in r['codigos'] or 'REF_REJEITADA' in r['codigos']


def test_falha_de_infraestrutura_falha_fechado():
    def quebra(e, s):
        raise RuntimeError('boom')

    r = q.qualificar(candidata(verificador=quebra))
    assert not r['passou'] and r['codigos'] == ['ERRO_INFRA']


def test_poucas_entradas_ou_saida_constante_reprova():
    assert 'ENTRADAS_INSUFICIENTES' in q.qualificar(candidata(entradas=ENTRADAS[:2]))['codigos']
    r = q.qualificar(candidata(entradas=[[1, -1], [2, -2], [3, -3], [0], [5, -5], [9, -9]]))
    assert 'SAIDA_CONSTANTE' in r['codigos']


def test_codigos_publicos_nao_vazam_detalhe():
    r = q.qualificar(candidata(referencia=lambda x: sum(x) + 1))
    assert all(c in q.CODIGOS for c in r['codigos'])
    assert set(q.publico(r)) == {'veredito', 'codigos'} and q.publico(r)['veredito'] == 'reprovou'


def test_mutante_que_quebra_conta_como_morto_nao_como_infra():
    def quebra(x):
        raise OverflowError('mutante instável')

    r = q.qualificar(candidata(mutantes=[quebra, lambda x: sum(x) + 1]))
    assert r['passou'] and r['detalhe']['mutantes_mortos'] == 2


def test_verificador_que_quebra_so_na_saida_mutante_rejeita():
    def ver(e, s):
        if not isinstance(s, (int, float)) or isinstance(s, bool):
            raise TypeError('tipo inesperado')
        return abs(s - sum(e)) < 1e-9

    r = q.qualificar(candidata(verificador=ver, mutantes=[lambda x: 'texto']))
    assert r['passou']
