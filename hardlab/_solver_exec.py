"""Executa `solve` de uma solução candidata sobre entradas JSON; nunca vê o verificador. Não importar."""
import copy
import json
import signal
import sys

sys.dont_write_bytecode = True


def estouro(*_):
    raise TimeoutError()


def main():
    p = json.loads(sys.stdin.read())
    ns = {}
    exec(compile(p['codigo'], '<solucao>', 'exec'), ns)
    signal.signal(signal.SIGALRM, estouro)
    saidas = []
    for x in p['entradas']:
        try:
            signal.alarm(p.get('por_entrada', 5))
            saidas.append(json.loads(json.dumps(ns['solve'](copy.deepcopy(x)))))
        except BaseException:
            saidas.append({'__erro__': True})
        finally:
            signal.alarm(0)
    print(json.dumps(saidas))


main()
