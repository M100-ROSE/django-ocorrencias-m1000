from datetime import date, datetime

from django.test import SimpleTestCase

from ocorrencias import dominio
from ocorrencias.dominio import OcorrenciaSimples


class HaversineTests(SimpleTestCase):
    def test_mesmo_ponto_zero(self):
        self.assertEqual(dominio.haversine_km(-27.5969, -48.5495, -27.5969, -48.5495), 0.0)

    def test_um_grau_de_latitude_aprox_111_km(self):
        d = dominio.haversine_km(0, 0, 1, 0)
        self.assertAlmostEqual(d, 111.19, delta=0.5)

    def test_distancia_conhecida_centro_trindade(self):
        # ~ 3,2 km entre os dois pontos usados no seed.
        d = dominio.haversine_km(-27.5969, -48.5495, -27.6035, -48.5210)
        self.assertGreater(d, 2.0)
        self.assertLess(d, 4.5)


class DeduplicacaoTests(SimpleTestCase):
    def setUp(self):
        self.nova = {
            "id": None,
            "categoria_id": 1,
            "latitude": -27.5969,
            "longitude": -48.5495,
            "status": dominio.ABERTA,
        }

    def test_mesma_categoria_dentro_do_raio(self):
        # ~111 m ao norte
        existente = OcorrenciaSimples(10, 1, -27.5959, -48.5495)
        achada, dist = dominio.encontrar_duplicata(self.nova, [existente], raio_m=300)
        self.assertIs(achada, existente)
        self.assertAlmostEqual(dist, 111.19, delta=1.0)

    def test_fora_do_raio(self):
        # ~1,1 km ao norte -> fora de 300 m
        existente = OcorrenciaSimples(10, 1, -27.5869, -48.5495)
        achada, dist = dominio.encontrar_duplicata(self.nova, [existente], raio_m=300)
        self.assertIsNone(achada)
        self.assertIsNone(dist)

    def test_categoria_diferente_nao_e_duplicata(self):
        existente = OcorrenciaSimples(10, 2, -27.5959, -48.5495)
        achada, _ = dominio.encontrar_duplicata(self.nova, [existente], raio_m=300)
        self.assertIsNone(achada)

    def test_original_resolvida_nao_conta(self):
        existente = OcorrenciaSimples(10, 1, -27.5959, -48.5495, status=dominio.RESOLVIDA)
        achada, _ = dominio.encontrar_duplicata(self.nova, [existente], raio_m=300)
        self.assertIsNone(achada)

    def test_duplicata_nao_gera_encadeamento(self):
        existente = OcorrenciaSimples(10, 1, -27.5959, -48.5495, status=dominio.DUPLICADA)
        achada, _ = dominio.encontrar_duplicata(self.nova, [existente], raio_m=300)
        self.assertIsNone(achada)

    def test_escolhe_a_mais_proxima(self):
        longe = OcorrenciaSimples(5, 1, -27.5954, -48.5495)   # ~167 m
        perto = OcorrenciaSimples(7, 1, -27.5965, -48.5495)   # ~44 m
        achada, dist = dominio.encontrar_duplicata(self.nova, [longe, perto], raio_m=300)
        self.assertEqual(achada.id, 7)
        self.assertLess(dist, 100)

    def test_empate_escolhe_id_mais_antigo(self):
        a = OcorrenciaSimples(9, 1, -27.5959, -48.5495)
        b = OcorrenciaSimples(3, 1, -27.5979, -48.5495)
        achada, _ = dominio.encontrar_duplicata(self.nova, [a, b], raio_m=300)
        self.assertEqual(achada.id, 3)

    def test_limite_do_raio_inclusivo(self):
        # ~300 m: 0.0027 grau de latitude ~ 300,2 m -> deve ficar FORA
        existente = OcorrenciaSimples(1, 1, -27.5942, -48.5495)
        achada, dist = dominio.encontrar_duplicata(self.nova, [existente], raio_m=300)
        self.assertIsNone(achada)
        # com raio maior, entra
        achada2, _ = dominio.encontrar_duplicata(self.nova, [existente], raio_m=310)
        self.assertIsNotNone(achada2)


