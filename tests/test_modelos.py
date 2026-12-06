import json
from io import BytesIO
from urllib.error import HTTPError

from hardlab import modelos


class _Resposta:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps({
            'candidates': [{'content': {'parts': [{'text': 'OK'}]}}],
            'usageMetadata': {'totalTokenCount': 7},
        }).encode()


def test_gemini_retries_503_com_dependencia_de_tempo_carregada(monkeypatch):
    chamadas = []

    def abrir(req, timeout):
        chamadas.append((req.full_url, timeout))
        if len(chamadas) == 1:
            raise HTTPError(req.full_url, 503, 'busy', {}, BytesIO(b'busy'))
        return _Resposta()

    assert hasattr(modelos, 'time')
    monkeypatch.setattr(modelos, '_chave_gemini', lambda: 'fixture')
    monkeypatch.setattr(modelos.urllib.request, 'urlopen', abrir)
    monkeypatch.setattr(modelos.time, 'sleep', lambda segundos: None)

    assert modelos.gemini('ping', timeout=3, tentativas=2) == ('OK', 7)
    assert len(chamadas) == 2
