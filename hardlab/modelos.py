"""Adaptadores de modelo por linha de comando (um processo por chamada). Não há credencial aqui: usa a sessão já logada."""
import json
import os
import re
import urllib.request
import subprocess
import time
import tempfile


def codex(prompt, timeout=900, modelo=None):
    """Roda `codex exec` efêmero, somente leitura, em diretório temporário. Devolve (texto final, tokens usados)."""
    with tempfile.TemporaryDirectory() as pasta:
        saida = Path(pasta) / 'ultima.txt'
        cmd = ['codex', 'exec', '--ephemeral', '--skip-git-repo-check', '-s', 'read-only', '-C', pasta,
               '--output-last-message', str(saida)]
        if modelo:
            cmd += ['-m', modelo]
        p = subprocess.run(cmd + ['-'], input=prompt, text=True, capture_output=True, timeout=timeout)
        texto = saida.read_text() if saida.exists() else ''
    m = re.findall(r'tokens used\s*\n\s*([\d,]+)', p.stdout + p.stderr)
    tokens = int(m[-1].replace(',', '')) if m else None
    if p.returncode != 0 or not texto.strip():
        raise RuntimeError(f'codex falhou (rc={p.returncode}): {(p.stderr or p.stdout)[-300:]}')
    return texto, tokens


def bloco(texto, rotulo):
    """Primeiro bloco cercado ```rotulo ... ```; None se ausente."""
    m = re.search(r'```' + re.escape(rotulo) + r'[ \t]*\n(.*?)```', texto, re.S)
    return m.group(1).strip('\n') if m else None


CUSTOS = []  # custo em USD de cada chamada de `claude` nesta execução


def claude(prompt, timeout=900, modelo=None):
    """Roda `claude -p` sem ferramentas, hooks, MCP nem CLAUDE.md (sem isso cada chamada gasta ~160 mil tokens), uma volta. Devolve (texto, tokens de entrada+saída+cache criado)."""
    with tempfile.TemporaryDirectory() as pasta:
        cmd = ['claude', '-p', '--output-format', 'json', '--max-turns', '1', '--tools', '', '--setting-sources', '',
               '--strict-mcp-config', '--disable-slash-commands', '--system-prompt', 'You are a precise assistant.']
        if modelo:
            cmd += ['--model', modelo]
        p = subprocess.run(cmd, input=prompt, text=True, capture_output=True, timeout=timeout, cwd=pasta)
    try:
        d = json.loads(p.stdout)
    except ValueError:
        raise RuntimeError(f'claude falhou (rc={p.returncode}): {(p.stderr or p.stdout)[-300:]}')
    if d.get('is_error') or not str(d.get('result', '')).strip():
        raise RuntimeError(f"claude falhou: {str(d.get('result'))[:300]}")
    u = d.get('usage', {})
    CUSTOS.append(float(d.get('total_cost_usd') or 0))
    return d['result'], sum(int(u.get(k) or 0) for k in ('input_tokens', 'output_tokens', 'cache_creation_input_tokens'))


def _chave_gemini():
    k = os.environ.get('GEMINI_API_KEY')
    if k:
        return k.strip()
    raise RuntimeError('configure GEMINI_API_KEY no ambiente')


def gemini(prompt, timeout=600, modelo='gemini-3.5-flash', tentativas=4):
    """Chamada REST direta à API Gemini (a chave nunca é impressa). Devolve (texto, tokens totais)."""
    url = f'https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent'
    corpo = json.dumps({'contents': [{'parts': [{'text': prompt}]}]}).encode()
    req = urllib.request.Request(url, corpo, {'x-goog-api-key': _chave_gemini(), 'Content-Type': 'application/json'})
    for n in range(tentativas):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                d = json.load(r)
            break
        except urllib.error.HTTPError as e:
            if e.code == 503 and n + 1 < tentativas:  # alta demanda: tenta de novo com espera
                time.sleep(5 * (n + 1))
                continue
            raise RuntimeError(f'gemini HTTP {e.code}: {e.read().decode()[:200]}') from None
    try:
        texto = ''.join(p.get('text', '') for p in d['candidates'][0]['content']['parts'])
    except (KeyError, IndexError):
        raise RuntimeError(f'gemini sem resposta: {str(d)[:200]}') from None
    if not texto.strip():
        raise RuntimeError('gemini devolveu texto vazio')
    return texto, int(d.get('usageMetadata', {}).get('totalTokenCount') or 0)
