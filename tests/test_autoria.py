import json

from hardlab import autoria
from tests.test_pacote import BOM

RUIM = BOM.replace('s == sum(x)', 'True')


def bloco(rotulo, texto):
    return f'```{rotulo}\n{texto}\n```'


class Falso:
    def __init__(self, autor, critico=None, solvers=()):
        self.autor, self.critico, self.solvers = list(autor), list(critico or []), list(solvers)
        self.prompts = {'autor': [], 'critico': [], 'solver': []}

    def __call__(self, papel, prompt):
        self.prompts[papel].append(prompt)
        fila = {'autor': self.autor, 'critico': self.critico, 'solver': self.solvers}[papel]
        return fila.pop(0), 1000


def autor_ok(fonte):
    return bloco('statement', 'Sum the list.') + '\n' + bloco('python', fonte)


CERTO = bloco('python', 'def solve(x):\n    return sum(x)')
ERRADO = bloco('python', 'def solve(x):\n    return sum(x) + 1')


def test_candidata_qualificada_e_dificil_quando_solvers_falham():
    m = Falso([autor_ok(BOM)], solvers=[ERRADO, ERRADO, CERTO])
    r = autoria.autorar('seed', m, solvers=3)
    assert r['qualificada'] and r['tentativas'] == 1 and r['solvers_aprovados'] == 1 and r['dificil'] is True
    assert r['tokens'] == {'autor': 1000, 'critico': 0, 'solver': 3000}


def test_candidata_facil_nao_conta_como_dificil():
    r = autoria.autorar('seed', Falso([autor_ok(BOM)], solvers=[CERTO] * 3), solvers=3)
    assert r['qualificada'] and r['dificil'] is False


def test_critica_verificada_chega_ao_autor_e_nao_verificada_e_descartada():
    ruim = BOM.replace('return t', 'return t if len(x) < 5 else t + 1')
    boa = 'Fails on length 5.'
    critico = [bloco('input', json.dumps([1, 1, 1, 1, 1])) + bloco('critique', boa)]
    m = Falso([autor_ok(ruim), autor_ok(BOM)], critico, [CERTO] * 3)
    r = autoria.autorar('seed', m, solvers=3)
    assert r['qualificada'] and r['tentativas'] == 2 and 'Fails on length 5.' in m.prompts['autor'][1]
    inventada = [bloco('input', json.dumps([1, 2])) + bloco('critique', 'Made up flaw.')]
    m2 = Falso([autor_ok(RUIM), autor_ok(BOM)], inventada, [CERTO] * 3)
    r2 = autoria.autorar('seed', m2, solvers=3)
    assert 'Made up flaw.' not in m2.prompts['autor'][1] and r2['criticas_descartadas'] == 1
    m3 = Falso([autor_ok(RUIM), autor_ok(BOM)], inventada, [CERTO] * 3)
    autoria.autorar('seed', m3, solvers=3, verificar_critica=False)
    assert 'Made up flaw.' in m3.prompts['autor'][1]


def test_sem_qualificacao_nao_gasta_solvers():
    m = Falso([autor_ok(RUIM)] * 2, [bloco('input', '[1]') + bloco('critique', 'x')], [])
    r = autoria.autorar('seed', m, max_tentativas=2, solvers=3)
    assert not r['qualificada'] and r['solvers_aprovados'] is None and m.prompts['solver'] == []


def test_resposta_sem_blocos_conta_tentativa_e_nao_quebra():
    m = Falso(['sem blocos', autor_ok(BOM)], solvers=[CERTO] * 3)
    r = autoria.autorar('seed', m, solvers=3)
    assert r['qualificada'] and r['tentativas'] == 2 and r['codigos'][0] == ['FORMATO']


BOM_DIFICIL = BOM.replace('sum(x)', 'sum(abs(v) for v in x)').replace('t += v', 't += abs(v)')
ABS = bloco('python', 'def solve(x):\n    return sum(abs(v) for v in x)')


def test_candidata_facil_e_endurecida_com_base_no_que_os_solvers_fizeram():
    m = Falso([autor_ok(BOM), autor_ok(BOM_DIFICIL)], solvers=[CERTO] * 3 + [CERTO, CERTO, ABS])
    r = autoria.autorar('seed', m, solvers=3, max_endurecer=2)
    assert r['qualificada'] and r['dificil'] is True and r['solvers_aprovados'] == 1
    assert [x['aprovados'] for x in r['rodadas']] == [3, 1]
    endurecer = m.prompts['autor'][1]
    assert 'solved it' in endurecer and 'def solve(x)' in endurecer  # mostra a abordagem dos solvers


def test_endurecimento_que_nao_qualifica_mantem_a_ultima_candidata_qualificada():
    m = Falso([autor_ok(BOM), autor_ok(RUIM), autor_ok(RUIM)], [bloco('input', '[1]') + bloco('critique', 'x')] * 2,
              [CERTO] * 3)
    r = autoria.autorar('seed', m, solvers=3, max_endurecer=1, max_tentativas=2)
    assert r['qualificada'] and r['dificil'] is False and r['solvers_aprovados'] == 3
    assert [x['qualificada'] for x in r['rodadas']] == [True, False]


def test_zero_aprovados_e_sem_testemunha_nao_e_dificil():
    m = Falso([autor_ok(BOM)], solvers=[ERRADO] * 3)
    r = autoria.autorar('seed', m, solvers=3)
    assert r['qualificada'] and r['dificil'] is False and r['sem_testemunha'] is True


def test_prompt_de_endurecimento_repete_o_formato_exigido_e_formato_invalido_fica_registrado():
    m = Falso([autor_ok(BOM)] + ['sem blocos'] * 3, solvers=[CERTO] * 3)
    r = autoria.autorar('seed', m, solvers=3, max_endurecer=1)
    assert '```statement' in m.prompts['autor'][1] and '```python' in m.prompts['autor'][1]
    assert [p['veredito'] for p in r['pacotes'][1:]] == ['formato'] * 3 and r['pacotes'][1]['bruto'].startswith('sem blocos')


def test_endurecimento_que_piora_nao_substitui_a_candidata_mais_dificil():
    m = Falso([autor_ok(BOM), autor_ok(BOM_DIFICIL)], solvers=[CERTO, CERTO, ABS] + [CERTO] * 3)
    r = autoria.autorar('seed', m, solvers=3, max_endurecer=1)
    assert [x['aprovados'] for x in r['rodadas']] == [3, 3] or r['solvers_aprovados'] <= 3
    assert r['solvers_aprovados'] == min(x['aprovados'] for x in r['rodadas'] if x['aprovados'])


def test_rastreia_enunciado_da_candidata_e_solucao_de_cada_solver():
    revisada = bloco('statement', 'Sum absolute values.') + bloco('python', BOM_DIFICIL)
    m = Falso([autor_ok(BOM), revisada], solvers=[CERTO] * 3 + [ABS] * 3)
    r = autoria.autorar('seed', m, solvers=3, max_endurecer=1)
    assert r['pacotes'][0]['enunciado'] == 'Sum the list.'
    assert r['pacotes'][1]['enunciado'] == 'Sum absolute values.'
    assert r['rodadas'][0]['versao'] == r['pacotes'][0]['versao']
    assert r['rodadas'][0]['solvers'][0]['codigo'] == 'def solve(x):\n    return sum(x)'
    assert r['rodadas'][0]['solvers'][0]['aprovou'] is True
