"""Motor bibliográfico determinístico da Fase II; sem dependências de rede."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum
import hashlib
import re
import unicodedata
from typing import Callable, Iterable, Mapping


class EstadoVerificacao(str, Enum):
    VERIFICADA = "VERIFICADA"
    NAO_VERIFICADA = "NAO_VERIFICADA"
    FALHOU = "FALHOU"


@dataclass(frozen=True)
class ResultadoBusca:
    id: str
    titulo: str
    autores: tuple[str, ...]
    ano: int | None
    url: str


@dataclass(frozen=True)
class Fonte:
    id: str
    titulo: str
    autores: tuple[str, ...]
    ano: int | None
    url: str
    trecho_suporte: str
    estado: EstadoVerificacao
    data_verificacao: date | None
    hash_texto: str | None


@dataclass(frozen=True)
class Workflow:
    id: str
    titulo: str
    entradas: tuple[str, ...]
    etapas: tuple[str, ...]
    checagens: tuple[str, ...]
    saidas: tuple[str, ...]
    trecho_suporte: str
    verdade_exata_viavel: float
    identificabilidade: float
    ponto_decisao: float
    custo_oracle: float
    risco_injustica: float
    novidade: float
    familias: tuple[str, ...] = ()


@dataclass(frozen=True)
class Oportunidade:
    id: str
    workflow: Workflow
    fonte: Fonte
    pontuacao: float
    componentes: Mapping[str, float]
    justificativa: str
    duplicada: bool
    elegivel: bool


@dataclass(frozen=True)
class ResultadoPipeline:
    oportunidades: tuple[Oportunidade, ...]
    padroes_recorrentes: Mapping[str, int]


# Pesos declarados: contribuições pontuadas em escala 0–100, total 100.
PESOS: Mapping[str, float] = {
    "verdade_exata_viavel": 25.0,
    "identificabilidade": 20.0,
    "ponto_decisao": 20.0,
    "custo_oracle": 15.0,
    "risco_injustica": 10.0,
    "novidade": 10.0,
}


def _unitario(valor: float, campo: str) -> float:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not 0 <= valor <= 1:
        raise ValueError(f"{campo} deve estar em [0, 1]")
    return float(valor)


def normalizar_trecho(texto: str) -> str:
    """Normaliza determinística e conservadoramente para comparação de citação."""
    texto = unicodedata.normalize("NFKD", texto.casefold())
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", texto))


def verificar_trecho(texto_lido: str, trecho: str) -> bool:
    alvo = normalizar_trecho(trecho)
    corpo = normalizar_trecho(texto_lido)
    return bool(alvo) and f" {alvo} " in f" {corpo} "


def _fonte(resultado: ResultadoBusca, texto: str, trecho: str,
           resolver_id: Callable[[ResultadoBusca], bool], data_verificacao: date) -> Fonte:
    data_hash = hashlib.sha256(texto.encode("utf-8")).hexdigest()
    tem_trecho = verificar_trecho(texto, trecho)
    try:
        id_resolvido = bool(resolver_id(resultado))
    except Exception:
        id_resolvido = False
    estado = (EstadoVerificacao.VERIFICADA if tem_trecho and id_resolvido else
              EstadoVerificacao.FALHOU if tem_trecho and not id_resolvido else
              EstadoVerificacao.NAO_VERIFICADA)
    return Fonte(resultado.id, resultado.titulo, resultado.autores, resultado.ano,
                 resultado.url, trecho, estado, data_verificacao, data_hash)


def pontuar(workflow: Workflow) -> tuple[float, dict[str, float]]:
    exato = _unitario(workflow.verdade_exata_viavel, "verdade_exata_viavel")
    ident = _unitario(workflow.identificabilidade, "identificabilidade")
    decisao = _unitario(workflow.ponto_decisao, "ponto_decisao")
    custo = _unitario(workflow.custo_oracle, "custo_oracle")
    injustica = _unitario(workflow.risco_injustica, "risco_injustica")
    novidade = _unitario(workflow.novidade, "novidade")
    valores = (exato, ident, decisao, 1 - custo, 1 - injustica, novidade)
    chaves = tuple(PESOS)
    componentes = {k: PESOS[k] * v for k, v in zip(chaves, valores)}
    return round(sum(componentes.values()), 6), componentes


def executar_pipeline(
    tema: str,
    buscador: Callable[[str], Iterable[ResultadoBusca]],
    leitor: Callable[[ResultadoBusca], str],
    verificador_id: Callable[[ResultadoBusca], bool],
    extrator: Callable[[Fonte, str], Iterable[Workflow]],
    *, familias_existentes: Iterable[str] = (), limiar_nao_verificada: float = 50.0,
    data_verificacao: Callable[[], date] = date.today,
) -> ResultadoPipeline:
    """Executa busca→leitura/verificação→workflows→padrões→ranking, por injeção."""
    if not 0 <= limiar_nao_verificada <= 100:
        raise ValueError("limiar_nao_verificada deve estar em [0, 100]")
    existentes = set(familias_existentes)
    oportunidades: list[Oportunidade] = []
    frequencias: dict[str, int] = {}
    for resultado in buscador(tema):
        texto = leitor(resultado)
        if not isinstance(texto, str):
            raise TypeError("leitor deve retornar texto str")
        # Extrai primeiro para obter o trecho que servirá à verificação de evidência.
        provisoria = Fonte(resultado.id, resultado.titulo, resultado.autores, resultado.ano,
                           resultado.url, "", EstadoVerificacao.NAO_VERIFICADA, None,
                           hashlib.sha256(texto.encode("utf-8")).hexdigest())
        workflows = tuple(extrator(provisoria, texto))
        for workflow in workflows:
            fonte = _fonte(resultado, texto, workflow.trecho_suporte, verificador_id,
                           data_verificacao())
            score, componentes = pontuar(workflow)
            duplicada = bool(set(workflow.familias) & existentes)
            if fonte.estado != EstadoVerificacao.VERIFICADA:
                score = min(score, max(0.0, limiar_nao_verificada - 0.000001))
            justificativas = [f"pontuação {score:.2f}/100; componentes: " + ", ".join(
                f"{k}={v:.2f}" for k, v in componentes.items())]
            if fonte.estado != EstadoVerificacao.VERIFICADA:
                justificativas.append(f"fonte {fonte.estado.value}: abaixo do limiar de citação verificada")
            if duplicada:
                justificativas.append("família já existente no HardLab")
            elegivel = fonte.estado == EstadoVerificacao.VERIFICADA and not duplicada
            oportunidades.append(Oportunidade(workflow.id, workflow, fonte, score,
                                                componentes, "; ".join(justificativas),
                                                duplicada, elegivel))
            for familia in workflow.familias:
                frequencias[familia] = frequencias.get(familia, 0) + 1
    oportunidades.sort(key=lambda o: (-o.pontuacao, o.id, o.fonte.id))
    padroes = {f: n for f, n in sorted(frequencias.items()) if n > 1}
    return ResultadoPipeline(tuple(oportunidades), padroes)


def buscar_web(tema: str, funcao_web_search: Callable[[str], Iterable[Mapping]]) -> list[ResultadoBusca]:
    """Adaptador opcional: transforma saída do chamador, sem fazer rede/importá-la."""
    return [ResultadoBusca(
        id=item["id"], titulo=item["titulo"], autores=tuple(item.get("autores", ())),
        ano=item.get("ano"), url=item["url"],
    ) for item in funcao_web_search(tema)]
