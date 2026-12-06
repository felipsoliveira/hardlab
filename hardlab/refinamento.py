"""Revisão interna retomável sobre experimentos do M5; sem rodar código/modelos."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sys

from . import db, experimentos

MANIFESTO = 'refinamento-publico.json'
LIMITE = 32_768
LIMITE_JSON = 6 * LIMITE + 4096


def _json(valor):
    return json.dumps(valor, ensure_ascii=False, sort_keys=True, allow_nan=False)


def _texto(valor):
    if not isinstance(valor, str) or len(valor) > LIMITE or not valor.strip():
        return False
    try:
        valor.encode('utf-8')
    except UnicodeEncodeError:
        return False
    return True


def _objeto(pares):
    d = dict(pares)
    if len(d) != len(pares):
        raise ValueError('chave JSON duplicada')
    return d


def _manifesto(c, exp_id):
    experimentos.exigir_selo(c, exp_id)
    e = c.execute('SELECT pasta, selo_sha FROM experimento WHERE id=?', (exp_id,)).fetchone()
    pasta = Path(e['pasta'])
    selo = (pasta / 'selo-hardlab.json').read_bytes()
    if hashlib.sha256(selo).hexdigest() != e['selo_sha']:
        raise ValueError('selo alterado')
    digest = json.loads(selo)['arquivos'].get(MANIFESTO)
    if not digest:
        raise ValueError('manifesto público ausente no selo')
    with (pasta / MANIFESTO).open('rb') as f:
        raw = f.read(LIMITE_JSON + 1)
    if len(raw) > LIMITE_JSON or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('manifesto público alterado ou grande demais')
    m = json.loads(raw, object_pairs_hook=_objeto)
    if (not isinstance(m, dict) or set(m) != {'problema', 'max_tentativas', 'codigos'}
            or not _texto(m['problema']) or type(m['max_tentativas']) is not int
            or not 1 <= m['max_tentativas'] <= 8 or not isinstance(m['codigos'], list)
            or len(m['codigos']) > 16 or any(not isinstance(x, str) or not re.fullmatch(r'[A-Z][A-Z0-9_]{0,39}', x)
                                          for x in m['codigos'])
            or len(set(m['codigos'])) != len(m['codigos'])):
        raise ValueError('manifesto público inválido')
    return m, e['selo_sha']


def _ler(c, exp_id):
    return [(r['etapa'], r['direcao'], json.loads(r['conteudo'])) for r in c.execute(
        "SELECT etapa,direcao,conteudo FROM refinamento_etapa WHERE experimento_id=? ORDER BY etapa,direcao", (exp_id,))]


def _gravar(c, exp_id, etapa, direcao, valor):
    c.execute('INSERT INTO refinamento_etapa VALUES (?,?,?,?,?)', (exp_id, etapa, direcao, _json(valor), db.agora()))


def pedir(c, exp_id):
    """Reserva o próximo pedido; devolve o mesmo pedido enquanto não houver recibo."""
    with db.tx(c):
        m, selo = _manifesto(c, exp_id)
        eventos = _ler(c, exp_id)
        entrada = {'problema': m['problema']}
        papel = 'propor'
        if eventos:
            etapa, direcao, resposta = eventos[-1]
            if direcao == 'pedido':
                return resposta
            req = eventos[-2][2]
            n = req['tentativa']
            if req['papel'] == 'propor':
                papel = 'julgar'
                entrada = resposta.copy()
            elif req['papel'] == 'julgar':
                v = resposta['veredito']
                if v != 'reprovou' or n >= m['max_tentativas']:
                    status = {'passou': 'aprovado', 'reprovou': 'esgotado', 'infra': 'infra'}[v]
                    return {'status': status, 'tentativas': n}
                papel = 'criticar'
                entrada.update(req['entrada'], codigos=resposta['codigos'])
            else:
                entrada.update(eventos[-2][2]['entrada'], critica=resposta['critica'])
                n += 1
        else:
            etapa, n = 0, 1
        req = {'papel': papel, 'tentativa': n, 'entrada': entrada}
        req['id'] = hashlib.sha256(_json([exp_id, selo, etapa + 1, req]).encode()).hexdigest()
        _gravar(c, exp_id, etapa + 1, 'pedido', req)
        return req


def _validar(papel, resposta, permitidos):
    if isinstance(resposta, dict):
        if papel in ('propor', 'criticar'):
            chave = 'proposta' if papel == 'propor' else 'critica'
            if set(resposta) == {chave} and _texto(resposta[chave]):
                return
        elif set(resposta) == {'veredito', 'codigos'}:
            v, cs = resposta['veredito'], resposta['codigos']
            if (v in ('passou', 'reprovou', 'infra') and isinstance(cs, list)
                    and len(cs) <= len(permitidos) and all(isinstance(x, str) and x in permitidos for x in cs)
                    and len(cs) == len(set(cs)) and (not cs or v == 'reprovou')):
                return
    raise ValueError('resposta inválida para o papel')


def _despachos(c, exp_id, etapa):
    return {r['tipo']: json.loads(r['conteudo']) for r in c.execute(
        'SELECT tipo,conteudo FROM refinamento_despacho WHERE experimento_id=? AND etapa=?', (exp_id, etapa))}


def _despacho(c, exp_id, etapa, tipo, conteudo):
    c.execute('INSERT INTO refinamento_despacho VALUES (?,?,?,?,?)', (exp_id, etapa, tipo, _json(conteudo), db.agora()))


def reservar(c, exp_id, pedido_id, rota):
    """Apenas quem recebe `reservado` pode entregar o pedido à rota externa."""
    if c.in_transaction:
        raise ValueError('reserva exige transação própria')
    if not isinstance(rota, str) or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', rota):
        raise ValueError('rota inválida')
    with db.tx(c):
        req = pedir(c, exp_id)
        if req.get('id') != pedido_id or 'id' not in req:
            raise ValueError('pedido não é a etapa atual')
        etapa = _ler(c, exp_id)[-1][0]
        reserva = _despachos(c, exp_id, etapa).get('reserva')
        if reserva is not None:
            return {'status': 'pendente', 'id': pedido_id, 'rota': reserva['rota']}
        _despacho(c, exp_id, etapa, 'reserva', {'rota': rota})
        return {'status': 'reservado', 'rota': rota, **req}


def receber(c, exp_id, pedido_id, resposta):
    """Recebe de uma etapa manual, sem despacho externo reservado."""
    return _receber(c, exp_id, pedido_id, resposta, None)


def conciliar(c, exp_id, pedido_id, resposta, evidencia):
    """Liga uma resposta externa confirmada ao comprovante verificado pelo operador."""
    if (not isinstance(evidencia, dict) or set(evidencia) != {'referencia', 'sha256'}
            or not isinstance(evidencia['referencia'], str)
            or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,191}', evidencia['referencia'])
            or not isinstance(evidencia['sha256'], str) or not re.fullmatch(r'[0-9a-f]{64}', evidencia['sha256'])):
        raise ValueError('comprovante inválido')
    return _receber(c, exp_id, pedido_id, resposta, evidencia)


def _receber(c, exp_id, pedido_id, resposta, evidencia):
    with db.tx(c):
        m, _ = _manifesto(c, exp_id)
        eventos = _ler(c, exp_id)
        for i, (etapa, direcao, valor) in enumerate(eventos):
            if direcao != 'pedido' or valor['id'] != pedido_id:
                continue
            despacho = _despachos(c, exp_id, etapa)
            if ('reserva' in despacho) != (evidencia is not None):
                raise ValueError('comprovante obrigatório para etapa reservada e proibido sem reserva')
            _validar(valor['papel'], resposta, m['codigos'])
            if i + 1 < len(eventos):
                if eventos[i + 1][2] != resposta or despacho.get('comprovante') != evidencia:
                    raise ValueError('recibo em conflito')
            else:
                _gravar(c, exp_id, etapa, 'resposta', resposta)
                if evidencia is not None:
                    _despacho(c, exp_id, etapa, 'comprovante', evidencia)
            return {'recibo': pedido_id}
        raise ValueError('pedido desconhecido')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('experimento')
    sub = parser.add_subparsers(dest='acao', required=True)
    sub.add_parser('pedir')
    reserva = sub.add_parser('reservar')
    reserva.add_argument('pedido_id')
    reserva.add_argument('rota')
    sub.add_parser('receber').add_argument('pedido_id')
    sub.add_parser('conciliar').add_argument('pedido_id')
    a = parser.parse_args()
    try:
        if not a.db.is_file():
            raise ValueError('banco HardLab inexistente')
        with closing(db.conectar(a.db)) as c:
            if a.acao == 'pedir':
                resultado = pedir(c, a.experimento)
            elif a.acao == 'reservar':
                resultado = reservar(c, a.experimento, a.pedido_id, a.rota)
            else:
                raw = sys.stdin.buffer.read(LIMITE_JSON + 1)
                if len(raw) > LIMITE_JSON:
                    raise ValueError('resposta muito grande')
                payload = json.loads(raw, object_pairs_hook=_objeto)
                if a.acao == 'conciliar':
                    if not isinstance(payload, dict) or set(payload) != {'resposta', 'evidencia'}:
                        raise ValueError('conciliação exige resposta e evidencia')
                    resultado = conciliar(c, a.experimento, a.pedido_id, payload['resposta'], payload['evidencia'])
                else:
                    resultado = receber(c, a.experimento, a.pedido_id, payload)
        print(_json(resultado))
    except (OSError, ValueError, RecursionError) as e:
        parser.exit(2, f'{e}\n')


if __name__ == '__main__':
    main()
