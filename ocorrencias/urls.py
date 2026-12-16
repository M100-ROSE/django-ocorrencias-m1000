from django.urls import path

from . import api, views

app_name = "ocorrencias"

urlpatterns = [
    # Web
    path("", views.home, name="home"),
    path("nova", views.nova, name="nova"),
    path("resumo", views.resumo, name="resumo"),
    path("ocorrencias/<str:protocolo>/", views.detalhe, name="detalhe"),
    # API JSON
    path("api/saude", api.saude, name="api-saude"),
    path("api/ocorrencias", api.ocorrencias, name="api-ocorrencias"),
    path("api/ocorrencias/<str:protocolo>/triagem", api.ocorrencia_triagem, name="api-triagem"),
    path("api/ocorrencias/<str:protocolo>/resolver", api.ocorrencia_resolver, name="api-resolver"),
    path("api/ocorrencias/<str:protocolo>", api.ocorrencia_detalhe, name="api-ocorrencia"),
    path("api/resumo", api.resumo, name="api-resumo"),
    path("api/duplicatas", api.duplicatas, name="api-duplicatas"),
]
