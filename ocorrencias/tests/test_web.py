from django.test import Client, TestCase
from django.urls import reverse

from ocorrencias.models import Categoria, Ocorrencia


class BaseWebTests(TestCase):
    def setUp(self):
        self.categoria = Categoria.objects.create(
            nome="Buraco", sla_dias_uteis=10, equipe_responsavel="Pavimentação"
        )
        self.lixo = Categoria.objects.create(nome="Lixo", sla_dias_uteis=2, equipe_responsavel="Limpeza")

    def dados_form(self, **extra):
        base = {
            "categoria": self.categoria.pk,
            "descricao": "Buraco na pista com risco de acidente para motos.",
            "bairro": "Centro",
            "latitude": "-27.5969",
            "longitude": "-48.5495",
            "prioridade": "3",
        }
        base.update(extra)
        return base


class HomeTests(BaseWebTests):
    def test_home_200(self):
        resp = self.client.get(reverse("ocorrencias:home"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Ocorrências")

    def test_home_lista_ocorrencia(self):
        self.client.post(reverse("ocorrencias:nova"), self.dados_form())
        oc = Ocorrencia.objects.get()
        resp = self.client.get(reverse("ocorrencias:home"))
        self.assertContains(resp, oc.protocolo)
        self.assertContains(resp, "No prazo")

    def test_home_filtro_sem_resultado(self):
        self.client.post(reverse("ocorrencias:nova"), self.dados_form())
        resp = self.client.get(reverse("ocorrencias:home"), {"bairro": "Ingleses"})
        self.assertContains(resp, "Nenhuma ocorrência")


class DetalheTests(BaseWebTests):
    def test_detalhe_404(self):
        resp = self.client.get(reverse("ocorrencias:detalhe", args=["OC-2026-9999"]))
        self.assertEqual(resp.status_code, 404)

    def test_detalhe_200(self):
        self.client.post(reverse("ocorrencias:nova"), self.dados_form())
        oc = Ocorrencia.objects.get()
        resp = self.client.get(reverse("ocorrencias:detalhe", args=[oc.protocolo]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, oc.protocolo)
        self.assertContains(resp, "Histórico de status")
        self.assertContains(resp, "Registro inicial")


class NovaTests(BaseWebTests):
    def test_get_200(self):
        resp = self.client.get(reverse("ocorrencias:nova"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Registrar ocorrência")

    def test_post_cria_e_redireciona(self):
        resp = self.client.post(reverse("ocorrencias:nova"), self.dados_form())
        self.assertEqual(resp.status_code, 302)
        oc = Ocorrencia.objects.get()
        self.assertRedirects(resp, reverse("ocorrencias:detalhe", args=[oc.protocolo]))
        self.assertIsNotNone(oc.prazo_sla)

    def test_post_invalido_nao_cria(self):
        resp = self.client.post(
            reverse("ocorrencias:nova"),
            self.dados_form(descricao="curta", latitude="200"),
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Ocorrencia.objects.count(), 0)
        self.assertContains(resp, "Latitude deve estar entre")

    def test_post_duplicata_mostra_aviso(self):
        self.client.post(reverse("ocorrencias:nova"), self.dados_form())
        resp = self.client.post(
            reverse("ocorrencias:nova"),
            self.dados_form(latitude="-27.5971", longitude="-48.5498"),
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Possível duplicata")
        self.assertEqual(Ocorrencia.objects.filter(status="duplicada").count(), 1)

    def test_csrf_protegido_sem_token(self):
        cliente = Client(enforce_csrf_checks=True)
        resp = cliente.post(reverse("ocorrencias:nova"), self.dados_form())
        self.assertEqual(resp.status_code, 403)

    def test_csrf_com_token_passa(self):
        cliente = Client(enforce_csrf_checks=True)
        pagina = cliente.get(reverse("ocorrencias:nova"))
        token = pagina.cookies["csrftoken"].value
        resp = cliente.post(
            reverse("ocorrencias:nova"),
            {**self.dados_form(), "csrfmiddlewaretoken": token},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Ocorrencia.objects.count(), 1)

    def test_home_escapa_descricao(self):
        self.client.post(
            reverse("ocorrencias:nova"),
            self.dados_form(descricao="<script>alert(1)</script> buraco grande"),
        )
        oc = Ocorrencia.objects.get()
        resp = self.client.get(reverse("ocorrencias:detalhe", args=[oc.protocolo]))
        self.assertNotContains(resp, "<script>alert(1)</script>")
        self.assertContains(resp, "&lt;script&gt;")


class ResumoWebTests(BaseWebTests):
    def test_resumo_200(self):
        self.client.post(reverse("ocorrencias:nova"), self.dados_form())
        resp = self.client.get(reverse("ocorrencias:resumo"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Duplicadas evitadas")
        self.assertContains(resp, "Por bairro")
        self.assertContains(resp, "Centro")

    def test_resumo_vazio_200(self):
        resp = self.client.get(reverse("ocorrencias:resumo"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Sem dados")
