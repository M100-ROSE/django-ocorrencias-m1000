from django.db import models
from django.utils import timezone

from . import dominio


class Categoria(models.Model):
    nome = models.CharField(max_length=80, unique=True)
    sla_dias_uteis = models.PositiveSmallIntegerField(default=5)
    equipe_responsavel = models.CharField(max_length=80, blank=True)

    class Meta:
        ordering = ["nome"]
        verbose_name = "categoria"
        verbose_name_plural = "categorias"

    def __str__(self) -> str:
        return self.nome


class Ocorrencia(models.Model):
    STATUS_ABERTA = dominio.ABERTA
    STATUS_EM_ANALISE = dominio.EM_ANALISE
    STATUS_RESOLVIDA = dominio.RESOLVIDA
    STATUS_DUPLICADA = dominio.DUPLICADA

    STATUS_CHOICES = [
        (dominio.ABERTA, "Aberta"),
        (dominio.EM_ANALISE, "Em análise"),
        (dominio.RESOLVIDA, "Resolvida"),
        (dominio.DUPLICADA, "Duplicada"),
    ]

    protocolo = models.CharField(max_length=20, unique=True, editable=False)
    categoria = models.ForeignKey(Categoria, on_delete=models.PROTECT, related_name="ocorrencias")
    descricao = models.TextField()
    bairro = models.CharField(max_length=80, db_index=True)
    latitude = models.FloatField()
    longitude = models.FloatField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=dominio.ABERTA, db_index=True)
    criada_em = models.DateTimeField(default=timezone.now, db_index=True)
    prazo_sla = models.DateField(null=True, blank=True)
    resolvida_em = models.DateTimeField(null=True, blank=True)
    duplicada_de = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="duplicatas",
    )
    prioridade = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["-criada_em", "-id"]
        verbose_name = "ocorrência"
        verbose_name_plural = "ocorrências"
        indexes = [
            models.Index(fields=["categoria", "status"]),
        ]

    def __str__(self) -> str:
        return f"{self.protocolo} — {self.categoria} ({self.bairro})"

    # -- helpers de apresentação -------------------------------------------
    def situacao(self, agora=None) -> str:
        return dominio.situacao(self, agora or timezone.now())

    @property
    def situacao_atual(self) -> str:
        return self.situacao()

    @property
    def tem_duplicata_origem(self) -> bool:
        return self.duplicada_de_id is not None

    @property
    def prazo_em_dias(self) -> int | None:
        if not self.prazo_sla:
            return None
        return (self.prazo_sla - timezone.localdate()).days


class HistoricoStatus(models.Model):
    ocorrencia = models.ForeignKey(Ocorrencia, on_delete=models.CASCADE, related_name="historico")
    de_status = models.CharField(max_length=20, blank=True)
    para_status = models.CharField(max_length=20)
    em = models.DateTimeField(default=timezone.now)
    observacao = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["em", "id"]
        verbose_name = "histórico de status"
        verbose_name_plural = "históricos de status"

    def __str__(self) -> str:
        return f"{self.ocorrencia_id}: {self.de_status or '—'} -> {self.para_status}"
