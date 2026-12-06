"""Autoria de candidatas de task com laço verificado: autor → qualificação → crítica confirmada → revisão → solvers.

`chamar(papel, prompt) -> (texto, tokens)` é injetado (veja `modelos.codex`). Nada aqui depende de provedor.
"""
from . import modelos, pacote

AVISO = 'A crítica anterior não foi confirmada por contraexemplo executável e foi descartada.'

AUTOR = """You are authoring ONE hard computational-science task to evaluate AI agents.
Seed (domain brief): {seed}

Reply with exactly two fenced blocks, nothing else:
```statement
(the task text shown to solvers: exact JSON input schema, JSON output schema, units and tolerance. Unambiguous, solvable, and without revealing the method.)
```
```python
(a Python module using only stdlib/numpy/scipy, deterministic, running in <10 s in total, defining:)
def entradas(): ...        # >=8 JSON-serializable inputs, includes edge cases
def entradas_ocultas(): ... # >=10 JSON-serializable hidden test inputs for solvers, not copies of the above
def referencia(x): ...     # reference solution -> JSON-serializable output
def rota2(x): ...          # a genuinely independent second method (different algorithm), same output
def verificador(x, s): ... # bool; robust: reject wrong types, NaN/inf, wrong shapes; justified tolerance
def mutantes(): ...        # list of >=5 callables x->output, each plausibly wrong in a DIFFERENT realistic way
```
The task must be hard: a strong coder who reads only the statement should plausibly miss a physical or numerical subtlety, yet the answer must be unique and checkable.
{revisao}"""

REVISAO = """
Your previous attempt is below. Fix it. Public judge feedback codes: {codigos}.
{critica}
Previous statement:
{enunciado}
Previous module:
{fonte}
"""

CRITICO = """You are an adversarial reviewer of a task package. You must find a concrete INPUT (JSON) on which the reference
or the second route is rejected by the verifier or crashes. Only a confirmed input counts; opinions are discarded.
Public judge codes for this package: {codigos}.
Statement:
{enunciado}
Module:
{fonte}
Reply with exactly: ```input\n<JSON input>\n``` and ```critique\n<one paragraph explaining the failure>\n```"""

SOLVER = """Solve the following task by writing Python. Use only stdlib/numpy/scipy, no files or network.
Reply with exactly one fenced ```python block defining `def solve(x):` where x is the decoded JSON input and the
return value is JSON-serializable and follows the output schema.

{enunciado}"""


ENDURECER = """The task package below is valid but TOO EASY: {aprovados} of {total} independent solvers solved it fully
(hidden inputs included). Make it genuinely harder WITHOUT making it ambiguous or unsolvable: introduce a real subtlety
(physical, numerical or definitional) that the straightforward approach shown below would get wrong, while keeping the
answer unique and checkable. The package must still pass all qualification gates (reference accepted, independent second
route agrees, mutants and perturbations rejected, deterministic, under 10 s).
Reply with exactly two fenced blocks, nothing else: first ```statement (the new task text for solvers), then ```python (the complete new module defining entradas, entradas_ocultas, referencia, rota2, verificador, mutantes as before).

Seed: {seed}
Current statement:
{enunciado}
Current module:
{fonte}
One solver's approach (it passed):
{abordagem}
"""


def _faixa(solvers):
    return max(1, int(0.4 * solvers))


def _qualificar_e_resolver(chamar, enun, fonte, solvers, tokens):
    aprovados, abordagem, avaliacoes = 0, '', []
    for indice in range(solvers):
        texto, t = chamar('solver', SOLVER.format(enunciado=enun))
        tokens['solver'] += t or 0
        codigo = modelos.bloco(texto, 'python')
        try:
            r = pacote.avaliar_solucao(fonte, codigo) if codigo else {'aprovadas': 0, 'total': 1}
        except ValueError:
            r = {'aprovadas': 0, 'total': 1}
        passou = r['aprovadas'] == r['total']
        avaliacoes.append({'solver': indice + 1, 'aprovou': passou,
                           'aprovadas': r['aprovadas'], 'total': r['total'], 'codigo': codigo or ''})
        if passou:
            aprovados, abordagem = aprovados + 1, abordagem or codigo
    return aprovados, abordagem, avaliacoes


