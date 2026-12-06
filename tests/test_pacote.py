import json
import textwrap

from hardlab import pacote

BOM = textwrap.dedent('''
    def entradas():
        return [[1, 2, 3], [5, -2, 8, 1], [10], [0, 0, 7], [4, 4, 4, 4], [-3, -9], [100, 200, 300], [2, 7, 1, 8, 2, 8]]

    def entradas_ocultas():
        return [[9, 9], [1, 1, 1, 1, 1], [-5, 5, 5], [123, 456], [0, 1], [7, 7, 7]]

    def referencia(x):
        return sum(x)

    def rota2(x):
        t = 0
        for v in x:
            t += v
        return t

    def verificador(x, s):
        return isinstance(s, int) and s == sum(x)

    def mutantes():
        return [lambda x: sum(x) + 1, lambda x: sum(x[:-1]), lambda x: max(x)]
''')


def test_qualifica_pacote_correto_em_processo_isolado():
    r = pacote.qualificar_fonte(BOM)
    assert r == {'veredito': 'passou', 'codigos': []}


def test_pacote_com_verificador_frouxo_reprova_com_codigos_publicos():
    r = pacote.qualificar_fonte(BOM.replace('s == sum(x)', 'True'))
    assert r['veredito'] == 'reprovou' and 'MUTANTE_VIVO' in r['codigos'] and set(r) == {'veredito', 'codigos'}


def test_fonte_quebrada_ou_lenta_vira_infra():
    assert pacote.qualificar_fonte('def entradas(:')['veredito'] == 'infra'
    assert pacote.qualificar_fonte(BOM + '\nwhile True: pass\n', timeout=2)['veredito'] == 'infra'
    assert pacote.qualificar_fonte(BOM.replace('def mutantes', 'def outra'))['veredito'] == 'infra'


def test_avalia_solucao_nas_entradas_ocultas_sem_expor_o_verificador():
    certo = 'def solve(x):\n    return sum(x)\n'
    errado = 'def solve(x):\n    return sum(x) + (1 if len(x) == 2 else 0)\n'
    quebrado = 'def solve(x):\n    raise ValueError()\n'
    assert pacote.avaliar_solucao(BOM, certo) == {'aprovadas': 6, 'total': 6}
    assert pacote.avaliar_solucao(BOM, errado) == {'aprovadas': 3, 'total': 6}
    assert pacote.avaliar_solucao(BOM, quebrado) == {'aprovadas': 0, 'total': 6}
    espiao = 'def solve(x):\n    return verificador(x, 0) or referencia(x)\n'
    assert pacote.avaliar_solucao(BOM, espiao)['aprovadas'] == 0  # o solver não enxerga o pacote


def test_contraexemplo_so_vale_se_reproduz_falha_no_pacote():
    ruim = BOM.replace('return t', 'return t if len(x) < 5 else t + 1')
    assert pacote.confirmar_contraexemplo(ruim, json.dumps([1, 1, 1, 1, 1])) is True
    assert pacote.confirmar_contraexemplo(ruim, json.dumps([1, 2])) is False
    assert pacote.confirmar_contraexemplo(ruim, 'nao-json') is False
    assert pacote.confirmar_contraexemplo(BOM, json.dumps([1, 1, 1, 1, 1])) is False
