import json
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from ocorrencias import dominio
from ocorrencias.models import Categoria, Ocorrencia

API = "/api"


def corpo(payload) -> str:
    return json.dumps(payload)


class BaseApiTests(TestCase):
    def setUp(self):
        self.categoria = Categoria.objects.create(
            nome="Buraco", sla_dias_uteis=10, equipe_responsavel="Pavimentação"
        )
        self.outra = Categoria.objects.create(
            nome="Lixo", sla_dias_uteis=2, equipe_responsavel="Limpeza"
        )

    def payload(self, **extra):
        base = {
            "categoria": self.categoria.pk,
            "descricao": "Buraco profundo na via, risco para ciclistas.",
            "bairro": "Centro",
            "latitude": -27.5969,
            "longitude": -48.5495,
        }
        base.update(extra)
        return base

    def criar(self, **extra):
        return self.client.post(
            f"{API}/ocorrencias", corpo(self.payload(**extra)), content_type="application/json"
        )


class SaudeTests(BaseApiTests):
    def test_saude(self):
        resp = self.client.get(f"{API}/saude")
        self.assertEqual(resp.status_code, 200)
        dados = resp.json()
        self.assertEqual(dados["status"], "ok")
        self.assertIn("totalOcorrencias", dados)


class CriacaoTests(BaseApiTests):
    def test_criar_201(self):
        resp = self.criar()
        self.assertEqual(resp.status_code, 201)
        dados = resp.json()
        self.assertRegex(dados["protocolo"], r"^OC-\d{4}-0001$")
        self.assertEqual(dados["status"], dominio.ABERTA)
        self.assertEqual(dados["situacao"], "no prazo")
        self.assertIsNotNone(dados["prazoSla"])
        self.assertFalse(dados["duplicata"]["detectada"])
        self.assertEqual(Ocorrencia.objects.count(), 1)

    def test_protocolo_sequencial(self):
        p1 = self.criar(bairro="Trindade").json()["protocolo"]
        p2 = self.criar(bairro="Lagoa").json()["protocolo"]
        self.assertEqual(int(p1[-4:]) + 1, int(p2[-4:]))

    def test_categoria_por_nome(self):
        resp = self.criar(categoria="Buraco")
        self.assertEqual(resp.status_code, 201)

    def test_duplicata_detectada(self):
        original = self.criar().json()
        resp = self.criar(latitude=-27.5971, longitude=-48.5498)
        self.assertEqual(resp.status_code, 201)
        dados = resp.json()
        self.assertEqual(dados["status"], dominio.DUPLICADA)
        self.assertEqual(dados["duplicadaDe"], original["protocolo"])
        self.assertEqual(dados["situacao"], "duplicada")
        self.assertTrue(dados["duplicata"]["detectada"])
        self.assertEqual(dados["duplicata"]["original"], original["protocolo"])
        self.assertGreater(dados["duplicata"]["distanciaM"], 20)
        self.assertLess(dados["duplicata"]["distanciaM"], 60)

    def test_fora_do_raio_nao_duplica(self):
        self.criar()
        resp = self.criar(latitude=-27.5869, longitude=-48.5495)  # ~1,1 km
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.json()["status"], dominio.ABERTA)

    def test_categoria_diferente_nao_duplica(self):
        self.criar()
        resp = self.criar(categoria=self.outra.pk, latitude=-27.5971, longitude=-48.5498)
        self.assertEqual(resp.json()["status"], dominio.ABERTA)

    def test_original_resolvida_nao_duplica(self):
        protocolo = self.criar().json()["protocolo"]
        self.client.post(f"{API}/ocorrencias/{protocolo}/resolver", "{}", content_type="application/json")
        resp = self.criar(latitude=-27.5971, longitude=-48.5498)
        self.assertEqual(resp.json()["status"], dominio.ABERTA)

    def test_400_categoria_inexistente(self):
        resp = self.criar(categoria=9999)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Categoria", resp.json()["erro"])

    def test_400_latitude_invalida(self):
        self.assertEqual(self.criar(latitude=91).status_code, 400)
        self.assertEqual(self.criar(latitude=-91).status_code, 400)

    def test_400_longitude_invalida(self):
        self.assertEqual(self.criar(longitude=181).status_code, 400)

    def test_400_descricao_curta(self):
        resp = self.criar(descricao="curta")
        self.assertEqual(resp.status_code, 400)

    def test_400_bairro_vazio(self):
        self.assertEqual(self.criar(bairro="").status_code, 400)

    def test_400_json_invalido(self):
        resp = self.client.post(f"{API}/ocorrencias", "{nope", content_type="application/json")
        self.assertEqual(resp.status_code, 400)

    def test_400_prioridade_invalida(self):
        self.assertEqual(self.criar(prioridade=9).status_code, 400)


class ConsultaTests(BaseApiTests):
    def test_detalhe_404(self):
        resp = self.client.get(f"{API}/ocorrencias/OC-2026-9999")
        self.assertEqual(resp.status_code, 404)

    def test_detalhe_200_com_historico(self):
        protocolo = self.criar().json()["protocolo"]
        dados = self.client.get(f"{API}/ocorrencias/{protocolo}").json()
        self.assertEqual(dados["protocolo"], protocolo)
        self.assertEqual(len(dados["historico"]), 1)
        self.assertEqual(dados["historico"][0]["para"], dominio.ABERTA)

    def test_lista_e_filtros(self):
        self.criar()
        self.criar(bairro="Trindade", categoria=self.outra.pk)
        todos = self.client.get(f"{API}/ocorrencias").json()
        self.assertEqual(todos["total"], 2)
        por_bairro = self.client.get(f"{API}/ocorrencias?bairro=Trindade").json()
        self.assertEqual(por_bairro["total"], 1)
        por_categoria = self.client.get(f"{API}/ocorrencias?categoria=Lixo").json()
        self.assertEqual(por_categoria["total"], 1)
        por_busca = self.client.get(f"{API}/ocorrencias?busca=Trindade").json()
        self.assertEqual(por_busca["total"], 1)

    def test_filtro_status(self):
        self.criar()
        resp = self.client.get(f"{API}/ocorrencias?status=resolvida")
        self.assertEqual(resp.json()["total"], 0)


