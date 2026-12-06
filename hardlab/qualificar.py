"""Qualificação determinística de candidatas de task, sem modelo e falhando fechado.

Uma candidata só entra no laço de dificuldade se o próprio pacote prova que o verificador discrimina:
referência aceita, segunda rota independente concordando, perturbações e mutantes rejeitados,
atalhos triviais rejeitados, veredito determinístico. Só os códigos públicos saem daqui; `detalhe` é privado.
"""

CODIGOS = ('REF_REJEITADA', 'ROTA2_DISCORDA', 'MUTANTE_VIVO', 'ATALHO_ACEITO', 'NAO_DETERMINISTICO',
           'ENTRADAS_INSUFICIENTES', 'SAIDA_CONSTANTE', 'ERRO_INFRA')


class _Infra(Exception):
    pass


def _chamar(f, *a):
    try:
        return f(*a)
    except Exception as e:  # qualquer falha de código da candidata é falha de infraestrutura, nunca aprovação
        raise _Infra(type(e).__name__) from e


def _aceita(verificador, entrada, saida):
    return bool(_chamar(verificador, entrada, saida))


def _aceita_mutante(verificador, entrada, saida):
    """Saída de mutante/perturbação: se o verificador quebra, a saída não foi aceita."""
    try:
        return bool(verificador(entrada, saida))
    except Exception:
        return False


def _perturbacoes(v, escalas):
    out = []
    if isinstance(v, bool):
        return [not v]
    if isinstance(v, (int, float)):
        for e in escalas:
            d = e * max(abs(v), 1.0)
            out += [v + d, v - d]
    elif isinstance(v, str):
        out += [v[:-1], v + 'x']
    elif isinstance(v, (list, tuple)) and v:
        t = type(v)
        out += [t(v[:-1]), t(reversed(v))]
        if isinstance(v[0], (int, float)) and not isinstance(v[0], bool):
            out += [t([v[0] + max(abs(v[0]), 1.0) * escalas[0], *v[1:]])]
    return [p for p in out if repr(p) != repr(v)]


def qualificar(c, *, minimo_entradas=6, taxa_morte=1.0, escalas=(0.01, 0.1)):
    """`c`: entradas, referencia, rota2, verificador(entrada, saida)->bool, mutantes (programas errados)."""
    codigos, det = set(), {}
    try:
        xs = list(c['entradas'])
        if len(xs) < minimo_entradas:
            return _resultado({'ENTRADAS_INSUFICIENTES'}, {'entradas': len(xs)})
        ver = c['verificador']
        ref = [_chamar(c['referencia'], x) for x in xs]
        v1 = [_aceita(ver, x, s) for x, s in zip(xs, ref)]
        v2 = [_aceita(ver, x, s) for x, s in zip(xs, ref)]
        if v1 != v2:
            codigos.add('NAO_DETERMINISTICO')
        if not all(v1) or not all(v2):
            codigos.add('REF_REJEITADA')
        if len({repr(s) for s in ref}) < 2:
            codigos.add('SAIDA_CONSTANTE')
        r2 = [_chamar(c['rota2'], x) for x in xs]
        if not all(_aceita(ver, x, s) for x, s in zip(xs, r2)):
            codigos.add('ROTA2_DISCORDA')
        if codigos & {'REF_REJEITADA', 'NAO_DETERMINISTICO'}:
            return _resultado(codigos, {'passo': 'referencia'})
        vivos_pert = sum(1 for x, s in zip(xs, ref) for p in _perturbacoes(s, escalas) if _aceita_mutante(ver, x, p))
        if vivos_pert:
            codigos.add('MUTANTE_VIVO')
        det['perturbacoes_vivas'] = vivos_pert
        comuns = {repr(s): s for s in ref}
        triviais = [max(comuns.values(), key=lambda s: sum(repr(s) == repr(t) for t in ref)), ref[0], 0]
        if any(repr(b) != repr(s) and _aceita_mutante(ver, x, b) for b in triviais for x, s in zip(xs, ref)):
            codigos.add('ATALHO_ACEITO')
        mortos = equivalentes = 0
        for m in c.get('mutantes', []):
            try:
                saidas = [m(x) for x in xs]
            except Exception:  # mutante que quebra é detectado, não é falha de infraestrutura
                mortos += 1
                continue
            if all(repr(a) == repr(b) for a, b in zip(saidas, ref)):
                equivalentes += 1
            elif any(not _aceita_mutante(ver, x, a) for x, a in zip(xs, saidas)):
                mortos += 1
        validos = len(c.get('mutantes', [])) - equivalentes
        det.update(mutantes_mortos=mortos, mutantes_equivalentes=equivalentes, mutantes_validos=validos)
        if validos and mortos / validos < taxa_morte:
            codigos.add('MUTANTE_VIVO')
    except _Infra as e:
        return _resultado({'ERRO_INFRA'}, {'erro': str(e)})
    return _resultado(codigos, det)


def _resultado(codigos, detalhe):
    ordem = [x for x in CODIGOS if x in codigos]
    return {'passou': not ordem, 'codigos': ordem, 'detalhe': detalhe}


def publico(r):
    """Forma entregue ao laço/autor: veredito e códigos públicos, nunca o detalhe."""
    if r['passou']:
        return {'veredito': 'passou', 'codigos': []}
    if r['codigos'] == ['ERRO_INFRA']:
        return {'veredito': 'infra', 'codigos': [], 'dica': str(r['detalhe'].get('erro', ''))[:80]}
    return {'veredito': 'reprovou', 'codigos': list(r['codigos'])}
