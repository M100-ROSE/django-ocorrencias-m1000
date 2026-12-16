from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render

from . import dominio, servicos
from .forms import OcorrenciaForm
from .models import Categoria, Ocorrencia

SITUACAO_ROTULO = {
    dominio.SIT_RESOLVIDA: "Resolvida",
    dominio.SIT_DUPLICADA: "Duplicada",
    dominio.SIT_VENCIDA: "Vencida",
    dominio.SIT_URGENTE: "Urgente",
    dominio.SIT_NO_PRAZO: "No prazo",
}


def _cartoes(ocorrencias):
    return [
        {
            "obj": oc,
            "situacao": oc.situacao(),
            "situacao_rotulo": SITUACAO_ROTULO.get(oc.situacao(), oc.situacao()),
        }
        for oc in ocorrencias
    ]


def home(request):
    qs = servicos.aplicar_filtros(
        Ocorrencia.objects.all(),
        status=request.GET.get("status") or None,
        categoria=request.GET.get("categoria") or None,
        bairro=request.GET.get("bairro") or None,
        busca=request.GET.get("busca") or None,
    )
    contexto = {
        "cartoes": _cartoes(qs[:200]),
        "total": qs.count(),
        "categorias": Categoria.objects.all(),
        "bairros": (
            Ocorrencia.objects.order_by("bairro")
            .values_list("bairro", flat=True)
            .distinct()
        ),
        "status_choices": Ocorrencia.STATUS_CHOICES,
        "filtros": {
            "status": request.GET.get("status", ""),
            "categoria": request.GET.get("categoria", ""),
            "bairro": request.GET.get("bairro", ""),
            "busca": request.GET.get("busca", ""),
        },
    }
    return render(request, "ocorrencias/home.html", contexto)


def detalhe(request, protocolo):
    ocorrencia = servicos.obter_por_protocolo(protocolo)
    if ocorrencia is None:
        raise Http404("Ocorrência não encontrada")
    return render(
        request,
        "ocorrencias/detalhe.html",
        {
            "ocorrencia": ocorrencia,
            "situacao": ocorrencia.situacao(),
            "situacao_rotulo": SITUACAO_ROTULO.get(ocorrencia.situacao(), ocorrencia.situacao()),
            "historico": ocorrencia.historico.all(),
            "duplicatas": ocorrencia.duplicatas.all() if ocorrencia.status != dominio.DUPLICADA else [],
            "distancia_original": (
                round(
                    dominio.haversine_km(
                        ocorrencia.latitude,
                        ocorrencia.longitude,
                        ocorrencia.duplicada_de.latitude,
                        ocorrencia.duplicada_de.longitude,
                    )
                    * 1000,
                    1,
                )
                if ocorrencia.duplicada_de
                else None
            ),
        },
    )


def nova(request):
    if request.method == "POST":
        form = OcorrenciaForm(request.POST)
        if form.is_valid():
            try:
                resultado = servicos.criar_ocorrencia(
                    categoria=form.cleaned_data["categoria"],
                    descricao=form.cleaned_data["descricao"],
                    bairro=form.cleaned_data["bairro"],
                    latitude=form.cleaned_data["latitude"],
                    longitude=form.cleaned_data["longitude"],
                    prioridade=form.cleaned_data.get("prioridade"),
                )
            except dominio.ErroDeDominio as exc:
                form.add_error(None, str(exc))
            else:
                if resultado.eh_duplicata:
                    messages.warning(
                        request,
                        f"Possível duplicata de {resultado.original.protocolo} "
                        f"({resultado.distancia_m:.0f} m de distância). "
                        f"Registrada como {resultado.ocorrencia.protocolo} com status duplicada.",
                    )
                else:
                    messages.success(
                        request,
                        f"Ocorrência {resultado.ocorrencia.protocolo} registrada. "
                        f"Prazo SLA: {resultado.ocorrencia.prazo_sla:%d/%m/%Y}.",
                    )
                return redirect("ocorrencias:detalhe", protocolo=resultado.ocorrencia.protocolo)
    else:
        form = OcorrenciaForm()
    return render(request, "ocorrencias/nova.html", {"form": form, "categorias": Categoria.objects.all()})


def resumo(request):
    return render(request, "ocorrencias/resumo.html", {"resumo": servicos.calcular_resumo()})
