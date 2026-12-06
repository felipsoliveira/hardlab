"""Compose research-only formula ASTs after a semantic interface is attested."""


def _symbols(t):
    if t[0] == 'symbol':
        return set() if t[1] == 'π' else {t[1]}
    if t[0] == 'number':
        return set()
    return set().union(*(_symbols(k) for k in t[1:]))


def inverse(p, variable):
    """Isolate a symbol on one linear path. Coefficient zeros remain outside domain."""
    def isolate(t, rhs):
        if t[0] == 'symbol' and t[1] == variable:
            return rhs
        if t[0] == 'neg':
            return isolate(t[1], ('neg', rhs))
        if t[0] not in ('+', '-', '*', '/'):
            raise ValueError('not an invertible linear path')
        op, a, b = t
        left, right = variable in _symbols(a), variable in _symbols(b)
        if left == right or (op == '/' and right):
            raise ValueError('not an invertible linear path')
        if left:
            return isolate(a, ({'+':'-', '-':'+', '*':'/', '/':'*'}[op], rhs, b))
        return isolate(b, (('-', a, rhs) if op == '-' else ('-' if op == '+' else '/', rhs, a)))

    if variable not in p['inputs']:
        raise ValueError('unknown variable')
    tree = isolate(p['tree'], ('symbol', p['output']))
    return dict(output=variable, inputs=sorted(_symbols(tree)), tree=tree)


def join(a, b, slot, produced, required):
    """Role and unit both match; disallow silent capture of symbols scoped to different papers."""
    if (produced != required or len(produced) != 2 or not all(produced) or slot not in b['inputs']
            or set(a['inputs']) & (set(b['inputs']) | {b['output']})):
        raise ValueError('incompatible scientific interface')

    def substitute(t):
        if t[0] == 'symbol':
            return a['tree'] if t[1] == slot else tuple(t)
        if t[0] == 'number':
            return tuple(t)
        return (t[0], *(substitute(k) for k in t[1:]))

    tree = substitute(b['tree'])
    return dict(output=b['output'], inputs=sorted(_symbols(tree)), tree=tree)
