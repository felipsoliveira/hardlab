"""Executor isolado do pacote de uma candidata (processo próprio, entrada/saída JSON). Não importar."""
import copy
import json
import sys

sys.dont_write_bytecode = True


def rt(v):
    return json.loads(json.dumps(v))


def carregar(fonte):
    ns = {}
    exec(compile(fonte, '<pacote>', 'exec'), ns)
    return ns


def main():
    p = json.loads(sys.stdin.read())
    modo, ns = p['modo'], carregar(p['fonte'])
    if modo == 'ocultas':
        out = rt(ns['entradas_ocultas']())
    elif modo == 'qualificar':
        sys.path.insert(0, p['raiz'])
        from hardlab import qualificar

        def embrulha(f):
            return lambda x: rt(f(copy.deepcopy(x)))
        cand = dict(entradas=rt(ns['entradas']()) + rt(ns['entradas_ocultas']()), referencia=embrulha(ns['referencia']), rota2=embrulha(ns['rota2']),
                    verificador=lambda x, s: bool(ns['verificador'](copy.deepcopy(x), copy.deepcopy(s))),
                    mutantes=[embrulha(m) for m in ns['mutantes']()])
        out = qualificar.publico(qualificar.qualificar(cand))
    elif modo == 'verificar':
        xs, ys = rt(ns['entradas_ocultas']()), p['saidas']
        out = []
        for x, y in zip(xs, ys):
            try:
                out.append(False if isinstance(y, dict) and y.get('__erro__') else bool(ns['verificador'](x, y)))
            except Exception:
                out.append(False)
    elif modo == 'contra':
        x, ok = p['entrada'], False
        for f in ('referencia', 'rota2'):
            try:
                ok = ok or not ns['verificador'](copy.deepcopy(x), rt(ns[f](copy.deepcopy(x))))
            except Exception:
                ok = True
        out = ok
    else:
        raise ValueError(modo)
    print(json.dumps(out))


main()
