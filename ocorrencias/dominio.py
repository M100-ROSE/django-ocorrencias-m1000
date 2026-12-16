"""Regras puras da zeladoria urbana.

Este módulo NÃO importa Django: recebe objetos simples (dataclasses, dicts ou
instâncias de model via duck typing) e pode ser testado sem banco e sem HTTP.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Iterable

RAIO_TERRA_KM = 6371.0

# Status possíveis
ABERTA = "aberta"
EM_ANALISE = "em_analise"
RESOLVIDA = "resolvida"
DUPLICADA = "duplicada"

STATUS_VALIDOS = (ABERTA, EM_ANALISE, RESOLVIDA, DUPLICADA)
STATUS_FINAIS = (RESOLVIDA, DUPLICADA)

# Situações derivadas (calculadas, não persistidas)
SIT_RESOLVIDA = "resolvida"
SIT_DUPLICADA = "duplicada"
SIT_VENCIDA = "vencida"
SIT_URGENTE = "urgente"
SIT_NO_PRAZO = "no prazo"

# Transições permitidas: de -> conjunto de destinos.
# "duplicada" só pode ser alcançada pelo fluxo de deduplicação (ver serviços).
TRANSICOES: dict[str, frozenset[str]] = {
    ABERTA: frozenset({EM_ANALISE, RESOLVIDA, DUPLICADA}),
    EM_ANALISE: frozenset({RESOLVIDA, DUPLICADA}),
    RESOLVIDA: frozenset(),
    DUPLICADA: frozenset(),
}

# Transições que o triador pode pedir manualmente (dedupe é separado).
TRANSICOES_MANUAIS: dict[str, frozenset[str]] = {
    ABERTA: frozenset({EM_ANALISE, RESOLVIDA}),
    EM_ANALISE: frozenset({RESOLVIDA}),
    RESOLVIDA: frozenset(),
    DUPLICADA: frozenset(),
}


class ErroDeDominio(ValueError):
    """Violação de regra de negócio (mapeada para HTTP 400/409 na API)."""


class TransicaoInvalida(ErroDeDominio):
    """Transição de status não permitida (HTTP 409)."""


class DuplicataDetectada(ErroDeDominio):
    """Tentativa de operar sobre ocorrência que é duplicata (HTTP 409)."""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _campo(obj: Any, nome: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(nome)
    return getattr(obj, nome, None)


def _para_data(valor: date | datetime) -> date:
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    raise TypeError(f"Esperado date/datetime, recebido {type(valor)!r}")


def _feriados_normalizados(feriados: Iterable[Any] | None) -> set[date]:
    """Aceita 'YYYY-MM-DD', date ou datetime."""
    resultado: set[date] = set()
    for f in feriados or ():
        if isinstance(f, str):
            resultado.add(date.fromisoformat(f.strip()))
        elif isinstance(f, datetime):
            resultado.add(f.date())
        elif isinstance(f, date):
            resultado.add(f)
        else:
            raise TypeError(f"Feriado inválido: {f!r}")
    return resultado


def _dia_util(d: date, feriados: set[date]) -> bool:
    return d.weekday() < 5 and d not in feriados


# ---------------------------------------------------------------------------
# Distância
# ---------------------------------------------------------------------------

def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distância em km entre dois pontos (fórmula de Haversine, raio 6371 km)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(dlambda / 2) ** 2
    )
    a = min(1.0, max(0.0, a))  # proteção contra erro de ponto flutuante
    return 2 * RAIO_TERRA_KM * math.asin(math.sqrt(a))


# ---------------------------------------------------------------------------
# Deduplicação por proximidade
# ---------------------------------------------------------------------------

def encontrar_duplicata(nova: Any, existentes: Iterable[Any], raio_m: float = 300.0):
    """Procura ocorrência aberta da mesma categoria dentro de `raio_m`.

    `nova` e `existentes` podem ser objetos (model, dataclass) ou dicts com:
        id, categoria_id, latitude, longitude, status

    Regras:
      * mesma categoria;
      * original não finalizada (status fora de resolvida/duplicada) — uma
        duplicata nunca vira origem de outra duplicata (evita encadeamento);
      * distância <= raio_m;
      * vence a mais próxima; empate pelo menor id (mais antiga).

    Retorna (original, distancia_m) ou (None, None).
    """
    cat_nova = _campo(nova, "categoria_id")
    lat_nova = _campo(nova, "latitude")
    lon_nova = _campo(nova, "longitude")
    if lat_nova is None or lon_nova is None:
        return None, None

    melhor = None
    melhor_dist_m = None
    for ex in existentes:
        if _campo(ex, "categoria_id") != cat_nova:
            continue
        if _campo(ex, "status") in STATUS_FINAIS:
            continue
        lat_ex = _campo(ex, "latitude")
        lon_ex = _campo(ex, "longitude")
        if lat_ex is None or lon_ex is None:
            continue
        dist_m = haversine_km(lat_nova, lon_nova, lat_ex, lon_ex) * 1000.0
        if dist_m > raio_m:
            continue
        if melhor is None:
            melhor, melhor_dist_m = ex, dist_m
            continue
        # Empate com tolerância sub-milimétrica para não depender de ruído de float.
        if dist_m < melhor_dist_m - 1e-6:
            melhor, melhor_dist_m = ex, dist_m
        elif abs(dist_m - melhor_dist_m) <= 1e-6:
            id_ex, id_melhor = _campo(ex, "id"), _campo(melhor, "id")
            if id_ex is not None and (id_melhor is None or id_ex < id_melhor):
                melhor, melhor_dist_m = ex, dist_m
    if melhor is None:
        return None, None
    return melhor, melhor_dist_m


# ---------------------------------------------------------------------------
# SLA em dias úteis
# ---------------------------------------------------------------------------

def prazo_sla(criada_em: date | datetime, sla_dias_uteis: int, feriados: Iterable[Any] = ()) -> date:
    """Soma `sla_dias_uteis` dias úteis (seg–sex, pulando feriados) a `criada_em`.

    O dia da criação não conta: o prazo é o N-ésimo dia útil seguinte.
    Ex.: criada numa sexta com SLA 1 -> segunda; se segunda for feriado -> terça.
    """
    if sla_dias_uteis is None or int(sla_dias_uteis) < 0:
        raise ErroDeDominio("SLA em dias úteis deve ser >= 0")
    feriados_set = _feriados_normalizados(feriados)
    atual = _para_data(criada_em)
    restantes = int(sla_dias_uteis)
    while restantes > 0:
        atual = atual + timedelta(days=1)
        if _dia_util(atual, feriados_set):
            restantes -= 1
    return atual


def dias_uteis_entre(inicio: date | datetime, fim: date | datetime, feriados: Iterable[Any] = ()) -> int:
    """Quantidade de dias úteis estritamente após `inicio` até `fim` (inclusive).

    Se fim <= inicio, retorna 0.
    """
    feriados_set = _feriados_normalizados(feriados)
    a = _para_data(inicio)
    b = _para_data(fim)
    if b <= a:
        return 0
    total = 0
    atual = a
    while atual < b:
        atual = atual + timedelta(days=1)
        if _dia_util(atual, feriados_set):
            total += 1
    return total


# ---------------------------------------------------------------------------
# Situação derivada
# ---------------------------------------------------------------------------

def situacao(ocorrencia: Any, agora: datetime | date, feriados: Iterable[Any] = (), dias_urgente: int = 2) -> str:
    """Situação exibida ao usuário, derivada de status + prazo.

    Ordem de precedência:
      1. status "resolvida"  -> "resolvida"
      2. status "duplicada"  -> "duplicada"
      3. hoje > prazo        -> "vencida"
      4. <= `dias_urgente` dias úteis até o prazo -> "urgente"
      5. caso contrário      -> "no prazo"
    """
    status = _campo(ocorrencia, "status")
    if status == RESOLVIDA:
        return SIT_RESOLVIDA
    if status == DUPLICADA:
        return SIT_DUPLICADA

    hoje = _para_data(agora)
    prazo = _campo(ocorrencia, "prazo_sla")
    if prazo is None:
        return SIT_NO_PRAZO
    prazo = _para_data(prazo)

    if hoje > prazo:
        return SIT_VENCIDA
    restantes = dias_uteis_entre(hoje, prazo, feriados)
    if restantes <= dias_urgente:
        return SIT_URGENTE
    return SIT_NO_PRAZO


# ---------------------------------------------------------------------------
# Transições de status
# ---------------------------------------------------------------------------

def pode_transicionar(de: str, para: str, *, via_dedupe: bool = False) -> bool:
    if de not in TRANSICOES:
        return False
    if para == DUPLICADA:
        return via_dedupe and de not in STATUS_FINAIS
    return para in TRANSICOES_MANUAIS.get(de, frozenset())


def validar_transicao(de: str, para: str, *, via_dedupe: bool = False) -> None:
    """Levanta TransicaoInvalida (409) quando a transição não é permitida."""
    if de == para:
        raise TransicaoInvalida(f"Ocorrência já está com status '{de}'.")
    if para not in STATUS_VALIDOS:
        raise TransicaoInvalida(f"Status de destino desconhecido: '{para}'.")
    if de in STATUS_FINAIS:
        raise TransicaoInvalida(f"Ocorrência em status final '{de}' não pode mudar para '{para}'.")
    if para == DUPLICADA and not via_dedupe:
        raise TransicaoInvalida("Status 'duplicada' só é atribuído pelo fluxo de deduplicação.")
    if not pode_transicionar(de, para, via_dedupe=via_dedupe):
        raise TransicaoInvalida(f"Transição não permitida: {de} -> {para}.")


# ---------------------------------------------------------------------------
# Estrutura auxiliar para testes puros
# ---------------------------------------------------------------------------

@dataclass
class OcorrenciaSimples:
    """Representação leve de ocorrência para testes de regras puras."""
    id: int
    categoria_id: int
    latitude: float
    longitude: float
    status: str = ABERTA
    prazo_sla: date | None = None
    prioridade: int | None = None
