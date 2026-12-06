"""Laço automático proposta → juiz → crítica → revisão sobre o diário de `refinamento`.

Diferenças deliberadas em relação a um laço de refinamento simples:
* a crítica só chega ao gerador se trouxer um contraexemplo que o próprio juiz confirma (anti-alucinação);
* proposta repetida reaproveita o veredito, sem nova chamada ao juiz;
* o histórico só vai aos papéis quando ligado, para medir seu efeito (ablação);
* etapa reservada e sem recibo nunca é reenviada (`Pendente`);
* o juiz de subprocesso só devolve veredito e códigos públicos; stderr e logs nunca saem dele.
Nenhum modelo é chamado aqui: os papéis são funções injetadas pelo operador.
"""
import hashlib
import json
import resource
import subprocess
import tempfile

from . import refinamento

AVISO = 'Crítica não confirmada por contraexemplo executável; releia o enunciado e os códigos públicos.'


class Pendente(Exception):
    """Etapa reservada a uma rota externa sem recibo: conciliar pelo ID antes de continuar."""


def _sha(texto):
    return hashlib.sha256(texto.encode()).hexdigest()


def _trilha(c, exp_id):
    """Tentativas já registradas no diário: proposta, códigos do juiz e crítica aplicada."""
    tent, papel_atual, n = {}, None, 0
    for _, direcao, valor in refinamento._ler(c, exp_id):
        if direcao == 'pedido':
            papel_atual, n = valor['papel'], valor['tentativa']
            tent.setdefault(n, {'tentativa': n})
        elif papel_atual == 'propor':
            tent[n]['proposta'] = valor['proposta']
        elif papel_atual == 'julgar':
            tent[n]['codigos'], tent[n]['veredito'] = valor['codigos'], valor['veredito']
        else:
            tent[n]['critica'] = valor['critica']
    return [t for _, t in sorted(tent.items()) if 'proposta' in t and 'veredito' in t]


def _rota(rota, papel):
    return rota.get(papel) if isinstance(rota, dict) else rota


def _entregar(c, exp_id, req, resposta, rota):
    if rota:
        refinamento.conciliar(c, exp_id, req['id'], resposta, {
            'referencia': 'laco:' + req['id'][:32], 'sha256': _sha(refinamento._json(resposta))})
    else:
        refinamento.receber(c, exp_id, req['id'], resposta)


def _critica(papeis, entrada, proposta, confirmar, tentativas, log):
    for _ in range(tentativas):
        saida = papeis['criticar'](entrada)
        try:
            ok = (isinstance(saida, dict) and isinstance(saida.get('critica'), str)
                  and isinstance(saida.get('contraexemplo'), str) and confirmar(proposta, saida['contraexemplo']))
        except Exception:
            ok = False
        if ok:
            return saida['critica']
        log['criticas_rejeitadas'] += 1
    log['criticas_descartadas'] += 1
    return AVISO


def executar(c, exp_id, papeis, *, confirmar, tentativas_critica=2, historico=False, rota=None, passos=64):
    """Roda o laço até estado final. `papeis`: propor/julgar/criticar → função(entrada) → resposta.
    A crítica devolve {'critica', 'contraexemplo'}; só `critica` entra no diário."""
    log = {'criticas_rejeitadas': 0, 'criticas_descartadas': 0, 'vereditos_reaproveitados': 0}
    for _ in range(passos):
        req = refinamento.pedir(c, exp_id)
        if 'status' in req:
            return req, log
        papel, visivel = req['papel'], dict(req['entrada'])
        if historico:
            visivel['historico'] = [{k: v for k, v in t.items() if k != 'veredito'} for t in _trilha(c, exp_id)]
        if papel == 'julgar':
            antes = {_sha(t['proposta']): {'veredito': t['veredito'], 'codigos': t['codigos']} for t in _trilha(c, exp_id)}
            repetido = antes.get(_sha(req['entrada']['proposta']))
            if repetido:
                log['vereditos_reaproveitados'] += 1
                refinamento.receber(c, exp_id, req['id'], repetido)
                continue
        r = _rota(rota, papel)
        if r and refinamento.reservar(c, exp_id, req['id'], r)['status'] == 'pendente':
            raise Pendente(req['id'])
        if papel == 'criticar':
            resposta = {'critica': _critica(papeis, visivel, req['entrada']['proposta'], confirmar, tentativas_critica, log)}
        else:
            resposta = papeis[papel](visivel)
        _entregar(c, exp_id, req, resposta, r)
    raise RuntimeError('limite de passos excedido')


def juiz_subprocesso(argv, timeout=30, memoria=2**30):
    """Juiz executável: proposta em stdin, JSON {'veredito','codigos'} em stdout. Qualquer falha vira 'infra'."""
    infra = {'veredito': 'infra', 'codigos': []}

    def limites():
        resource.setrlimit(resource.RLIMIT_AS, (memoria, memoria))
        resource.setrlimit(resource.RLIMIT_CPU, (timeout + 1, timeout + 1))

    def julgar(entrada):
        with tempfile.TemporaryDirectory() as pasta:
            try:
                p = subprocess.run(argv, input=entrada['proposta'], text=True, capture_output=True, timeout=timeout,
                                   cwd=pasta, env={'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}, preexec_fn=limites)
                if p.returncode != 0 or len(p.stdout) > 4096:
                    return infra
                d = json.loads(p.stdout)
            except (subprocess.SubprocessError, OSError, ValueError):
                return infra
        if (isinstance(d, dict) and set(d) == {'veredito', 'codigos'} and d['veredito'] in ('passou', 'reprovou')
                and isinstance(d['codigos'], list) and all(isinstance(x, str) for x in d['codigos'])):
            return d
        return infra
    return julgar


__all__ = ['executar', 'juiz_subprocesso', 'Pendente', 'AVISO']