class FluxoTests(BaseApiTests):
    def test_triagem_valida_e_409_repetida(self):
        protocolo = self.criar().json()["protocolo"]
        primeira = self.client.post(f"{API}/ocorrencias/{protocolo}/triagem")
        self.assertEqual(primeira.status_code, 200)
        self.assertEqual(primeira.json()["status"], dominio.EM_ANALISE)
        segunda = self.client.post(f"{API}/ocorrencias/{protocolo}/triagem")
        self.assertEqual(segunda.status_code, 409)

    def test_triagem_404(self):
        resp = self.client.post(f"{API}/ocorrencias/OC-2026-0000/triagem")
        self.assertEqual(resp.status_code, 404)

    def test_triagem_em_duplicada_409(self):
        self.criar()
        protocolo = self.criar(latitude=-27.5971, longitude=-48.5498).json()["protocolo"]
        resp = self.client.post(f"{API}/ocorrencias/{protocolo}/triagem")
        self.assertEqual(resp.status_code, 409)

    def test_resolver(self):
        protocolo = self.criar().json()["protocolo"]
        resp = self.client.post(f"{API}/ocorrencias/{protocolo}/resolver", "{}", content_type="application/json")
        self.assertEqual(resp.status_code, 200)
        dados = resp.json()
        self.assertEqual(dados["status"], dominio.RESOLVIDA)
        self.assertIsNotNone(dados["resolvidaEm"])

    def test_resolver_duas_vezes_409(self):
        protocolo = self.criar().json()["protocolo"]
        self.client.post(f"{API}/ocorrencias/{protocolo}/resolver", "{}", content_type="application/json")
        resp = self.client.post(f"{API}/ocorrencias/{protocolo}/resolver", "{}", content_type="application/json")
        self.assertEqual(resp.status_code, 409)

    def test_resolver_duplicada_409(self):
        self.criar()
        protocolo = self.criar(latitude=-27.5971, longitude=-48.5498).json()["protocolo"]
        resp = self.client.post(f"{API}/ocorrencias/{protocolo}/resolver", "{}", content_type="application/json")
        self.assertEqual(resp.status_code, 409)

    def test_resolver_com_data_informada(self):
        protocolo = self.criar().json()["protocolo"]
        oc = Ocorrencia.objects.get(protocolo=protocolo)
        oc.criada_em = timezone.now() - timedelta(days=3)
        oc.save(update_fields=["criada_em"])
        quando = (timezone.now() - timedelta(days=1)).isoformat()
        resp = self.client.post(
            f"{API}/ocorrencias/{protocolo}/resolver",
            corpo({"resolvidaEm": quando}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["status"], dominio.RESOLVIDA)

    def test_resolver_data_futura_400(self):
        protocolo = self.criar().json()["protocolo"]
        futuro = (timezone.now() + timedelta(days=2)).isoformat()
        resp = self.client.post(
            f"{API}/ocorrencias/{protocolo}/resolver",
            corpo({"resolvidaEm": futuro}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)


class ResumoTests(BaseApiTests):
    def test_resumo(self):
        protocolo = self.criar().json()["protocolo"]
        self.criar(latitude=-27.5971, longitude=-48.5498)  # duplicata
        self.client.post(f"{API}/ocorrencias/{protocolo}/resolver", "{}", content_type="application/json")
        dados = self.client.get(f"{API}/resumo").json()
        self.assertEqual(dados["total"], 2)
        self.assertEqual(dados["por_status"][dominio.RESOLVIDA], 1)
        self.assertEqual(dados["por_status"][dominio.DUPLICADA], 1)
        self.assertEqual(dados["duplicadas_evitadas"], 1)
        self.assertEqual(dados["por_categoria"][0]["total"], 2)
        self.assertEqual(dados["por_bairro"][0]["bairro"], "Centro")
        self.assertIsNotNone(dados["tempo_medio_resolucao_dias"])

    def test_resumo_tempo_medio_nulo_sem_resolvidas(self):
        self.criar()
        dados = self.client.get(f"{API}/resumo").json()
        self.assertIsNone(dados["tempo_medio_resolucao_dias"])
        self.assertEqual(dados["vencidas"], 0)

    def test_resumo_conta_vencidas(self):
        protocolo = self.criar().json()["protocolo"]
        Ocorrencia.objects.filter(protocolo=protocolo).update(
            prazo_sla=timezone.localdate() - timedelta(days=1)
        )
        self.assertEqual(self.client.get(f"{API}/resumo").json()["vencidas"], 1)

    def test_duplicatas_endpoint(self):
        original = self.criar().json()["protocolo"]
        self.criar(latitude=-27.5971, longitude=-48.5498)
        dados = self.client.get(f"{API}/duplicatas").json()
        self.assertEqual(dados["total"], 1)
        item = dados["itens"][0]
        self.assertEqual(item["original"], original)
        self.assertEqual(item["categoria"], "Buraco")
        self.assertGreater(item["distancia_m"], 20)
        self.assertLess(item["distancia_m"], 60)
        self.assertIn("criadaEm", item)
        self.assertNotIn("criada_em", item)
