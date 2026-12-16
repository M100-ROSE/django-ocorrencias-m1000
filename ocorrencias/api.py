"""API JSON sem DRF: JsonResponse puro."""
from __future__ import annotations

import json
from datetime import datetime

from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from . import dominio, servicos
from .models import Categoria, Ocorrencia

SITUACAO_ROTULO = {
    dominio.SIT_RESOLVIDA: "resolvida",
    dominio.SIT_DUPLICADA: "duplicada",
    dominio.SIT_VENCIDA: "vencida",
    dominio.SIT_URGENTE: "urgente",
    dominio.SIT_NO_PRAZO: "no prazo",
}


def _erro(mensagem: str, status: int = 400, **extra) -> JsonResponse:
    corpo = {"erro": mensagem}
    corpo.update(extra)
    return JsonResponse(corpo, status=status)


def _iso(valor):
    if valor is None:
        return None
    if isinstance(valor, datetime):
        return timezone.localtime(valor).isoformat()
    return valor.isoformat()


def ocorrencia_dict(oc: Ocorrencia, agora=None) -> dict:
    agora = agora or timezone.now()
    return {
        "protocolo": oc.protocolo,
        "categoria": {"id": oc.categoria_id, "nome": oc.categoria.nome},
        "descricao": oc.descricao,
        "bairro": oc.bairro,
        "latitude": oc.latitude,
        "longitude": oc.longitude,
        "status": oc.status,
        "situacao": oc.situacao(agora),
        "criadaEm": _iso(oc.criada_em),
        "prazoSla": _iso(oc.prazo_sla),
        "resolvidaEm": _iso(oc.resolvida_em),
        "duplicadaDe": oc.duplicada_de.protocolo if oc.duplicada_de_id else None,
        "prioridade": oc.prioridade,
    }


def _corpo_json(request) -> dict:
    corpo_bruto = request.body.strip()
    if not corpo_bruto:
        return {}
    try:
        dados = json.loads(corpo_bruto.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise dominio.ErroDeDominio(f"JSON inválido: {exc}") from exc
    if not isinstance(dados, dict):
        raise dominio.ErroDeDominio("O corpo deve ser um objeto JSON.")
    return dados


def _categoria_do_corpo(dados: dict) -> Categoria:
    valor = dados.get("categoria")
    if isinstance(valor, dict):
        valor = valor.get("id") or valor.get("nome")
    if valor in (None, ""):
        raise dominio.ErroDeDominio("Campo 'categoria' é obrigatório (id ou nome).")
    try:
        if isinstance(valor, int) or str(valor).isdigit():
            return Categoria.objects.get(pk=int(valor))
        return Categoria.objects.get(nome__iexact=str(valor).strip())
    except Categoria.DoesNotExist:
        raise dominio.ErroDeDominio(f"Categoria inexistente: {valor!r}")


@require_http_methods(["GET"])
def saude(request):
    return JsonResponse(
        {
            "status": "ok",
            "servico": "ocorrencias-m1000",
            "hora": _iso(timezone.now()),
            "totalOcorrencias": Ocorrencia.objects.count(),
            "totalCategorias": Categoria.objects.count(),
        }
    )


@csrf_exempt
@require_http_methods(["GET", "POST"])
def ocorrencias(request):
    if request.method == "GET":
        qs = servicos.aplicar_filtros(
            Ocorrencia.objects.all(),
            status=request.GET.get("status") or None,
            categoria=request.GET.get("categoria") or None,
            bairro=request.GET.get("bairro") or None,
            busca=request.GET.get("busca") or None,
        )
        agora = timezone.now()
        itens = [ocorrencia_dict(oc, agora) for oc in qs[:500]]
        return JsonResponse({"total": qs.count(), "itens": itens})

    try:
        dados = _corpo_json(request)
        categoria = _categoria_do_corpo(dados)
        try:
            prioridade = dados.get("prioridade")
            if prioridade in ("", None):
                prioridade = None
            elif not isinstance(prioridade, (int, str)) or not str(prioridade).isdigit():
                raise ValueError
        except ValueError:
            raise dominio.ErroDeDominio("Prioridade deve ser inteiro de 1 a 5.")
        resultado = servicos.criar_ocorrencia(
            categoria=categoria,
            descricao=str(dados.get("descricao") or ""),
            bairro=str(dados.get("bairro") or ""),
            latitude=dados.get("latitude"),
            longitude=dados.get("longitude"),
            prioridade=int(prioridade) if prioridade is not None else None,
        )
    except dominio.ErroDeDominio as exc:
        return _erro(str(exc), 400)
    except (Categoria.DoesNotExist, ValueError, TypeError):
        return _erro("Categoria inexistente ou dados inválidos.", 400)

    corpo = ocorrencia_dict(resultado.ocorrencia)
    corpo["duplicata"] = {
        "detectada": resultado.eh_duplicata,
        "original": resultado.original.protocolo if resultado.original else None,
        "distanciaM": round(resultado.distancia_m, 1) if resultado.distancia_m is not None else None,
    }
    return JsonResponse(corpo, status=201)


@require_http_methods(["GET"])
def ocorrencia_detalhe(request, protocolo):
    oc = servicos.obter_por_protocolo(protocolo)
    if oc is None:
        return _erro(f"Ocorrência {protocolo} não encontrada.", 404)
    corpo = ocorrencia_dict(oc)
    corpo["historico"] = [
        {"de": h.de_status, "para": h.para_status, "em": _iso(h.em), "observacao": h.observacao}
        for h in oc.historico.all()
    ]
    if oc.duplicada_de:
        corpo["duplicata"] = {
            "original": oc.duplicada_de.protocolo,
            "distanciaM": round(
                dominio.haversine_km(
                    oc.latitude, oc.longitude,
                    oc.duplicada_de.latitude, oc.duplicada_de.longitude,
                )
                * 1000,
                1,
            ),
        }
    return JsonResponse(corpo)


@csrf_exempt
@require_http_methods(["POST"])
def ocorrencia_triagem(request, protocolo):
    try:
        oc = servicos.triar(protocolo)
    except LookupError:
        return _erro(f"Ocorrência {protocolo} não encontrada.", 404)
    except dominio.TransicaoInvalida as exc:
        return _erro(str(exc), 409)
    return JsonResponse(ocorrencia_dict(oc))


@csrf_exempt
@require_http_methods(["POST"])
def ocorrencia_resolver(request, protocolo):
    try:
        dados = _corpo_json(request)
        resolvida_em = None
        if dados.get("resolvidaEm"):
            try:
                resolvida_em = datetime.fromisoformat(str(dados["resolvidaEm"]).replace("Z", "+00:00"))
            except ValueError:
                raise dominio.ErroDeDominio("'resolvidaEm' deve ser ISO 8601.")
        oc = servicos.resolver(protocolo, resolvida_em=resolvida_em)
    except LookupError:
        return _erro(f"Ocorrência {protocolo} não encontrada.", 404)
    except dominio.TransicaoInvalida as exc:
        return _erro(str(exc), 409)
    except dominio.ErroDeDominio as exc:
        return _erro(str(exc), 400)
    return JsonResponse(ocorrencia_dict(oc))


@require_http_methods(["GET"])
def resumo(request):
    return JsonResponse(servicos.calcular_resumo())


@require_http_methods(["GET"])
def duplicatas(request):
    itens = [
        {
            **item,
            "criadaEm": _iso(item["criada_em"]),
        }
        for item in servicos.listar_duplicatas()
    ]
    for item in itens:
        item.pop("criada_em", None)
    return JsonResponse({"total": len(itens), "itens": itens})
