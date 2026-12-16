"""Popula o banco com categorias e ocorrências de exemplo (Florianópolis)."""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from ocorrencias import dominio, servicos
from ocorrencias.models import Categoria, Ocorrencia

CATEGORIAS = [
    ("Buraco", 10, "Equipe de Pavimentação"),
    ("Iluminação", 5, "Equipe de Iluminação Pública"),
    ("Lixo", 2, "Equipe de Limpeza Urbana"),
    ("Sinalização", 7, "Equipe de Mobilidade"),
]

OCORRENCIAS = [
    # (categoria, descricao, bairro, lat, lon, dias_atras, prioridade, acao)
    ("Buraco", "Buraco profundo na faixa da direita, risco para motos.", "Centro", -27.5969, -48.5495, 12, 4, None),
    ("Buraco", "Asfalto afundado em frente ao terminal, formando poça.", "Trindade", -27.6035, -48.5210, 3, 3, None),
    ("Iluminação", "Três postes apagados na orla, trecho sem iluminação.", "Lagoa da Conceição", -27.6033, -48.4647, 4, 2, None),
    ("Lixo", "Contêiner transbordando há dois dias com mau cheiro.", "Campeche", -27.6780, -48.4830, 1, 1, None),
    ("Sinalização", "Placa de pare caída no cruzamento principal.", "Canasvieiras", -27.4260, -48.4660, 9, 3, None),
    ("Buraco", "Buraco em frente à padaria, já sinalizado por moradores.", "Ingleses", -27.4360, -48.3910, 20, 2, "resolver"),
    ("Lixo", "Descarte irregular de entulho na esquina da praça.", "Saco dos Limões", -27.6090, -48.5400, 5, 2, "triar"),
    # Propositalmente a ~30 m da primeira, mesma categoria -> duplicata detectada.
    ("Buraco", "Mesmo buraco da faixa da direita, já reportado por vizinho.", "Centro", -27.5971, -48.5498, 0, 3, None),
]

ACOES = {
    "triar": lambda oc: servicos.triar(oc.protocolo),
    "resolver": lambda oc: servicos.resolver(
        oc.protocolo,
        resolvida_em=oc.criada_em + timedelta(days=2),
    ),
}


class Command(BaseCommand):
    help = "Cria 4 categorias e 8 ocorrências de exemplo em Florianópolis."

    def add_arguments(self, parser):
        parser.add_argument(
            "--force",
            action="store_true",
            help="Apaga ocorrências e categorias existentes antes de popular.",
        )

    def handle(self, *args, **options):
        if Ocorrencia.objects.exists() or Categoria.objects.exists():
            if not options["force"]:
                self.stdout.write(
                    self.style.WARNING(
                        "Já existem dados. Use --force para limpar e repopular. Nada foi feito."
                    )
                )
                return
            Ocorrencia.objects.all().delete()
            Categoria.objects.all().delete()

        categorias = {}
        for nome, sla, equipe in CATEGORIAS:
            categorias[nome] = Categoria.objects.create(
                nome=nome, sla_dias_uteis=sla, equipe_responsavel=equipe
            )
        self.stdout.write(f"Categorias criadas: {len(categorias)}")

        agora = timezone.now()
        criadas = 0
        for nome, descricao, bairro, lat, lon, dias, prioridade, acao in OCORRENCIAS:
            resultado = servicos.criar_ocorrencia(
                categoria=categorias[nome],
                descricao=descricao,
                bairro=bairro,
                latitude=lat,
                longitude=lon,
                prioridade=prioridade,
                agora=agora - timedelta(days=dias),
            )
            oc = resultado.ocorrencia
            if acao and oc.status != dominio.DUPLICADA:
                ACOES[acao](oc)
            criadas += 1
            self.stdout.write(f"  {oc.protocolo} [{oc.status}] {nome} / {bairro}")

        self.stdout.write(self.style.SUCCESS(f"{criadas} ocorrências criadas."))