def autorar(seed, chamar, *, max_tentativas=3, verificar_critica=True, solvers=3, max_endurecer=0):
    tokens = {'autor': 0, 'critico': 0, 'solver': 0}
    codigos, enun, fonte, critica, descartadas, dica, pacotes = [], None, None, '', 0, '', []
    versao_atual = None
    qualificada = False
    for n in range(1, max_tentativas + 1):
        revisao = '' if n == 1 or fonte is None else REVISAO.format(
            codigos=', '.join(codigos[-1]) or 'none', critica=critica + dica, enunciado=enun, fonte=fonte)
        texto, t = chamar('autor', AUTOR.format(seed=seed, revisao=revisao))
        tokens['autor'] += t or 0
        e, f = modelos.bloco(texto, 'statement'), modelos.bloco(texto, 'python')
        if not e or not f:
            pacotes.append({'versao': len(pacotes) + 1, 'fase': 'autor', 'enunciado': e,
                            'veredito': 'formato', 'codigos': ['FORMATO'],
                            'bruto': texto[:300] + ' ... ' + texto[-300:]})
            codigos.append(['FORMATO'])
            critica = ''
            continue
        enun, fonte = e, f
        q = pacote.qualificar_fonte(fonte)
        versao_atual = len(pacotes) + 1
        pacotes.append({'versao': versao_atual, 'fase': 'autor', 'enunciado': enun,
                        'veredito': q['veredito'], 'codigos': q['codigos'],
                        'dica': q.get('dica', ''), 'fonte': fonte})
        codigos.append(q['codigos'] if q['veredito'] != 'infra' else ['ERRO_INFRA'])
        dica = ('\nThe package crashed or timed out in the judge sandbox (%s). Check that every function runs on every input, '
                'stays under 10 s in total, and that mutants/second route do not rely on unavailable modules.' % q.get('dica', '')
                ) if q['veredito'] == 'infra' else ''
        if q['veredito'] == 'passou':
            qualificada = True
            break
        if n == max_tentativas:
            break
        texto, t = chamar('critico', CRITICO.format(codigos=', '.join(codigos[-1]) or 'none', enunciado=enun, fonte=fonte))
        tokens['critico'] += t or 0
        entrada, texto_critica = modelos.bloco(texto, 'input'), modelos.bloco(texto, 'critique') or ''
        if verificar_critica and not (entrada and pacote.confirmar_contraexemplo(fonte, entrada)):
            critica, descartadas = AVISO, descartadas + 1
        else:
            critica = ('Reviewer critique' + (' (confirmed by execution on input %s)' % entrada if verificar_critica else '')
                       + ': ' + texto_critica)
    resultado = dict(qualificada=qualificada, tentativas=len(codigos), codigos=codigos, criticas_descartadas=descartadas,
                     tokens=tokens, solvers_aprovados=None, dificil=None, sem_testemunha=None, rodadas=[], pacotes=pacotes,
                     versao_final=versao_atual,
                     enunciado=enun, fonte=fonte)
    if not qualificada:
        return resultado
    melhor = None
    for rodada in range(max_endurecer + 1):
        aprovados, abordagem, avaliacoes = _qualificar_e_resolver(chamar, enun, fonte, solvers, tokens)
        resultado['rodadas'].append({'qualificada': True, 'aprovados': aprovados,
                                     'versao': versao_atual, 'solvers': avaliacoes})
        if melhor is None or 1 <= aprovados <= (melhor['aprovados'] or 10**9):  # fica a mais difícil que ainda tem testemunha
            melhor = dict(enun=enun, fonte=fonte, aprovados=aprovados, versao=versao_atual)
        if 1 <= aprovados <= _faixa(solvers) or rodada == max_endurecer or aprovados == 0:
            break
        # fácil demais: endurecer, exigindo que o novo pacote passe de novo por todas as portas
        novo, ok = None, False
        for _ in range(max_tentativas):
            texto, t = chamar('autor', ENDURECER.format(seed=seed, aprovados=aprovados, total=solvers, enunciado=enun,
                                                        fonte=fonte, abordagem=abordagem[:2500]))
            tokens['autor'] += t or 0
            e2, f2 = modelos.bloco(texto, 'statement'), modelos.bloco(texto, 'python')
            q2 = pacote.qualificar_fonte(f2) if e2 and f2 else None
            versao_candidata = len(pacotes) + 1
            if not q2:
                pacotes.append({'versao': versao_candidata, 'fase': 'endurecer', 'enunciado': e2,
                                'veredito': 'formato', 'codigos': ['FORMATO'], 'dica': '',
                                'bruto': texto[:300] + ' ... ' + texto[-300:]})
            if q2:
                pacotes.append({'versao': versao_candidata, 'fase': 'endurecer', 'enunciado': e2,
                                'veredito': q2['veredito'], 'codigos': q2['codigos'],
                                'dica': q2.get('dica', ''), 'fonte': f2})
            if q2 and q2['veredito'] == 'passou':
                novo, ok = (e2, f2, versao_candidata), True
                break
        if not ok:
            resultado['rodadas'].append({'qualificada': False, 'aprovados': None})
            break
        enun, fonte, versao_atual = novo
    aprovados = melhor['aprovados']
    resultado.update(enunciado=melhor['enun'], fonte=melhor['fonte'], versao_final=melhor['versao'],
                     solvers_aprovados=aprovados,
                     dificil=1 <= aprovados <= _faixa(solvers), sem_testemunha=aprovados == 0)
    return resultado