class SlaTests(SimpleTestCase):
    def test_sla_zero_devolve_mesmo_dia(self):
        self.assertEqual(dominio.prazo_sla(date(2026, 12, 18), 0), date(2026, 12, 18))

    def test_sexta_com_sla_1_cai_na_segunda(self):
        # 2026-12-18 é sexta-feira
        self.assertEqual(date(2026, 12, 18).weekday(), 4)
        self.assertEqual(dominio.prazo_sla(date(2026, 12, 18), 1), date(2026, 12, 21))

    def test_sabado_com_sla_1_cai_na_segunda(self):
        self.assertEqual(dominio.prazo_sla(date(2026, 12, 19), 1), date(2026, 12, 21))

    def test_pula_feriado(self):
        # Segunda 21/12 é feriado -> prazo na terça 22/12
        self.assertEqual(
            dominio.prazo_sla(date(2026, 12, 18), 1, feriados=["2026-12-21"]),
            date(2026, 12, 22),
        )

    def test_sla_10_dias_uteis_pula_dois_fins_de_semana(self):
        # Quarta 16/12 + 10 dias úteis = quarta 30/12
        self.assertEqual(dominio.prazo_sla(date(2026, 12, 16), 10), date(2026, 12, 30))

    def test_aceita_datetime(self):
        self.assertEqual(
            dominio.prazo_sla(datetime(2026, 12, 16, 23, 59), 1),
            date(2026, 12, 17),
        )

    def test_sla_negativo_falha(self):
        with self.assertRaises(dominio.ErroDeDominio):
            dominio.prazo_sla(date(2026, 12, 16), -1)

    def test_dias_uteis_entre(self):
        # quarta 16 -> segunda 21: qui, sex, seg = 3
        self.assertEqual(dominio.dias_uteis_entre(date(2026, 12, 16), date(2026, 12, 21)), 3)
        self.assertEqual(dominio.dias_uteis_entre(date(2026, 12, 21), date(2026, 12, 16)), 0)


class SituacaoTests(SimpleTestCase):
    def setUp(self):
        self.prazo = date(2026, 12, 21)  # segunda

    def oc(self, status=dominio.ABERTA, prazo=None):
        return OcorrenciaSimples(1, 1, 0, 0, status=status, prazo_sla=prazo or self.prazo)

    def test_no_prazo(self):
        self.assertEqual(dominio.situacao(self.oc(), datetime(2026, 12, 16, 9)), dominio.SIT_NO_PRAZO)

    def test_urgente_faltando_dois_dias_uteis(self):
        # quinta 17 -> sex + seg = 2 dias úteis
        self.assertEqual(dominio.situacao(self.oc(), datetime(2026, 12, 17, 9)), dominio.SIT_URGENTE)

    def test_urgente_no_proprio_dia_do_prazo(self):
        self.assertEqual(dominio.situacao(self.oc(), datetime(2026, 12, 21, 9)), dominio.SIT_URGENTE)

    def test_vencida(self):
        self.assertEqual(dominio.situacao(self.oc(), datetime(2026, 12, 22, 9)), dominio.SIT_VENCIDA)

    def test_resolvida_tem_precedencia(self):
        self.assertEqual(
            dominio.situacao(self.oc(status=dominio.RESOLVIDA), datetime(2027, 1, 1)),
            dominio.SIT_RESOLVIDA,
        )

    def test_duplicada_tem_precedencia(self):
        self.assertEqual(
            dominio.situacao(self.oc(status=dominio.DUPLICADA), datetime(2027, 1, 1)),
            dominio.SIT_DUPLICADA,
        )

    def test_aceita_date(self):
        self.assertEqual(dominio.situacao(self.oc(), date(2026, 12, 22)), dominio.SIT_VENCIDA)


class TransicaoTests(SimpleTestCase):
    def test_aberta_para_em_analise(self):
        self.assertTrue(dominio.pode_transicionar(dominio.ABERTA, dominio.EM_ANALISE))

    def test_aberta_para_resolvida(self):
        self.assertTrue(dominio.pode_transicionar(dominio.ABERTA, dominio.RESOLVIDA))

    def test_em_analise_para_aberta_invalida(self):
        self.assertFalse(dominio.pode_transicionar(dominio.EM_ANALISE, dominio.ABERTA))

    def test_resolvida_nao_volta(self):
        self.assertFalse(dominio.pode_transicionar(dominio.RESOLVIDA, dominio.EM_ANALISE))

    def test_duplicada_so_via_dedupe(self):
        self.assertFalse(dominio.pode_transicionar(dominio.ABERTA, dominio.DUPLICADA))
        self.assertTrue(dominio.pode_transicionar(dominio.ABERTA, dominio.DUPLICADA, via_dedupe=True))
        self.assertFalse(dominio.pode_transicionar(dominio.RESOLVIDA, dominio.DUPLICADA, via_dedupe=True))

    def test_validar_transicao_levanta(self):
        with self.assertRaises(dominio.TransicaoInvalida):
            dominio.validar_transicao(dominio.ABERTA, dominio.DUPLICADA)
        with self.assertRaises(dominio.TransicaoInvalida):
            dominio.validar_transicao(dominio.EM_ANALISE, dominio.EM_ANALISE)
        with self.assertRaises(dominio.TransicaoInvalida):
            dominio.validar_transicao(dominio.RESOLVIDA, dominio.RESOLVIDA)
        with self.assertRaises(dominio.TransicaoInvalida):
            dominio.validar_transicao(dominio.ABERTA, "inexistente")

    def test_validar_transicao_ok(self):
        dominio.validar_transicao(dominio.ABERTA, dominio.EM_ANALISE)
        dominio.validar_transicao(dominio.ABERTA, dominio.DUPLICADA, via_dedupe=True)
