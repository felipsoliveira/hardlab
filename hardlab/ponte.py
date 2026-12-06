"""Carrega integrações opcionais apenas quando solicitadas."""
import importlib.util
import os
from pathlib import Path


class _Avaliador:
    ATOM = "{http://www.w3.org/2005/Atom}"

    def __init__(self):
        self._module = None

    def __getattr__(self, name):
        if self._module is None:
            folder = os.environ.get("HARDLAB_AVALIADOR")
            if not folder:
                raise RuntimeError("Esta função requer avaliador.py externo; configure HARDLAB_AVALIADOR.")
            path = Path(folder).expanduser().resolve() / "avaliador.py"
            if not path.is_file():
                raise RuntimeError("Nenhum avaliador.py no diretório HARDLAB_AVALIADOR.")
            spec = importlib.util.spec_from_file_location("hardlab_external_avaliador", path)
            if spec is None or spec.loader is None:
                raise RuntimeError("Não foi possível carregar o avaliador externo.")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            self._module = module
        return getattr(self._module, name)


av = _Avaliador()
