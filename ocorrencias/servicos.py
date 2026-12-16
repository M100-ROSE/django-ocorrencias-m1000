"""Serviços de aplicação: orquestram domínio puro + persistência."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Count
from django.utils import timezone

from . import dominio
from .models import Categoria, HistoricoStatus, Ocorrencia

PROTOCOLO_MAX_TENTATIVAS = 5


def feriados_configurados() -> tuple[str, ...]:
    return tuple(getattr(settings, "FERIADOS", ()) or ())


def raio_duplicata_m() -> int:
    return int(getattr(settings, "RAIO_DUPLICATA_M", 300))


def _agora_local(agora: datetime | None = None) -> datetime:
    agora = agora or timezone.now()
    if timezone.is_naive(agora):
        agora = timezone.make_aware(agora, timezone.get_current_timezone())
    return timezone.localtime(agora)


def proximo_protocolo(ano: int) -> str:
    prefixo = f"OC-{ano}-"
    ultima = (
        Ocorrencia.objects.filter(protocolo__startswith=prefixo)
        .order_by("-protocolo")
        .values_list("protocolo", flat=True)
        .first()
    )
    sequencial = 1
    if ultima:
        try:
            sequencial = int(ultima.rsplit("-", 1)[1]) + 1
        except (IndexError, ValueError):
            sequencial = Ocorrencia.objects.filter(protocolo__startswith=prefixo).count() + 1
    return f"{prefixo}{sequencial:04d}"


@dataclass
class ResultadoCriacao:
    ocorrencia: Ocorrencia
    original: Ocorrencia | None = None
    distancia_m: float | None = None

    @property
    def eh_duplicata(self) -> bool:
        return self.original is not None


def _validar_entrada(categoria: Categoria, descricao: str, bairro: str, latitude: float, longitude: float) -> None:
    if not isinstance(categoria, Categoria) or categoria.pk is None:
        raise dominio.ErroDeDominio("Categoria inválida ou inexistente.")
    if not descricao or len(descricao.strip()) < 10:
        raise dominio.ErroDeDominio("Descrição deve ter ao menos 10 caracteres.")
    if len(descricao) > 2000:
        raise dominio.ErroDeDominio("Descrição deve ter no máximo 2000 caracteres.")
    if not bairro or not bairro.strip():
        raise dominio.ErroDeDominio("Bairro é obrigatório.")
    try:
        latitude = float(latitude)
        longitude = float(longitude)
    except (TypeError, ValueError):
        raise dominio.ErroDeDominio("Latitude e longitude devem ser numéricas.")
    if not -90 <= latitude <= 90:
        raise dominio.ErroDeDominio("Latitude deve estar entre -90 e 90.")
    if not -180 <= longitude <= 180:
        raise dominio.ErroDeDominio("Longitude deve estar entre -180 e 180.")


def _registrar_historico(ocorrencia: Ocorrencia, de: str, para: str, *, em=None, observacao: str = "") -> None:
    HistoricoStatus.objects.create(
        ocorrencia=ocorrencia,
        de_status=de,
        para_status=para,
        em=em or timezone.now(),
        observacao=observacao,
    )


def criar_ocorrencia(
    *,
    categoria: Categoria,
    descricao: str,
    bairro: str,
    latitude: float,
    longitude: float,
    prioridade: int | None = None,
    agora: datetime | None = None,
    feriados=None,
    raio_m: float | None = None,
) -> ResultadoCriacao:
    """Cria ocorrência aplicando SLA e deduplicação por proximidade.

    Decisão de produto: se houver duplicata, a nova NÃO vira trabalho novo —
    é gravada com status "duplicada" e `duplicada_de` apontando para a original.
    O SLA é calculado mesmo assim (registro histórico do prazo nominal).
    """
    _validar_entrada(categoria, descricao, bairro, latitude, longitude)
    if prioridade is not None and not 1 <= int(prioridade) <= 5:
        raise dominio.ErroDeDominio("Prioridade deve estar entre 1 e 5.")

    agora_local = _agora_local(agora)
    feriados = feriados if feriados is not None else feriados_configurados()
    raio = raio_m if raio_m is not None else raio_duplicata_m()

    prazo = dominio.prazo_sla(agora_local, categoria.sla_dias_uteis, feriados)

    existentes = list(
        Ocorrencia.objects.filter(
            categoria=categoria,
            status__in=[dominio.ABERTA, dominio.EM_ANALISE],
        ).only("id", "categoria_id", "latitude", "longitude", "status")
    )

    candidatos = [
        {
            "id": ex.id,
            "categoria_id": ex.categoria_id,
            "latitude": ex.latitude,
            "longitude": ex.longitude,
            "status": ex.status,
        }
        for ex in existentes
    ]
    original_simples, distancia_m = dominio.encontrar_duplicata(
        {
            "id": None,
            "categoria_id": categoria.pk,
            "latitude": float(latitude),
            "longitude": float(longitude),
            "status": dominio.ABERTA,
        },
        candidatos,
        raio_m=raio,
    )

    original = Ocorrencia.objects.get(pk=original_simples["id"]) if original_simples else None
    status_inicial = dominio.DUPLICADA if original else dominio.ABERTA

    ultima_erro = None
    for _ in range(PROTOCOLO_MAX_TENTATIVAS):
        protocolo = proximo_protocolo(agora_local.year)
        try:
            with transaction.atomic():
                ocorrencia = Ocorrencia.objects.create(
                    protocolo=protocolo,
                    categoria=categoria,
                    descricao=descricao.strip(),
                    bairro=bairro.strip(),
                    latitude=float(latitude),
                    longitude=float(longitude),
                    status=status_inicial,
                    criada_em=agora_local,
                    prazo_sla=prazo,
                    duplicada_de=original,
                    prioridade=int(prioridade) if prioridade is not None else None,
                )
                _registrar_historico(
                    ocorrencia,
                    "",
                    status_inicial,
                    em=agora_local,
                    observacao=(
                        f"Duplicata de {original.protocolo}"
                        if original
                        else "Registro inicial"
                    ),
                )
            return ResultadoCriacao(ocorrencia=ocorrencia, original=original, distancia_m=distancia_m)
        except IntegrityError as exc:  # colisão de protocolo (concorrência)
            ultima_erro = exc
            continue
    raise dominio.ErroDeDominio(f"Não foi possível gerar protocolo único: {ultima_erro}")


def obter_por_protocolo(protocolo: str) -> Ocorrencia | None:
    return Ocorrencia.objects.select_related("categoria", "duplicada_de").filter(
        protocolo__iexact=protocolo
    ).first()


def triar(protocolo: str, *, agora: datetime | None = None) -> Ocorrencia:
    """aberta -> em_analise. 409 quando inválido."""
    ocorrencia = obter_por_protocolo(protocolo)
    if ocorrencia is None:
        raise LookupError(protocolo)
    dominio.validar_transicao(ocorrencia.status, dominio.EM_ANALISE)
    agora_local = _agora_local(agora)
    with transaction.atomic():
        anterior = ocorrencia.status
        ocorrencia.status = dominio.EM_ANALISE
        ocorrencia.save(update_fields=["status"])
        _registrar_historico(ocorrencia, anterior, dominio.EM_ANALISE, em=agora_local, observacao="Triagem aceita")
    return ocorrencia


def resolver(protocolo: str, *, resolvida_em: datetime | None = None, agora: datetime | None = None) -> Ocorrencia:
    """aberta|em_analise -> resolvida. Exige resolvida_em. 409 se final."""
    ocorrencia = obter_por_protocolo(protocolo)
    if ocorrencia is None:
        raise LookupError(protocolo)
    dominio.validar_transicao(ocorrencia.status, dominio.RESOLVIDA)

    agora_local = _agora_local(agora)
    quando = _agora_local(resolvida_em) if resolvida_em else agora_local
    if quando > agora_local:
        raise dominio.ErroDeDominio("Data de resolução não pode ser futura.")
    if quando < timezone.localtime(ocorrencia.criada_em):
        raise dominio.ErroDeDominio("Data de resolução não pode ser anterior à criação.")

    with transaction.atomic():
        anterior = ocorrencia.status
        ocorrencia.status = dominio.RESOLVIDA
        ocorrencia.resolvida_em = quando
        ocorrencia.save(update_fields=["status", "resolvida_em"])
        _registrar_historico(ocorrencia, anterior, dominio.RESOLVIDA, em=agora_local, observacao="Resolução registrada")
    return ocorrencia


def aplicar_filtros(qs, *, status=None, categoria=None, bairro=None, busca=None):
    if status:
        qs = qs.filter(status=status)
    if categoria:
        if str(categoria).isdigit():
            qs = qs.filter(categoria_id=int(categoria))
        else:
            qs = qs.filter(categoria__nome__iexact=categoria)
    if bairro:
        qs = qs.filter(bairro__iexact=bairro.strip())
    if busca:
        busca = busca.strip()
        if busca:
            qs = qs.filter(descricao__icontains=busca) | qs.filter(protocolo__icontains=busca) | qs.filter(bairro__icontains=busca)
    return qs.select_related("categoria", "duplicada_de")


def calcular_resumo(agora: datetime | None = None) -> dict:
    agora_local = _agora_local(agora)
    hoje = agora_local.date()

    por_status = {linha["status"]: linha["total"] for linha in Ocorrencia.objects.values("status").annotate(total=Count("id"))}
    por_categoria = list(
        Ocorrencia.objects.values("categoria__id", "categoria__nome")
        .annotate(total=Count("id"))
        .order_by("-total", "categoria__nome")
    )
    por_bairro = list(
        Ocorrencia.objects.values("bairro")
        .annotate(total=Count("id"))
        .order_by("-total", "bairro")
    )

    vencidas = Ocorrencia.objects.filter(
        status__in=[dominio.ABERTA, dominio.EM_ANALISE],
        prazo_sla__lt=hoje,
    ).count()
    duplicadas_evitadas = Ocorrencia.objects.filter(status=dominio.DUPLICADA).count()

    resolvidas = Ocorrencia.objects.filter(
        status=dominio.RESOLVIDA,
        resolvida_em__isnull=False,
    ).only("criada_em", "resolvida_em")
    dias_totais = 0.0
    n = 0
    for oc in resolvidas:
        dias_totais += max(0.0, (oc.resolvida_em - oc.criada_em).total_seconds() / 86400.0)
        n += 1
    tempo_medio = round(dias_totais / n, 2) if n else None

    return {
        "total": Ocorrencia.objects.count(),
        "por_status": por_status,
        "por_categoria": [
            {"categoria": linha["categoria__nome"], "total": linha["total"]} for linha in por_categoria
        ],
        "por_bairro": [{"bairro": linha["bairro"], "total": linha["total"]} for linha in por_bairro],
        "vencidas": vencidas,
        "duplicadas_evitadas": duplicadas_evitadas,
        "resolvidas": n,
        "tempo_medio_resolucao_dias": tempo_medio,
    }


def listar_duplicatas() -> list[dict]:
    duplicadas = (
        Ocorrencia.objects.filter(status=dominio.DUPLICADA, duplicada_de__isnull=False)
        .select_related("categoria", "duplicada_de")
        .order_by("-criada_em")
    )
    resultado = []
    for oc in duplicadas:
        distancia = dominio.haversine_km(
            oc.latitude, oc.longitude,
            oc.duplicada_de.latitude, oc.duplicada_de.longitude,
        ) * 1000.0
        resultado.append(
            {
                "protocolo": oc.protocolo,
                "original": oc.duplicada_de.protocolo,
                "categoria": oc.categoria.nome,
                "bairro": oc.bairro,
                "distancia_m": round(distancia, 1),
                "criada_em": oc.criada_em,
            }
        )
    return resultado
