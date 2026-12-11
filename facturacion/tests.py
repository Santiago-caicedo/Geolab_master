"""
Tests del módulo de facturación.

    python manage.py test facturacion
"""

import json
from decimal import Decimal
from unittest import mock

from django.test import SimpleTestCase, TestCase

from .models import CategoriaServicio, TipoServicio
from .orden import clave_orden


class ClaveOrdenTests(SimpleTestCase):
    """La clave debe ordenar los códigos como números, no como texto."""

    def test_numeros_simples(self):
        codigos = ['10', '2', '1', '14', '9']
        self.assertEqual(
            sorted(codigos, key=clave_orden), ['1', '2', '9', '10', '14'],
        )

    def test_sufijos_de_letras(self):
        codigos = ['9', '8V', '8A', '10', '11L', '11A', '11B', '12']
        self.assertEqual(
            sorted(codigos, key=clave_orden),
            ['8A', '8V', '9', '10', '11A', '11B', '11L', '12'],
        )

    def test_codigos_compuestos(self):
        codigos = ['1-10', '1-2', '1-1', '1-3-5-2', '1-3-5', '1-1-1', '1-3']
        self.assertEqual(
            sorted(codigos, key=clave_orden),
            ['1-1', '1-1-1', '1-2', '1-3', '1-3-5', '1-3-5-2', '1-10'],
        )

    def test_letras_pegadas_al_numero(self):
        self.assertLess(clave_orden('11-10L'), clave_orden('11-10LV'))
        self.assertLess(clave_orden('8-1A'), clave_orden('8-10A'))

    def test_codigo_corto_antes_que_sus_derivados(self):
        codigos = ['11-1-1L', '11-1L', '11-2L', '11-10L', '11-1-7L']
        self.assertEqual(
            sorted(codigos, key=clave_orden),
            ['11-1L', '11-1-1L', '11-1-7L', '11-2L', '11-10L'],
        )

    def test_codigo_vacio_no_rompe(self):
        self.assertEqual(clave_orden(''), '')
        self.assertEqual(clave_orden(None), '')


class OrdenEnBaseDeDatosTests(TestCase):
    """Meta.ordering usa clave_orden, que se calcula sola en save()."""

    def test_categorias_en_orden_natural(self):
        for codigo in ['10', '2', '11L', '1', '8V', '8A', '9', '14']:
            CategoriaServicio.objects.create(codigo=codigo, nombre=f'CAT {codigo}')
        self.assertEqual(
            list(CategoriaServicio.objects.values_list('codigo', flat=True)),
            ['1', '2', '8A', '8V', '9', '10', '11L', '14'],
        )

    def test_servicios_por_categoria_y_codigo(self):
        c1 = CategoriaServicio.objects.create(codigo='1', nombre='CONCRETOS')
        c10 = CategoriaServicio.objects.create(codigo='10', nombre='PERFORACIONES')
        TipoServicio.objects.create(categoria=c10, codigo='10-1', nombre='s10-1')
        TipoServicio.objects.create(categoria=c1, codigo='1-10', nombre='s1-10')
        TipoServicio.objects.create(categoria=c1, codigo='1-2', nombre='s1-2')
        TipoServicio.objects.create(categoria=c1, codigo='1-1', nombre='s1-1')
        self.assertEqual(
            list(TipoServicio.objects.values_list('codigo', flat=True)),
            ['1-1', '1-2', '1-10', '10-1'],
        )

    def test_clave_se_recalcula_al_cambiar_codigo(self):
        cat = CategoriaServicio.objects.create(codigo='3', nombre='X')
        cat.codigo = '12'
        cat.save()
        cat.refresh_from_db()
        self.assertEqual(cat.clave_orden, '0012')


from django.urls import reverse

from core.models import Obra
from users.models import Constructora, FuncionarioGeolab, UsuarioBase

from .models import Factura, Impuesto, PrecioServicio, RegistroServicio
from .sede import SESSION_KEY


class CiudadFacturacionTests(TestCase):
    """El módulo exige elegir ciudad y filtra todo por ella."""

    @classmethod
    def setUpTestData(cls):
        cls.staff = UsuarioBase.objects.create_user(
            'admin_fact', password='clave-de-prueba', es_geolab=True,
        )
        FuncionarioGeolab.objects.create(user=cls.staff, area='admin')

        cls.c_buc = Constructora.objects.create(nombre='Buc SAS', codigo='B1', ciudad='Bucaramanga')
        cls.c_bog = Constructora.objects.create(nombre='Bog SAS', codigo='G1', ciudad='Bogotá')
        cls.c_sin = Constructora.objects.create(nombre='Sin ciudad', codigo='S1', ciudad='')
        cls.o_buc = Obra.objects.create(nombre='Obra Buc', codigo_obra='B1-1', constructora=cls.c_buc)
        cls.o_bog = Obra.objects.create(nombre='Obra Bog', codigo_obra='G1-1', constructora=cls.c_bog)

        cat = CategoriaServicio.objects.create(codigo='1', nombre='CONCRETOS')
        cls.srv = TipoServicio.objects.create(categoria=cat, codigo='1-1', nombre='Compresión')
        for obra in (cls.o_buc, cls.o_bog):
            RegistroServicio.objects.create(
                obra=obra, tipo_servicio=cls.srv, fecha_realizacion='2026-09-01',
                cantidad=1, precio_unitario_congelado=1000, creado_por=cls.staff,
            )

    def setUp(self):
        self.client.login(username='admin_fact', password='clave-de-prueba')

    def _elegir(self, ciudad):
        session = self.client.session
        session[SESSION_KEY] = ciudad
        session.save()

    def test_sin_ciudad_redirige_al_selector(self):
        r = self.client.get(reverse('dashboard_facturacion'))
        self.assertEqual(r.status_code, 302)
        self.assertIn(reverse('seleccionar_ciudad_facturacion'), r.url)
        self.assertIn('next=', r.url)

    def test_api_sin_ciudad_devuelve_403_json(self):
        r = self.client.get(reverse('api_get_obras_facturacion'), {'constructora_id': self.c_buc.pk})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()['status'], 'error')

    def test_selector_lista_ciudades_y_avisa_sin_ciudad(self):
        r = self.client.get(reverse('seleccionar_ciudad_facturacion'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual([c for c, _ in r.context['ciudades']], ['Bogotá', 'Bucaramanga'])
        self.assertEqual(r.context['sin_ciudad'], 1)

    def test_elegir_ciudad_guarda_en_sesion_y_respeta_next(self):
        destino = reverse('historico_facturacion')
        r = self.client.post(
            reverse('seleccionar_ciudad_facturacion'),
            {'ciudad': 'Bucaramanga', 'next': destino},
        )
        self.assertRedirects(r, destino)
        self.assertEqual(self.client.session[SESSION_KEY], 'Bucaramanga')

    def test_ciudad_invalida_no_se_acepta(self):
        r = self.client.post(reverse('seleccionar_ciudad_facturacion'), {'ciudad': 'Marte'})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_next_externo_se_ignora(self):
        r = self.client.post(
            reverse('seleccionar_ciudad_facturacion'),
            {'ciudad': 'Bogotá', 'next': 'https://evil.example/x'},
        )
        self.assertRedirects(r, reverse('dashboard_facturacion'), fetch_redirect_response=False)

    def test_dashboard_cuenta_solo_la_ciudad(self):
        self._elegir('Bucaramanga')
        r = self.client.get(reverse('dashboard_facturacion'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['total_constructoras'], 1)
        self.assertEqual(r.context['total_obras'], 1)
        self.assertEqual(r.context['por_facturar_n'], 1)


    def test_vista_previa_entrega_numeros_validos_al_javascript(self):
        # Con es-co Django escribe "1000,00": en JavaScript eso rompía el script y el IVA no se calculaba
        from .models import Impuesto
        Impuesto.objects.create(nombre='IVA', porcentaje='19.00')
        self._elegir('Bucaramanga')
        r = self.client.get(reverse('generar_factura'),
                            {'obra': self.o_buc.pk, 'fecha_inicio': '2026-09-01', 'fecha_fin': '2026-09-30'})
        self.assertContains(r, 'const subtotalNormales = Number("1000.00");')
        self.assertContains(r, 'const ivaPct = Number("19.00");')
        self.assertNotContains(r, '1000,00;')

    def test_panel_clientes_sin_anuladas_y_doce_meses(self):
        from datetime import timedelta
        from django.utils import timezone
        hoy = timezone.localdate()
        base = dict(constructora=self.c_buc, obra=self.o_buc, fecha_inicio_periodo=hoy, fecha_fin_periodo=hoy,
                    fecha_emision=hoy, subtotal=100, monto_iva=0)
        Factura.objects.create(total=100, estado='PAGADA', **base)
        Factura.objects.create(total=500, estado='ANULADA', **base)   # antes sacaba al cliente del ranking
        Factura.objects.create(total=40, estado='PENDIENTE', **base)
        self._elegir('Bucaramanga')
        ctx = self.client.get(reverse('dashboard_facturacion')).context
        self.assertEqual([(c['constructora__nombre'], c['total']) for c in ctx['top_clientes']], [('Buc SAS', 140)])
        self.assertEqual((ctx['total_mes'], ctx['facturas_mes']), (140, 2))
        self.assertEqual((ctx['por_cobrar_total'], ctx['por_cobrar_n']), (40, 1))
        self.assertEqual(len(ctx['serie']), 12)
        self.assertTrue(ctx['serie'][-1]['actual'])
        self.assertEqual(ctx['serie'][-1]['total'], 140)
        self.assertEqual(ctx['obras_por_facturar'][0]['n'], 1)

    def test_historico_y_formularios_filtran(self):
        self._elegir('Bucaramanga')
        r = self.client.get(reverse('historico_facturacion'))
        self.assertEqual(r.context['total_registros'], 1)
        self.assertEqual(list(r.context['form'].fields['constructora'].queryset), [self.c_buc])
        r = self.client.get(reverse('generar_factura'))
        self.assertEqual(list(r.context['form'].fields['constructora'].queryset), [self.c_buc])

    def test_api_obras_no_devuelve_otra_ciudad(self):
        self._elegir('Bucaramanga')
        r = self.client.get(reverse('api_get_obras_facturacion'), {'constructora_id': self.c_bog.pk})
        self.assertEqual(r.json()['obras'], [])
        r = self.client.get(reverse('api_get_obras_facturacion'), {'constructora_id': self.c_buc.pk})
        self.assertEqual([o['id'] for o in r.json()['obras']], [self.o_buc.pk])

    def test_objetos_de_otra_ciudad_dan_404(self):
        self._elegir('Bucaramanga')
        self.assertEqual(
            self.client.get(reverse('gestionar_precios_obra', args=[self.o_bog.pk])).status_code, 404,
        )
        self.assertEqual(
            self.client.get(reverse('repositorio_obras_cliente', args=[self.c_bog.pk])).status_code, 404,
        )
        reg_bog = RegistroServicio.objects.get(obra=self.o_bog)
        self.assertEqual(
            self.client.get(reverse('editar_registro_facturacion', args=[reg_bog.pk])).status_code, 404,
        )

    def test_crear_registro_rechaza_obra_de_otra_ciudad(self):
        self._elegir('Bucaramanga')
        r = self.client.post(
            reverse('crear_registro_facturacion'),
            data='{"obra_id": %d, "fecha_realizacion": "2026-09-01", "servicios": [{"tipo_id": %d, "cantidad": 1}]}'
                 % (self.o_bog.pk, self.srv.pk),
            content_type='application/json',
        )
        self.assertEqual(r.status_code, 404)

    def test_sidebar_muestra_ciudad_activa(self):
        self._elegir('Bucaramanga')
        r = self.client.get(reverse('dashboard_facturacion'))
        self.assertContains(r, 'Bucaramanga')
        self.assertContains(r, reverse('seleccionar_ciudad_facturacion'))


import tempfile
from decimal import Decimal
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from io import StringIO

from .importar_excel import SinCrear, leer_lista_precios, resolver_obra


def _libro_de_prueba(ruta):
    """Libro mínimo con la estructura de BASE DATOS <CIUDAD>.xlsm."""
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'LISTA DE PRECIO'
    ws.append(['', '', 'LISTA DE PRECIOS 2023'])
    ws.append([])
    ws.append(['ÍTEM', 'DESCRIPCIÓN', 'NORMA', 'PRECIO LISTA', 'DESCUENTO ', '8-1', 0, '10-2', '8-1'])
    ws.append(['ÍTEM', 'DESCRIPCIÓN', 'NORMA', 'PRECIO LISTA', 'DESCUENTO ', '8-1', None, '10-2', '8-1'])
    ws.append(['\xa0       1', 'CONCRETOS'])
    ws.append(['1-1', 'Compresión de cilindros', 'NTC 673', 4500, -4500, 5000, None, 5500, None])
    ws.append(['1-2', 'Diseño de mezclas', 'N/A', 420000, -420000, None, None, 0, 350000])
    ws.append(['1-2', 'Diseño de mezclas', 'NTC 999', None, None, 111, None, None, None])   # dup nombre: fusiona
    ws.append(['13-8', 'Tracción indirecta', 'NTC 722', 20000, None, 21000, None, None, None])  # falta guion
    ws.append(['2', 'SUELOS'])
    ws.append(['2.1', 'Humedad', 'INV E-122', 5000, None, 6000, None, 6500, None])
    ws.append(['2-2', 'Compresión de cilindros', 'X', 1, None, None, None, None, None])       # mismo nombre otra cat.
    ws2 = wb.create_sheet('LISTA EMPRESAS REGULARES')
    ws2.append(['8', 'DYCO SAS', '10', 'ASFALTEMOS', '11', 'Columna1'])
    ws2.append(['8-1', 'AMBALA', '10-2', 'JORDAN'])
    wb.save(ruta)


def _libro_bogota(ruta):
    """Libro como BASE DATOS BOGOTA.xlsm: sin columna DESCUENTO (las obras empiezan en E),
    un encabezado suelto "1" y clientes varios 0-N con su hoja de nombres."""
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'LISTA DE PRECIO'
    ws.append(['', '', 'LISTA DE PRECIOS 2019'])
    ws.append([])
    ws.append(['ÍTEM', 'DESCRIPCIÓN', 'NORMA', 'PRECIO LISTA', '1-1', '0-10', '1', '0-2', '0-22', '0-34', '0-8'])
    ws.append(['ÍTEM', 'DESCRIPCIÓN', 'NORMA', 'PRECIO LISTA', '1-1', '0-10', '1', '0-2', '0-22', '0-34', '0-8'])
    ws.append(['\xa0       1', 'CONCRETOS'])
    ws.append(['1-1', 'Compresión de cilindros', 'NTC 673', 5500, 4500, 4800, 9, 5000, 5100, 5200, 5300])
    ws2 = wb.create_sheet('LISTA EMPRESAS REGULARES')
    ws2.append(['1', 'MAB INGENIERIA DE VALORES'])
    ws2.append(['1-1', 'CONTRATO IDU 1286'])
    ws3 = wb.create_sheet('LISTA EMPRESAS VARIOS OBRAS')
    for fila in (['0-10', 'CONSORCIO DC 2025'], ['0-10', 'MALLA VIAL LOCAL'], ['0-2', 'CONSORCIO INFRACENTRO DP'],
                 ['0-2', 'CONSORCIO INFRACENTRO DP'], ['0-22', 'Columna1'], ['0-34', 'CONSORCIO ESTACIONES NAVARRA'],
                 ['0-34', 'RENOVACION ESTACION NAVARRA'], ['0-8', 'SERINGTEC S.A.S']):
        ws3.append(fila)
    wb.save(ruta)


class ImportarBogotaTests(TestCase):
    """Bogotá: columnas de obra desde la E y clientes varios 0-N (constructora/obra BOG0-N)."""

    @classmethod
    def setUpTestData(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ruta = str(Path(cls.tmp.name) / 'bogota.xlsx')
        _libro_bogota(cls.ruta)
        cls.lectura = leer_lista_precios(cls.ruta)
        mab = Constructora.objects.create(codigo='BOG1', nombre='MAB INGENIERIA DE SERVICIOS SA', ciudad='Bogotá')
        cls.o11 = Obra.objects.create(constructora=mab, nombre='CONTRATO IDU No.1286', codigo_obra='BOG1-1')
        # 0-10: la obra BOG0-10 cuelga de una constructora con otro código (así vino de WordPress)
        dc = Constructora.objects.create(codigo='BOG0-0B', nombre='CONSORCIO DC 2025', ciudad='Bogotá')
        cls.o010 = Obra.objects.create(constructora=dc, nombre='0-10 EJECUTAR A MONTO', codigo_obra='BOG0-10')
        # 0-2: tres obras con el mismo código; solo una es de INFRACENTRO
        proar = Constructora.objects.create(codigo='BOG0-2', nombre='CONSORCIO OBRAS ACUEDUCTO PROAR', ciudad='Bogotá')
        Obra.objects.create(constructora=proar, nombre='ALCANTARILLADO ZONA 1', codigo_obra='BOG0-2')
        infra = Constructora.objects.create(codigo='BOG0-2B', nombre='CONSORCIO INFRACENTRO DP', ciudad='Bogotá')
        cls.o02 = Obra.objects.create(constructora=infra, nombre='INTERVENTORIA IDU 1523-2025', codigo_obra='BOG0-2')
        # 0-34 existe pero en otra ciudad: el código es único en el portal
        Constructora.objects.create(codigo='BOG0-34', nombre='OTRA', ciudad='Ibagué')
        # 0-8: mismo número, otra empresa (WordPress lo reutilizó)
        isnava = Constructora.objects.create(codigo='BOG0-8', nombre='UNION TEMPORAL ISNAVA', ciudad='Bogotá')
        cls.o08 = Obra.objects.create(constructora=isnava, nombre='ISNAVA NORTE', codigo_obra='BOG0-8')

    @classmethod
    def tearDownClass(cls):
        try:
            cls.tmp.cleanup()
        finally:
            super().tearDownClass()

    def test_lee_columnas_desde_la_e_y_nombres_de_varios(self):
        self.assertEqual(self.lectura.obras, ['1-1', '0-10', '0-2', '0-22', '0-34', '0-8'])
        self.assertTrue(any('"1" no es un código de obra' in l for l in self.lectura.log))
        self.assertEqual(self.lectura.nombres_empresas['0-10'], 'CONSORCIO DC 2025')
        self.assertEqual(self.lectura.nombres_obras['0-10'], 'MALLA VIAL LOCAL')
        self.assertNotIn('0-22', self.lectura.nombres_empresas)
        self.assertEqual({s.codigo: s.precios['1-1'] for s in self.lectura.servicios}, {'1-1': Decimal('4500')})

    def test_resuelve_clientes_varios(self):
        self.assertEqual(resolver_obra('Bogotá', '1-1', self.lectura)[0], self.o11)
        obra, motivo, _ = resolver_obra('Bogotá', '0-10', self.lectura)
        self.assertEqual((obra, 'cliente varios BOG0-10' in motivo, '⚠' in motivo), (self.o010, True, False))
        obra, motivo, cand = resolver_obra('Bogotá', '0-2', self.lectura)
        self.assertEqual(obra, self.o02)
        self.assertIn('razón social', motivo)
        obra, motivo, _ = resolver_obra('Bogotá', '0-22', self.lectura)
        self.assertIsNone(obra)
        self.assertIn('sin nombre', motivo)
        obra, motivo, _ = resolver_obra('Bogotá', '0-34', self.lectura)
        self.assertIsNone(obra)
        self.assertIn('Ibagué', motivo)
        # otra empresa con el mismo número: no se asigna sola, se sugiere --obra
        obra, motivo, cand = resolver_obra('Bogotá', '0-8', self.lectura)
        self.assertIsNone(obra)
        self.assertIn('--obra 0-8=BOG0-8', motivo)
        self.assertEqual(cand, [self.o08])
        obra, motivo, _ = resolver_obra('Bogotá', '0-8', self.lectura, overrides={'0-8': 'BOG0-8'})
        self.assertEqual(obra, self.o08)

    def test_varios_con_obra_vieja_elige_el_codigo_exacto_y_no_crea(self):
        # 0-10 con una obra vieja de WordPress (BOG010-600) y la vigente BOG0-10, misma empresa
        dc = Constructora.objects.create(codigo='BOG0-10', nombre='CONSORCIO DC 2025', ciudad='Bogotá')
        vieja = Obra.objects.create(constructora=dc, nombre='BOG 0-10', codigo_obra='BOG010-600')
        obra, motivo, _ = resolver_obra('Bogotá', '0-10', self.lectura)
        self.assertEqual(obra, self.o010)
        self.assertIn('código de obra exacto', motivo)
        # sin obra con el código exacto: no se asigna y --crear-obras no inventa una tercera
        Obra.objects.filter(pk=self.o010.pk).update(codigo_obra='BOG0-10-7')
        obra, motivo, cand = resolver_obra('Bogotá', '0-10', self.lectura)
        self.assertIsNone(obra)
        self.assertIsInstance(cand, SinCrear)
        antes = Obra.objects.count()
        call_command('importar_catalogo_excel', self.ruta, '--ciudad', 'Bogotá', '--crear-obras', stdout=StringIO())
        self.assertFalse(Obra.objects.filter(codigo_obra__iexact='BOG0-10-1').exists())
        self.assertFalse(PrecioServicio.objects.filter(obra__in=[vieja, self.o010]).exists())
        self.assertEqual(Obra.objects.count(), antes)

    def test_crear_obras_crea_cliente_varios_con_nombre(self):
        out = StringIO()
        call_command('importar_catalogo_excel', self.ruta, '--ciudad', 'Bogotá', '--crear-obras', stdout=out)
        salida = out.getvalue()
        self.assertIn('✓    1-1', salida)
        self.assertIn('✓   0-10', salida)
        self.assertIn('✓    0-2', salida)
        self.assertIn('✗   0-22', salida)      # sin nombre: no se inventa
        self.assertIn('✗   0-34', salida)      # el código es de otra ciudad: no se crea
        self.assertIn('✗    0-8', salida)      # otra empresa con el mismo número: se confirma con --obra
        self.assertFalse(PrecioServicio.objects.filter(obra=self.o08).exists())
        self.assertFalse(Constructora.objects.filter(codigo='BOG0-22').exists())
        self.assertEqual(Constructora.objects.filter(codigo='BOG0-34').count(), 1)
        self.assertEqual(PrecioServicio.objects.filter(obra=self.o02, precio=5000).count(), 1)
        self.assertEqual(PrecioServicio.objects.filter(obra=self.o010, precio=4800).count(), 1)
        # misma corrida otra vez: idempotente
        out = StringIO()
        call_command('importar_catalogo_excel', self.ruta, '--ciudad', 'Bogotá', '--crear-obras', stdout=out)
        self.assertIn('0 nuevos', out.getvalue())


class LecturaExcelTests(SimpleTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ruta = str(Path(cls.tmp.name) / 'base.xlsx')
        _libro_de_prueba(cls.ruta)
        cls.lectura = leer_lista_precios(cls.ruta)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.tmp.cleanup()
        finally:
            super().tearDownClass()

    def test_categorias_y_columnas(self):
        self.assertEqual(self.lectura.categorias, [('1', 'CONCRETOS'), ('2', 'SUELOS')])
        self.assertEqual(self.lectura.obras, ['8-1', '10-2'])          # la "8-1" repetida no se duplica
        self.assertEqual(self.lectura.nombres_obras, {'8-1': 'AMBALA', '10-2': 'JORDAN'})
        self.assertEqual(self.lectura.nombres_empresas, {'8': 'DYCO SAS', '10': 'ASFALTEMOS'})

    def test_limpieza_de_codigos_y_nombres(self):
        por_codigo = {s.codigo: s for s in self.lectura.servicios}
        self.assertEqual(set(por_codigo), {'1-1', '1-2', '1-3-8', '2-1', '2-2'})
        self.assertEqual(por_codigo['1-2'].norma, 'NTC 999')                       # 'N/A' + fusión
        self.assertEqual(por_codigo['2-2'].nombre, 'Compresión de cilindros (cód. 2-2)')

    def test_precios_por_obra(self):
        por_codigo = {s.codigo: s for s in self.lectura.servicios}
        self.assertEqual(por_codigo['1-1'].precios, {'8-1': Decimal('5000'), '10-2': Decimal('5500')})
        # 0 se ignora; la columna 8-1 repetida aporta 350000; la fila fusionada aporta 111 solo si faltaba
        self.assertEqual(por_codigo['1-2'].precios, {'8-1': Decimal('350000')})
        self.assertEqual(por_codigo['2-1'].precios, {'8-1': Decimal('6000'), '10-2': Decimal('6500')})

    def test_hoja_inexistente(self):
        with self.assertRaises(ValueError):
            leer_lista_precios(self.ruta, hoja='NO EXISTE')


class ImportarCatalogoExcelTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ruta = str(Path(cls.tmp.name) / 'base.xlsx')
        _libro_de_prueba(cls.ruta)
        dyco = Constructora.objects.create(codigo='IBA8', nombre='DYCO SAS', ciudad='Ibagué')
        cls.ambala = Obra.objects.create(constructora=dyco, nombre='AMBALA', codigo_obra='IBA8-1')
        asf = Constructora.objects.create(codigo='IBA10', nombre='ASFALTEMOS', ciudad='Ibagué')
        cls.jordan = Obra.objects.create(constructora=asf, nombre='Jordan', codigo_obra='IBA10-555')
        Obra.objects.create(constructora=asf, nombre='Otra', codigo_obra='IBA10-556')
        # mismo código en otra ciudad: no debe mezclarse
        cat_buc = CategoriaServicio.objects.create(ciudad='Bucaramanga', codigo='1', nombre='CONCRETOS')
        TipoServicio.objects.create(categoria=cat_buc, codigo='1-1', nombre='Otro servicio con código 1-1')

    @classmethod
    def tearDownClass(cls):
        try:
            cls.tmp.cleanup()
        finally:
            super().tearDownClass()

    def _run(self, *extra):
        out = StringIO()
        call_command('importar_catalogo_excel', self.ruta, '--ciudad', 'ibague', *extra, stdout=out)
        return out.getvalue()

    def test_importa_catalogo_y_precios_resolviendo_obras(self):
        salida = self._run()
        self.assertEqual(TipoServicio.objects.filter(ciudad='Ibagué').count(), 5)
        self.assertEqual(TipoServicio.objects.filter(ciudad='Bucaramanga', codigo='1-1').count(), 1)
        precio = PrecioServicio.objects.get(obra=self.ambala, tipo_servicio__codigo='1-1', tipo_servicio__ciudad='Ibagué')
        self.assertEqual(precio.precio, Decimal('5000'))
        # 10-2 se resolvió por nombre de proyecto (JORDAN) aunque el código no coincide
        self.assertTrue(PrecioServicio.objects.filter(obra=self.jordan, precio=Decimal('5500')).exists())
        self.assertIn('Importación guardada', salida)

    def test_es_idempotente_y_dry_run_no_escribe(self):
        self._run()
        antes = PrecioServicio.objects.count()
        salida = self._run()
        self.assertIn('0 nuevos', salida)
        self.assertEqual(PrecioServicio.objects.count(), antes)
        PrecioServicio.objects.all().delete()
        salida = self._run('--dry-run')
        self.assertIn('DRY-RUN', salida)
        self.assertEqual(PrecioServicio.objects.count(), 0)

    def test_no_sobrescribir_conserva_precio_manual(self):
        self._run()
        ps = PrecioServicio.objects.get(obra=self.ambala, tipo_servicio__codigo='1-1', tipo_servicio__ciudad='Ibagué')
        ps.precio = Decimal('1')
        ps.save()
        self._run('--no-sobrescribir')
        ps.refresh_from_db()
        self.assertEqual(ps.precio, Decimal('1'))
        self._run()
        ps.refresh_from_db()
        self.assertEqual(ps.precio, Decimal('5000'))

    def test_obra_manual_y_no_resuelta(self):
        # ya no coincide ni por código ni por nombre de proyecto: cae en 'única obra'
        Obra.objects.filter(codigo_obra='IBA8-1').update(codigo_obra='IBA8-999', nombre='Bodega')
        salida = self._run()
        self.assertIn('única obra de DYCO SAS', salida)
        salida = self._run('--obra', '8-1=IBA10-556')
        self.assertIn('--obra', salida)
        self.assertTrue(PrecioServicio.objects.filter(obra__codigo_obra='IBA10-556', precio=Decimal('5000')).exists())

    def test_mismo_nombre_otro_codigo_conserva_el_del_portal(self):
        # El catálogo de Bucaramanga se cargó con otra numeración ("13-8" -> 1-3-9): el nombre manda
        cat = CategoriaServicio.objects.create(ciudad='Ibagué', codigo='2', nombre='SUELOS')
        humedad = TipoServicio.objects.create(categoria=cat, codigo='2-99', nombre='Humedad')
        salida = self._run()
        self.assertIn('se conserva el código del portal', salida)
        humedad.refresh_from_db()
        self.assertEqual(humedad.codigo, '2-99')
        self.assertFalse(TipoServicio.objects.filter(ciudad='Ibagué', codigo='2-1').exists())
        self.assertTrue(PrecioServicio.objects.filter(obra=self.ambala, tipo_servicio=humedad, precio=Decimal('6000')).exists())

    def test_codigo_ocupado_por_servicio_reclamado_aborta(self):
        # En el portal 2-1 es "Diseño de mezclas" (que en el Excel es 1-2) y el 2-1 del Excel es otro servicio
        cat = CategoriaServicio.objects.create(ciudad='Ibagué', codigo='2', nombre='SUELOS')
        TipoServicio.objects.create(categoria=cat, codigo='2-1', nombre='Diseño de mezclas')
        with self.assertRaises(CommandError):
            self._run()
        self.assertEqual(TipoServicio.objects.filter(ciudad='Ibagué').count(), 1)

    def _activos(self, texto):
        ruta = Path(self.tmp.name) / 'activos.csv'
        ruta.write_text(texto, encoding='utf-8')
        return str(ruta)

    def test_activos_solo_carga_la_lista_y_copia_precios(self):
        dyco = self.ambala.constructora
        segunda = Obra.objects.create(constructora=dyco, nombre='AMBALA ETAPA 2', codigo_obra='IBA8-2')
        ruta = self._activos(
            '# comentario\n'
            'codigo;empresa;proyecto;empresa_portal;obra_portal;precios_de\n'
            '8-1;DYCO;AMBALA;;;F\n'
            '8-2;DYCO;AMBALA ETAPA 2;IBA8;IBA8-2;8-1\n'
            '9-9;OTRA;SIN COLUMNA;;;\n'
        )
        salida = self._run('--activos', ruta)
        self.assertIn('1 columnas del Excel no están en la lista', salida)    # 10-2 (JORDAN) queda fuera
        self.assertIn('9-9', salida)
        self.assertFalse(PrecioServicio.objects.filter(obra=self.jordan).exists())
        precios = lambda o: dict(PrecioServicio.objects.filter(obra=o).values_list('tipo_servicio__codigo', 'precio'))
        self.assertEqual(precios(segunda), precios(self.ambala))
        self.assertEqual(precios(segunda)['1-1'], Decimal('5000'))

    def test_activos_crea_empresa_y_obra_fijadas(self):
        ruta = self._activos(
            'codigo;empresa;proyecto;empresa_portal;obra_portal\n'
            '10-2;JORDAN SAS;JORDAN NUEVO;IBA10B;IBA10B-1\n'
        )
        salida = self._run('--activos', ruta)
        self.assertIn('use --crear-obras', salida)
        self.assertFalse(Constructora.objects.filter(codigo='IBA10B').exists())
        self._run('--activos', ruta, '--crear-obras')
        obra = Obra.objects.get(codigo_obra='IBA10B-1')
        self.assertEqual((obra.constructora.nombre, obra.constructora.ciudad, obra.nombre), ('JORDAN SAS', 'Ibagué', 'JORDAN NUEVO'))
        self.assertTrue(PrecioServicio.objects.filter(obra=obra, precio=Decimal('5500')).exists())
        self.assertFalse(PrecioServicio.objects.filter(obra=self.jordan).exists())

    def test_activos_codigo_de_empresa_viejo_no_duplica(self):
        # La lista dice IBA8B pero la empresa quedó como IBA8 (cambió en WordPress): es la misma obra
        ruta = self._activos('codigo;empresa;proyecto;empresa_portal;obra_portal;precios_de\n8-1;DYCO SAS;AMBALA;IBA8B;IBA8-1;F\n')
        salida = self._run('--activos', ruta, '--crear-obras')
        self.assertIn('la lista decía IBA8B', salida)
        self.assertFalse(Constructora.objects.filter(codigo='IBA8B').exists())
        self.assertEqual(Obra.objects.filter(codigo_obra='IBA8-1').count(), 1)
        self.assertTrue(PrecioServicio.objects.filter(obra=self.ambala, precio=Decimal('5000')).exists())

    def test_activos_obra_de_otra_empresa_no_recibe_precios(self):
        # El código coincide pero la obra es de otra empresa: ni precios ni duplicado
        ruta = self._activos('codigo;empresa;proyecto;empresa_portal;obra_portal;precios_de\n8-1;CONSTRUCTORA ZETA LTDA;X;IBA8;IBA8-1;F\n')
        salida = self._run('--activos', ruta, '--crear-obras')
        self.assertIn('corrija la lista', salida)
        self.assertFalse(PrecioServicio.objects.filter(obra=self.ambala).exists())
        self.assertEqual(Obra.objects.filter(codigo_obra='IBA8-1').count(), 1)

    def test_activos_columna_repetida_usa_la_letra_y_no_mezcla(self):
        # El libro tiene "8-1" en F y en I con listas distintas (como BUC 11-1 en U y BG)
        precios = lambda: dict(PrecioServicio.objects.filter(obra=self.ambala).values_list('tipo_servicio__codigo', 'precio'))
        with self.assertRaisesMessage(CommandError, 'indique en precios_de la letra'):
            self._run('--activos', self._activos('codigo\n8-1\n'))
        self.assertFalse(PrecioServicio.objects.filter(obra=self.ambala).exists())
        self._run('--activos', self._activos('codigo;precios_de\n8-1;I\n'))
        self.assertEqual(precios(), {'1-2': Decimal('350000')})              # solo la columna I
        self._run('--activos', self._activos('codigo;precios_de\n8-1;F\n'))
        self.assertEqual(precios()['1-1'], Decimal('5000'))
        self.assertEqual(precios()['1-2'], Decimal('111'))                   # el de F, no el 350000 de I
        # copiar la lista ya elegida vale; letra inexistente o en columna no repetida, no
        self._run('--activos', self._activos('codigo;precios_de\n8-1;F\n8-2;8-1\n'))
        for texto in ('codigo;precios_de\n8-1;H\n', 'codigo;precios_de\n10-2;H\n', 'codigo;precios_de\n8-2;8-1\n'):
            with self.subTest(texto=texto), self.assertRaises(CommandError):
                self._run('--activos', self._activos(texto))

    def test_activos_mal_armado(self):
        for texto in ('codigo;otra\n8-1;x\n', 'codigo\n8-1\n8-1\n', 'codigo;empresa_portal\n8-1;IBA8\n',
                      'codigo;precios_de\n8-1;10-2\n'):
            with self.subTest(texto=texto), self.assertRaises(CommandError):
                self._run('--activos', self._activos(texto))


class CatalogoPorCiudadTests(TestCase):

    def test_mismo_codigo_en_dos_ciudades(self):
        for ciudad in ('Bucaramanga', 'Ibagué'):
            cat = CategoriaServicio.objects.create(ciudad=ciudad, codigo='1', nombre='CONCRETOS')
            TipoServicio.objects.create(categoria=cat, codigo='1-8', nombre=f'Servicio 1-8 de {ciudad}')
        self.assertEqual(TipoServicio.objects.filter(codigo='1-8').count(), 2)
        self.assertEqual(TipoServicio.objects.get(codigo='1-8', ciudad='Ibagué').nombre, 'Servicio 1-8 de Ibagué')

    def test_servicio_hereda_ciudad_de_su_categoria(self):
        cat = CategoriaServicio.objects.create(ciudad='Ibagué', codigo='2', nombre='SUELOS')
        s = TipoServicio.objects.create(categoria=cat, codigo='2-1', nombre='Humedad')
        self.assertEqual(s.ciudad, 'Ibagué')

    def test_formulario_de_servicio_rechaza_duplicado_solo_en_su_ciudad(self):
        from .forms import TipoServicioForm
        cat_i = CategoriaServicio.objects.create(ciudad='Ibagué', codigo='1', nombre='CONCRETOS')
        cat_b = CategoriaServicio.objects.create(ciudad='Bucaramanga', codigo='1', nombre='CONCRETOS')
        TipoServicio.objects.create(categoria=cat_b, codigo='1-1', nombre='Compresión')
        datos = {'categoria': cat_i.pk, 'codigo': '1-1', 'nombre': 'Compresión', 'norma': ''}
        self.assertTrue(TipoServicioForm(datos, ciudad='Ibagué').is_valid())
        form = TipoServicioForm({**datos, 'categoria': cat_b.pk}, ciudad='Bucaramanga')
        self.assertFalse(form.is_valid())
        self.assertIn('codigo', form.errors)
        # el select de categoría solo ofrece las de la ciudad
        self.assertEqual(list(TipoServicioForm(ciudad='Ibagué').fields['categoria'].queryset), [cat_i])


class ResolverObraTests(TestCase):
    """Cruce de columnas del Excel con obras del sistema (nombres tipo 'IBA 8-1')."""

    @classmethod
    def setUpTestData(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ruta = str(Path(cls.tmp.name) / 'base.xlsx')
        _libro_de_prueba(cls.ruta)
        cls.lectura = leer_lista_precios(cls.ruta)
        cls.sika = Constructora.objects.create(codigo='IBA8', nombre='SIKA', ciudad='Ibagué')
        cls.o81 = Obra.objects.create(constructora=cls.sika, nombre='IBA 8-1', codigo_obra='IBA8-5923')
        cls.asf = Constructora.objects.create(codigo='IBA10', nombre='ASFALTEMOS', ciudad='Ibagué')
        cls.o102 = Obra.objects.create(constructora=cls.asf, nombre='iba10-2', codigo_obra='IBA10-611')
        Obra.objects.create(constructora=cls.asf, nombre='IBA 10-1', codigo_obra='IBA10-612')

    @classmethod
    def tearDownClass(cls):
        try:
            cls.tmp.cleanup()
        finally:
            super().tearDownClass()

    def test_por_nombre_de_obra_con_codigo(self):
        obra, motivo, _ = resolver_obra('Ibagué', '8-1', self.lectura)
        self.assertEqual(obra, self.o81)
        self.assertIn('nombre de obra', motivo)
        obra, motivo, _ = resolver_obra('Ibagué', '10-2', self.lectura)
        self.assertEqual(obra, self.o102)

    def test_unica_obra_solo_si_el_excel_tiene_una_sola_columna(self):
        Obra.objects.filter(pk=self.o81.pk).update(nombre='Bodega')
        obra, motivo, _ = resolver_obra('Ibagué', '8-1', self.lectura, columnas_de_la_empresa=1)
        self.assertEqual(obra, self.o81)
        self.assertIn('supuesto', motivo)
        obra, motivo, _ = resolver_obra('Ibagué', '8-1', self.lectura, columnas_de_la_empresa=9)
        self.assertIsNone(obra)
        self.assertIn('--crear-obras', motivo)

    def test_dos_columnas_no_caen_en_la_misma_obra(self):
        # empresa 10 tiene 2 columnas en un libro con '10-2' y '10-3'; '10-3' no existe -> sin resolver, no a IBA 10-2
        obra, motivo, _ = resolver_obra('Ibagué', '10-3', self.lectura, columnas_de_la_empresa=2)
        self.assertIsNone(obra)

    def test_crear_obras(self):
        out = StringIO()
        call_command('importar_catalogo_excel', self.ruta, '--ciudad', 'Ibagué', '--crear-obras', stdout=out)
        # 8-1 y 10-2 ya existían: no crea nada
        self.assertNotIn('obra(s) creadas', out.getvalue())
        Obra.objects.filter(pk=self.o81.pk).delete()
        out = StringIO()
        call_command('importar_catalogo_excel', self.ruta, '--ciudad', 'Ibagué', '--crear-obras', stdout=out)
        self.assertIn('1 obra(s) creadas', out.getvalue())
        nueva = Obra.objects.get(constructora=self.sika, nombre='AMBALA (IBA 8-1)')
        self.assertEqual(nueva.codigo_obra, 'IBA8-1')
        self.assertTrue(PrecioServicio.objects.filter(obra=nueva).exists())
        # sin --crear-obras y sin obra: queda sin resolver, no se inventa nada
        out = StringIO()
        Obra.objects.filter(pk=nueva.pk).delete()
        call_command('importar_catalogo_excel', self.ruta, '--ciudad', 'Ibagué', '--dry-run', stdout=out)
        self.assertIn('no tiene obras en el sistema', out.getvalue())


class ResolverObraCodigoMandaTests(TestCase):
    """El código de empresa manda sobre la razón social (en WordPress hay razones mal capturadas),
    salvo que la razón social del Excel sea la de OTRA empresa que existe en la sede: ahí se confirma."""

    @classmethod
    def setUpTestData(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ruta = str(Path(cls.tmp.name) / 'base.xlsx')
        _libro_de_prueba(cls.ruta)          # empresa 8 = 'DYCO SAS', empresa 10 = 'ASFALTEMOS'
        cls.lectura = leer_lista_precios(cls.ruta)
        # IBA10 existe pero con OTRA razón social; una constructora ajena se llama 'ASFALTEMOS'
        cls.iba10 = Constructora.objects.create(codigo='IBA10', nombre='AP COELLO', ciudad='Ibagué')
        cls.o = Obra.objects.create(constructora=cls.iba10, nombre='IBA 10-2', codigo_obra='IBA10-9')
        cls.ajena = Constructora.objects.create(codigo='IBA14', nombre='ASFALTEMOS', ciudad='Ibagué')
        cls.o14 = Obra.objects.create(constructora=cls.ajena, nombre='IBA 14-1', codigo_obra='IBA14-1')

    @classmethod
    def tearDownClass(cls):
        try:
            cls.tmp.cleanup()
        finally:
            super().tearDownClass()

    def test_codigo_gana_si_la_razon_social_no_es_de_otra_empresa(self):
        from .importar_excel import SinCrear
        self.ajena.delete()   # 'ASFALTEMOS' no existe aparte: la razón mal capturada de IBA10 no estorba
        obra, motivo, cand = resolver_obra('Ibagué', '10-2', self.lectura)
        self.assertEqual(obra, self.o)
        self.assertIn('⚠', motivo)
        self.assertNotIsInstance(cand, SinCrear)

    def test_codigo_reutilizado_se_confirma_con_obra(self):
        from .importar_excel import SinCrear
        obra, motivo, cand = resolver_obra('Ibagué', '10-2', self.lectura)
        self.assertIsNone(obra)
        self.assertIn('IBA14', motivo)
        self.assertIsInstance(cand, SinCrear)
        self.assertIn(self.o14, cand)
        obra, motivo, _ = resolver_obra('Ibagué', '10-2', self.lectura, overrides={'10-2': 'IBA10-9'})
        self.assertEqual(obra, self.o)
        # --crear-obras no inventa nada mientras no se confirme
        out = StringIO()
        call_command('importar_catalogo_excel', self.ruta, '--ciudad', 'Ibagué', '--crear-obras', stdout=out)
        self.assertIn('✗   10-2', out.getvalue())
        self.assertFalse(Obra.objects.filter(codigo_obra__startswith='IBA10-10').exists())

    def test_razon_social_solo_si_no_hay_codigo(self):
        Constructora.objects.filter(codigo='IBA10').update(codigo='IBA77')
        # sin código IBA10, 'ASFALTEMOS' lleva a IBA14; con 2 columnas en el Excel no aplica "única obra"
        obra, motivo, candidatas = resolver_obra('Ibagué', '10-2', self.lectura, columnas_de_la_empresa=2)
        self.assertIsNone(obra)
        self.assertEqual([c.codigo_obra for c in candidatas], ['IBA14-1'])

    def test_sufijo_de_codigo_reutilizado_cuenta(self):
        self.ajena.delete()
        Constructora.objects.filter(codigo='IBA10').update(codigo='IBA10B')
        obra, motivo, _ = resolver_obra('Ibagué', '10-2', self.lectura)
        self.assertEqual(obra, self.o)

    def test_dos_obras_con_el_mismo_codigo_las_decide_la_razon_social(self):
        from .importar_excel import SinCrear
        # BUC25-2 en BUC25 (URBACOLOMBIA) y en BUC25B (FINANCIAL): el Excel dice FINANCIAL -> BUC25B
        a = Constructora.objects.create(codigo='IBA8', nombre='URBACOLOMBIA SAS', ciudad='Ibagué')
        b = Constructora.objects.create(codigo='IBA8B', nombre='DYCO S.A.S', ciudad='Ibagué')
        oa = Obra.objects.create(constructora=a, nombre='UIS', codigo_obra='IBA8-1')
        ob = Obra.objects.create(constructora=b, nombre='LIVING', codigo_obra='IBA8-1')
        obra, motivo, _ = resolver_obra('Ibagué', '8-1', self.lectura)   # Excel: empresa 8 = DYCO SAS
        self.assertEqual(obra, ob)
        Constructora.objects.filter(pk=b.pk).update(nombre='OTRA COSA')   # ya nadie coincide: no se asigna
        obra, motivo, cand = resolver_obra('Ibagué', '8-1', self.lectura)
        self.assertIsNone(obra)
        self.assertIsInstance(cand, SinCrear)
        self.assertEqual(set(cand), {oa, ob})


class IntegridadFacturacionTests(TestCase):
    """Doble clic, conexiones cortadas y cambios cruzados: nada se duplica ni se descuadra."""

    @classmethod
    def setUpTestData(cls):
        cls.staff = UsuarioBase.objects.create_user('admin_int', password='clave-de-prueba', es_geolab=True)
        FuncionarioGeolab.objects.create(user=cls.staff, area='admin')
        cls.c = Constructora.objects.create(nombre='Buc SAS', codigo='B1', ciudad='Bucaramanga')
        cls.obra = Obra.objects.create(nombre='Obra Buc', codigo_obra='B1-1', constructora=cls.c)
        cat = CategoriaServicio.objects.create(ciudad='Bucaramanga', codigo='1', nombre='CONCRETOS')
        cls.srv = TipoServicio.objects.create(categoria=cat, codigo='1-1', nombre='Compresión')
        cls.srv2 = TipoServicio.objects.create(categoria=cat, codigo='1-2', nombre='Flexión')
        PrecioServicio.objects.create(obra=cls.obra, tipo_servicio=cls.srv, precio=1000)
        PrecioServicio.objects.create(obra=cls.obra, tipo_servicio=cls.srv2, precio=None)
        Impuesto.objects.create(nombre='IVA', porcentaje='19.00')

    def setUp(self):
        self.client.login(username='admin_int', password='clave-de-prueba')
        session = self.client.session
        session[SESSION_KEY] = 'Bucaramanga'
        session.save()
        self.pdf = mock.patch('facturacion.views._generar_pdf_factura')
        self.pdf.start()
        self.addCleanup(self.pdf.stop)

    def _registro(self, **extra):
        datos = dict(obra=self.obra, tipo_servicio=self.srv, fecha_realizacion='2026-09-10',
                     cantidad=2, numero_informe='INF-1', precio_unitario_congelado=1000, creado_por=self.staff)
        datos.update(extra)
        return RegistroServicio.objects.create(**datos)

    def _finalizar(self, ids):
        return self.client.post(reverse('finalizar_factura'), {
            'obra_id': self.obra.pk, 'fecha_inicio': '2026-09-01', 'fecha_fin': '2026-09-30',
            'registro_ids': [str(i) for i in ids],
        })

    def test_doble_envio_no_crea_dos_facturas(self):
        r = self._registro()
        r1 = self._finalizar([r.pk])
        self.assertEqual(Factura.objects.count(), 1)
        self.assertRedirects(r1, reverse('repositorio_facturas_obra', args=[self.obra.pk]), fetch_redirect_response=False)
        r2 = self._finalizar([r.pk])    # el segundo clic llega con los mismos ids
        self.assertEqual(Factura.objects.count(), 1)
        self.assertRedirects(r2, reverse('repositorio_facturas_obra', args=[self.obra.pk]), fetch_redirect_response=False)
        f = Factura.objects.get()
        self.assertEqual((f.registros.count(), f.subtotal, f.monto_iva, f.total), (1, 2000, 380, 2380))

    def test_vista_previa_desactualizada_no_factura(self):
        a = self._registro()
        b = self._registro(numero_informe='INF-2')    # registrado después de la vista previa
        r = self._finalizar([a.pk])
        self.assertEqual(Factura.objects.count(), 0)
        self.assertIn('fecha_inicio=2026-09-01', r.url)
        a.refresh_from_db(); b.refresh_from_db()
        self.assertIsNone(a.factura_id)
        self.assertIsNone(b.factura_id)

    def test_anular_pagada_requiere_volver_a_pendiente(self):
        r = self._registro()
        self._finalizar([r.pk])
        f = Factura.objects.get()
        self.client.post(reverse('marcar_factura_pagada', args=[f.pk]))
        self.client.post(reverse('anular_factura', args=[f.pk]))
        f.refresh_from_db()
        self.assertEqual(f.estado, 'PAGADA')
        self.assertEqual(f.registros.count(), 1)
        self.client.post(reverse('marcar_factura_pendiente', args=[f.pk]))
        self.client.post(reverse('anular_factura', args=[f.pk]))
        f.refresh_from_db(); r.refresh_from_db()
        self.assertEqual(f.estado, 'ANULADA')
        self.assertIsNone(r.factura_id)

    def test_editar_conserva_precio_congelado_y_no_pone_cero(self):
        r = self._registro()
        PrecioServicio.objects.filter(obra=self.obra, tipo_servicio=self.srv).update(precio=5000)
        datos = {'obra': self.obra.pk, 'tipo_servicio': self.srv.pk, 'fecha_realizacion': '2026-09-10',
                 'numero_informe': 'INF-1 corregido', 'cantidad': 3}
        self.client.post(reverse('editar_registro_facturacion', args=[r.pk]), datos)
        r.refresh_from_db()
        self.assertEqual((r.precio_unitario_congelado, r.cantidad, r.subtotal), (1000, 3, 3000))
        # cambiar a un servicio sin precio en la obra: no se guarda
        datos['tipo_servicio'] = self.srv2.pk
        resp = self.client.post(reverse('editar_registro_facturacion', args=[r.pk]), datos)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'no tiene precio')
        r.refresh_from_db()
        self.assertEqual((r.tipo_servicio_id, r.precio_unitario_congelado), (self.srv.pk, 1000))

    def _crear(self, servicios, envio_id='11111111-2222-4333-8444-555555555555', fecha='2026-09-10'):
        return self.client.post(reverse('crear_registro_facturacion'), data=json.dumps({
            'obra_id': self.obra.pk, 'fecha_realizacion': fecha, 'servicios': servicios, 'envio_id': envio_id,
        }), content_type='application/json')

    def test_registro_reintentado_no_se_duplica_y_es_todo_o_nada(self):
        linea = {'tipo_servicio_id': self.srv.pk, 'numero_informe': 'INF-9', 'cantidad': 2}
        r = self._crear([linea])
        self.assertEqual(r.json()['status'], 'success')
        self.assertEqual(RegistroServicio.objects.count(), 1)
        r = self._crear([linea])    # se cortó la conexión y el usuario volvió a dar Guardar
        self.assertTrue(r.json()['repetido'])
        self.assertEqual(RegistroServicio.objects.count(), 1)
        # una línea mala (cantidad 0) tumba todo el envío
        r = self._crear([dict(linea, numero_informe='INF-10'), dict(linea, cantidad=0)], envio_id=None)
        self.assertEqual(r.status_code, 400)
        self.assertIn('cantidad debe ser 1', r.json()['message'])
        self.assertEqual(RegistroServicio.objects.count(), 1)
        r = self._crear([linea], envio_id=None, fecha='2099-01-01')
        self.assertEqual(r.status_code, 400)
        # sesión vencida: JSON, no la página de login
        self.client.logout()
        r = self._crear([linea])
        self.assertEqual(r.status_code, 401)
        self.assertTrue(r.json()['sesion'])

    def test_seed_no_corre_en_produccion(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError
        from django.test import override_settings
        with override_settings(DEBUG=False), self.assertRaises(CommandError):
            call_command('seed_facturacion')

    def test_iva_duplicado_o_ausente_no_rompe_la_vista_previa(self):
        self._registro()
        Impuesto.objects.create(nombre='iva', porcentaje='5.00')
        r = self.client.get(reverse('generar_factura'), {'obra': self.obra.pk, 'fecha_inicio': '2026-09-01', 'fecha_fin': '2026-09-30'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['iva_porcentaje'], Decimal('19.00'))
        Impuesto.objects.update(activo=False)
        r = self.client.get(reverse('generar_factura'), {'obra': self.obra.pk, 'fecha_inicio': '2026-09-01', 'fecha_fin': '2026-09-30'})
        self.assertFalse(r.context['hay_iva'])
        self.assertContains(r, 'sin IVA')

    def test_api_precio_cero_y_otra_sede(self):
        PrecioServicio.objects.filter(obra=self.obra, tipo_servicio=self.srv).update(precio=0)
        r = self.client.get(reverse('api_get_precio'), {'obra_id': self.obra.pk, 'tiposervicio_id': self.srv.pk})
        self.assertEqual(r.json()['precio'], '0.00')
        session = self.client.session
        session[SESSION_KEY] = 'Bogotá'
        session.save()
        r = self.client.get(reverse('api_get_precio'), {'obra_id': self.obra.pk, 'tiposervicio_id': self.srv.pk})
        self.assertIsNone(r.json()['precio'])

    def test_no_cambiar_ciudad_de_empresa_con_facturas_ni_categoria_7_con_registros(self):
        from core.forms import ConstructoraForm
        from .forms import CategoriaServicioForm
        self._registro()
        form = ConstructoraForm({'nombre': 'Buc SAS', 'ciudad': 'Bogotá', 'numero_codigo': '1', 'nit': ''}, instance=self.c)
        self.assertFalse(form.is_valid())
        self.assertIn('ciudad', form.errors)
        cat = self.srv.categoria
        form = CategoriaServicioForm({'codigo': '7', 'nombre': 'CONCRETOS'}, instance=cat)
        self.assertFalse(form.is_valid())
        self.assertIn('transporte', form.errors['codigo'][0])


class EditarIvaFacturaTests(TestCase):
    """Corregir qué viajes de transporte llevan IVA en una factura ya generada."""

    @classmethod
    def setUpTestData(cls):
        cls.staff = UsuarioBase.objects.create_user('admin_iva', password='clave-de-prueba', es_geolab=True)
        FuncionarioGeolab.objects.create(user=cls.staff, area='admin')
        cls.c = Constructora.objects.create(nombre='Buc SAS', codigo='B1', ciudad='Bucaramanga')
        cls.obra = Obra.objects.create(nombre='Obra Buc', codigo_obra='B1-1', constructora=cls.c)
        lab = CategoriaServicio.objects.create(ciudad='Bucaramanga', codigo='1', nombre='CONCRETOS')
        trans = CategoriaServicio.objects.create(ciudad='Bucaramanga', codigo='7', nombre='TRANSPORTE')
        cls.srv = TipoServicio.objects.create(categoria=lab, codigo='1-1', nombre='Compresión')
        cls.viaje = TipoServicio.objects.create(categoria=trans, codigo='7-1', nombre='Viaje')
        Impuesto.objects.create(nombre='IVA', porcentaje='19.00')

    def setUp(self):
        self.client.login(username='admin_iva', password='clave-de-prueba')
        session = self.client.session
        session[SESSION_KEY] = 'Bucaramanga'
        session.save()
        self.pdf = mock.patch('facturacion.views._generar_pdf_factura')
        self.pdf_mock = self.pdf.start()
        self.addCleanup(self.pdf.stop)
        reg = lambda srv, precio, inf: RegistroServicio.objects.create(
            obra=self.obra, tipo_servicio=srv, fecha_realizacion='2026-09-10', cantidad=1,
            numero_informe=inf, precio_unitario_congelado=precio, creado_por=self.staff)
        self.lab = reg(self.srv, 1000, 'INF-1')
        self.v1 = reg(self.viaje, 200, 'T-1')
        self.v2 = reg(self.viaje, 300, 'T-2')

    def _generar(self, con_iva=()):
        self.client.post(reverse('finalizar_factura'), {
            'obra_id': self.obra.pk, 'fecha_inicio': '2026-09-01', 'fecha_fin': '2026-09-30',
            'registro_ids': [str(r.pk) for r in (self.lab, self.v1, self.v2)],
            'transporte_con_iva': [str(r.pk) for r in con_iva],
        })
        return Factura.objects.get()

    def _corregir(self, f, con_iva):
        return self.client.post(reverse('editar_iva_factura', args=[f.pk]),
                                {'transporte_con_iva': [str(r.pk) for r in con_iva]})

    def test_generar_guarda_porcentaje_y_que_lleva_iva(self):
        f = self._generar(con_iva=[self.v2])
        self.assertEqual((f.subtotal, f.monto_iva, f.total, f.iva_porcentaje), (1500, 247, 1747, Decimal('19.00')))
        self.lab.refresh_from_db(); self.v1.refresh_from_db(); self.v2.refresh_from_db()
        self.assertEqual((self.lab.lleva_iva, self.v1.lleva_iva, self.v2.lleva_iva), (True, False, True))

    def test_corregir_recalcula_conserva_numero_y_regenera_pdf(self):
        f = self._generar()                                   # se olvidó marcar el transporte
        self.assertEqual((f.monto_iva, f.total), (190, 1690))
        r = self.client.get(reverse('editar_iva_factura', args=[f.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context['seguro'])
        self.assertEqual(r.context['con_iva'], set())
        self.pdf_mock.reset_mock()
        r = self._corregir(f, [self.v1, self.v2])
        self.assertRedirects(r, reverse('repositorio_facturas_obra', args=[self.obra.pk]), fetch_redirect_response=False)
        f.refresh_from_db()
        self.assertEqual(Factura.objects.count(), 1)
        self.assertEqual((f.subtotal, f.monto_iva, f.total, f.iva_transporte_facturado), (1500, 285, 1785, True))
        self.assertEqual(f.modificada_por, self.staff)
        self.assertTrue(self.pdf_mock.called)
        # desmarcar uno y usar el % de la factura aunque el IVA de hoy cambie
        Impuesto.objects.update(porcentaje='5.00')
        self._corregir(f, [self.v1])
        f.refresh_from_db()
        self.assertEqual((f.monto_iva, f.total), (228, 1728))
        self.v2.refresh_from_db()
        self.assertFalse(self.v2.lleva_iva)

    def test_pagada_anulada_y_ajenos_no_se_tocan(self):
        f = self._generar()
        self.client.post(reverse('marcar_factura_pagada', args=[f.pk]))
        self._corregir(f, [self.v1])
        f.refresh_from_db()
        self.assertEqual(f.monto_iva, 190)
        self.client.post(reverse('marcar_factura_pendiente', args=[f.pk]))
        self._corregir(f, [self.lab])                         # un registro que no es transporte
        f.refresh_from_db()
        self.assertEqual(f.monto_iva, 190)
        self.client.post(reverse('anular_factura', args=[f.pk]))
        self._corregir(f, [self.v1])
        f.refresh_from_db()
        self.assertEqual((f.estado, f.monto_iva), ('ANULADA', 190))
        self.v1.refresh_from_db()
        self.assertIsNone(self.v1.lleva_iva)                  # quedó libre para volver a facturar

    def test_factura_vieja_deduce_los_viajes_con_iva(self):
        f = self._generar(con_iva=[self.v2])
        # Como quedaban antes de la migración 0006: sin % ni marca por registro
        Factura.objects.filter(pk=f.pk).update(iva_porcentaje=None)
        RegistroServicio.objects.filter(pk__in=[self.v1.pk, self.v2.pk]).update(lleva_iva=None)
        r = self.client.get(reverse('editar_iva_factura', args=[f.pk]))
        self.assertTrue(r.context['seguro'])
        self.assertEqual(r.context['con_iva'], {self.v2.pk})
        self.assertEqual(r.context['iva_porcentaje'], Decimal('19.00'))
        self.assertContains(self.client.get(reverse('repositorio_facturas_obra', args=[self.obra.pk])),
                            reverse('editar_iva_factura', args=[f.pk]))


class EditarFacturaTests(TestCase):
    """Edición completa de una factura: solo superusuarios, conserva el número y recalcula todo."""

    @classmethod
    def setUpTestData(cls):
        cls.staff = UsuarioBase.objects.create_user('admin_ef', password='clave-de-prueba', es_geolab=True)
        FuncionarioGeolab.objects.create(user=cls.staff, area='admin')
        cls.jefe = UsuarioBase.objects.create_user('super_ef', password='clave-de-prueba', es_geolab=True, is_superuser=True)
        FuncionarioGeolab.objects.create(user=cls.jefe, area='admin')
        cls.c = Constructora.objects.create(nombre='Buc SAS', codigo='B1', ciudad='Bucaramanga')
        cls.obra = Obra.objects.create(nombre='Obra Buc', codigo_obra='B1-1', constructora=cls.c)
        lab = CategoriaServicio.objects.create(ciudad='Bucaramanga', codigo='1', nombre='CONCRETOS')
        trans = CategoriaServicio.objects.create(ciudad='Bucaramanga', codigo='7', nombre='TRANSPORTE')
        cls.srv = TipoServicio.objects.create(categoria=lab, codigo='1-1', nombre='Compresión')
        cls.viaje = TipoServicio.objects.create(categoria=trans, codigo='7-1', nombre='Viaje')
        Impuesto.objects.create(nombre='IVA', porcentaje='19.00')

    def _entrar(self, usuario):
        self.client.login(username=usuario, password='clave-de-prueba')
        session = self.client.session
        session[SESSION_KEY] = 'Bucaramanga'
        session.save()

    def _reg(self, srv, precio, inf, cantidad=1):
        return RegistroServicio.objects.create(
            obra=self.obra, tipo_servicio=srv, fecha_realizacion='2026-09-10', cantidad=cantidad,
            numero_informe=inf, precio_unitario_congelado=precio, creado_por=self.staff)

    def setUp(self):
        self.pdf = mock.patch('facturacion.views._generar_pdf_factura')
        self.pdf_mock = self.pdf.start()
        self.addCleanup(self.pdf.stop)
        self._entrar('super_ef')
        self.lab = self._reg(self.srv, 1000, 'INF-1')
        self.lab2 = self._reg(self.srv, 500, 'INF-2')
        self.v1 = self._reg(self.viaje, 200, 'T-1')
        self.client.post(reverse('finalizar_factura'), {
            'obra_id': self.obra.pk, 'fecha_inicio': '2026-09-01', 'fecha_fin': '2026-09-30',
            'registro_ids': [str(r.pk) for r in (self.lab, self.lab2, self.v1)],
        })
        self.f = Factura.objects.get()          # 1700 + IVA 285 = 1985
        self.url = reverse('editar_factura', args=[self.f.pk])

    def _datos(self, **cambios):
        datos = {'fecha_emision': '2026-10-01', 'fecha_inicio': '2026-09-01', 'fecha_fin': '2026-09-30',
                 'registro_ids': [str(r.pk) for r in (self.lab, self.lab2, self.v1)]}
        for r in (self.lab, self.lab2, self.v1):
            datos.update({f'fecha_{r.pk}': '2026-09-10', f'informe_{r.pk}': r.numero_informe,
                          f'cantidad_{r.pk}': str(r.cantidad), f'precio_{r.pk}': str(r.precio_unitario_congelado)})
        datos.update(cambios)
        return datos

    def test_solo_superusuario_ve_el_lapiz_y_edita(self):
        repo = reverse('repositorio_facturas_obra', args=[self.obra.pk])
        self.assertContains(self.client.get(repo), self.url)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self._entrar('admin_ef')                # staff administrativo, sin superusuario
        self.assertNotContains(self.client.get(repo), self.url)
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.post(self.url, self._datos(**{f'cantidad_{self.lab.pk}': '9'}))
        self.f.refresh_from_db(); self.lab.refresh_from_db()
        self.assertEqual((self.f.total, self.lab.cantidad, self.f.modificada_por), (1985, 1, None))

    def test_edita_todo_y_conserva_el_numero(self):
        extra = self._reg(self.viaje, 300, 'T-2')                  # pendiente de la obra, se agrega con IVA
        self.pdf_mock.reset_mock()
        r = self.client.post(self.url, self._datos(**{
            'fecha_inicio': '2026-09-05', 'fecha_fin': '2026-10-05',
            f'cantidad_{self.lab.pk}': '3', f'precio_{self.lab.pk}': '1200.50', f'informe_{self.lab.pk}': 'INF-1A',
            f'fecha_{self.lab.pk}': '2026-09-12',
            f'quitar_{self.lab2.pk}': '1',
            f'agregar_{extra.pk}': '1', f'iva_{extra.pk}': '1',
        }))
        self.assertRedirects(r, reverse('repositorio_facturas_obra', args=[self.obra.pk]), fetch_redirect_response=False)
        f = Factura.objects.get()
        self.assertEqual(f.pk, self.f.pk)
        # 3 x 1200,50 = 3601,50 · viaje 200 sin IVA · viaje 300 con IVA -> base 3901,50 x 19 % = 741,29 (a centavos)
        self.assertEqual((f.subtotal, f.monto_iva, f.total), (Decimal('4101.50'), Decimal('741.29'), Decimal('4842.79')))
        self.assertEqual((str(f.fecha_emision), str(f.fecha_inicio_periodo), str(f.fecha_fin_periodo)),
                         ('2026-10-01', '2026-09-05', '2026-10-05'))
        self.assertEqual((f.modificada_por, f.iva_transporte_facturado), (self.jefe, True))
        self.lab.refresh_from_db(); self.lab2.refresh_from_db(); extra.refresh_from_db(); self.v1.refresh_from_db()
        self.assertEqual((self.lab.numero_informe, self.lab.cantidad, self.lab.subtotal, str(self.lab.fecha_realizacion)),
                         ('INF-1A', 3, Decimal('3601.50'), '2026-09-12'))
        self.assertEqual((self.lab2.factura_id, self.lab2.lleva_iva), (None, None))     # quedó pendiente, no se borró
        self.assertEqual((extra.factura_id, extra.lleva_iva, self.v1.lleva_iva), (f.pk, True, False))
        self.assertTrue(self.pdf_mock.called)

    def test_errores_no_guardan_nada(self):
        casos = [
            {f'cantidad_{self.lab.pk}': '0'},
            {f'precio_{self.lab.pk}': 'abc'},
            {f'informe_{self.lab.pk}': '  '},
            {'fecha_inicio': '2026-10-01', 'fecha_fin': '2026-09-01'},
            {f'quitar_{r.pk}': '1' for r in (self.lab, self.lab2, self.v1)},       # quedaría vacía
            {'registro_ids': [str(self.lab.pk)]},                                  # pantalla desactualizada
        ]
        for cambios in casos:
            self.client.post(self.url, self._datos(**dict(cambios, **{f'cantidad_{self.lab2.pk}': '7'})))
            self.f.refresh_from_db(); self.lab2.refresh_from_db()
            self.assertEqual((self.f.total, self.lab2.cantidad, self.f.registros.count()), (1985, 1, 3), cambios)
        r = self.client.post(self.url, self._datos(**{f'cantidad_{self.lab.pk}': '0'}))
        self.assertContains(r, 'No se guardó nada')

    def test_pagada_se_edita_con_aviso_y_anulada_no(self):
        self.client.post(reverse('marcar_factura_pagada', args=[self.f.pk]))
        self.assertContains(self.client.get(self.url), 'ya no coincidirá')
        self.client.post(self.url, self._datos(**{f'cantidad_{self.lab.pk}': '2'}))
        self.f.refresh_from_db()
        self.assertEqual((self.f.estado, self.f.total), ('PAGADA', 3175))               # 2700 x 1,19 - viaje sin IVA
        self.client.post(reverse('marcar_factura_pendiente', args=[self.f.pk]))
        self.client.post(reverse('anular_factura', args=[self.f.pk]))
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.post(self.url, self._datos(**{f'cantidad_{self.lab.pk}': '5'}))
        self.lab.refresh_from_db()
        self.assertEqual(self.lab.cantidad, 2)


class GuardarPrecioObraTests(TestCase):
    """El chulito de cada fila de la lista de precios: un precio por solicitud, sin pisar a otros."""

    @classmethod
    def setUpTestData(cls):
        cls.staff = UsuarioBase.objects.create_user('precios_staff', password='clave-de-prueba', es_geolab=True)
        FuncionarioGeolab.objects.create(user=cls.staff, area='admin')
        cls.c_buc = Constructora.objects.create(nombre='CAG S.A.S', codigo='BUC11', ciudad='Bucaramanga')
        cls.c_bog = Constructora.objects.create(nombre='Bog SAS', codigo='BOG1', ciudad='Bogotá')
        cls.obra = Obra.objects.create(nombre='CASA PROVENZA', codigo_obra='BUC11-1', constructora=cls.c_buc)
        cls.otra = Obra.objects.create(nombre='Otra', codigo_obra='BUC11-2', constructora=cls.c_buc)
        cls.o_bog = Obra.objects.create(nombre='Obra Bog', codigo_obra='BOG1-1', constructora=cls.c_bog)
        cat = CategoriaServicio.objects.create(ciudad='Bucaramanga', codigo='2', nombre='SUELOS')
        cls.srv = TipoServicio.objects.create(categoria=cat, codigo='2-1', nombre='Contenido de humedad')
        cls.srv2 = TipoServicio.objects.create(categoria=cat, codigo='2-4', nombre='Proctor')

    def setUp(self):
        self.client.login(username='precios_staff', password='clave-de-prueba')
        s = self.client.session
        s[SESSION_KEY] = 'Bucaramanga'
        s.save()
        self.p = PrecioServicio.objects.create(obra=self.obra, tipo_servicio=self.srv)
        self.p_otra = PrecioServicio.objects.create(obra=self.otra, tipo_servicio=self.srv)

    def _post(self, precio_pk=None, obra_pk=None, cliente=None, **datos):
        url = reverse('guardar_precio_obra', args=[obra_pk or self.obra.pk, precio_pk or self.p.pk])
        cuerpo = datos.pop('_crudo', None) or json.dumps(datos)
        return (cliente or self.client).post(url, cuerpo, content_type='application/json')

    def _valor(self, p=None):
        (p or self.p).refresh_from_db()
        return (p or self.p).precio

    def test_guarda_y_responde_con_miles(self):
        r = self._post(precio='18500', anterior=None)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {'status': 'ok', 'valor': '18500.00', 'texto': '18.500', 'con_precio': 1})
        self.assertEqual(self._valor(), Decimal('18500'))
        r = self._post(precio='6750.5', anterior='18500.00')          # decimales
        self.assertEqual((r.json()['valor'], r.json()['texto']), ('6750.50', '6.750,50'))
        r = self._post(precio='1234567', anterior='6750.50')
        self.assertEqual(r.json()['texto'], '1.234.567')

    def test_entero_json_y_mismo_valor_dos_veces(self):
        self.assertEqual(self._post(precio=18500, anterior=None).status_code, 200)
        r = self._post(precio='18500', anterior='18500')               # doble clic / reintento: idempotente
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self._valor(), Decimal('18500'))

    def test_quitar_precio(self):
        self.p.precio = Decimal('100')
        self.p.save()
        for vacio in (None, '', '   '):
            with self.subTest(vacio=vacio):
                self.p.precio = Decimal('100')
                self.p.save()
                r = self._post(precio=vacio, anterior='100')
                self.assertEqual(r.json()['valor'], '')
                self.assertIsNone(self._valor())

    def test_conflicto_no_sobrescribe(self):
        # La pantalla cree que no hay precio, pero otra persona ya guardó 20.000
        self.p.precio = Decimal('20000')
        self.p.save()
        r = self._post(precio='18500', anterior=None)
        self.assertEqual(r.status_code, 409)
        self.assertEqual((r.json()['valor'], r.json()['texto']), ('20000.00', '20.000'))
        self.assertEqual(self._valor(), Decimal('20000'))
        # con el valor actual como `anterior`, el reemplazo es deliberado y pasa
        self.assertEqual(self._post(precio='18500', anterior='20000.00').status_code, 200)
        self.assertEqual(self._valor(), Decimal('18500'))

    def test_valores_invalidos_no_tocan_la_base(self):
        self.p.precio = Decimal('100')
        self.p.save()
        for malo in ('18.500', '18,500', '-5', '1e5', 'abc', '12.345', '99999999999', 'NaN', 'Infinity',
                     12.5, True, [1], {'x': 1}, '0x10', ' 1 2 '):
            with self.subTest(malo=malo):
                r = self._post(precio=malo, anterior='100')
                self.assertEqual(r.status_code, 400)
                self.assertEqual(r.json()['status'], 'error')
                self.assertEqual(self._valor(), Decimal('100'))

    def test_solicitudes_mal_formadas(self):
        for crudo in ('no es json', '[]', '"18500"', json.dumps({'precio': '1'}), json.dumps({'anterior': None}),
                      json.dumps({'precio': '1', 'anterior': 'abc'})):
            with self.subTest(crudo=crudo):
                self.assertEqual(self._post(_crudo=crudo).status_code, 400)
        self.assertIsNone(self._valor())

    def test_no_toca_precios_de_otra_obra_ni_de_otra_sede(self):
        # precio de OTRA obra con la url de esta obra -> 404, sin cambios
        self.assertEqual(self._post(precio_pk=self.p_otra.pk, precio='1', anterior=None).status_code, 404)
        self.assertIsNone(self._valor(self.p_otra))
        # obra de Bogotá con la sede Bucaramanga activa -> 404
        p_bog = PrecioServicio.objects.create(obra=self.o_bog, tipo_servicio=self.srv)
        self.assertEqual(self._post(obra_pk=self.o_bog.pk, precio_pk=p_bog.pk, precio='1', anterior=None).status_code, 404)
        self.assertIsNone(self._valor(p_bog))
        self.assertEqual(self._post(precio_pk=999999, precio='1', anterior=None).status_code, 404)

    def test_metodo_sesion_permisos_y_csrf(self):
        url = reverse('guardar_precio_obra', args=[self.obra.pk, self.p.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        from django.test import Client
        anonimo = Client()
        r = self._post(cliente=anonimo, precio='1', anterior=None)
        self.assertEqual((r.status_code, r.json()['sesion']), (401, True))
        cliente = UsuarioBase.objects.create_user('cliente_x', password='clave-de-prueba', es_cliente=True)
        otro = Client()
        otro.force_login(cliente)
        self.assertEqual(self._post(cliente=otro, precio='1', anterior=None).status_code, 403)
        # sin sede elegida: JSON, no redirección
        sin_sede = Client()
        sin_sede.force_login(self.staff)
        r = self._post(cliente=sin_sede, precio='1', anterior=None)
        self.assertEqual(r.status_code, 403)
        self.assertIsNone(self._valor())
        # CSRF: sin token se rechaza; con el token de la página, pasa
        estricto = Client(enforce_csrf_checks=True)
        estricto.force_login(self.staff)
        s = estricto.session
        s[SESSION_KEY] = 'Bucaramanga'
        s.save()
        self.assertEqual(self._post(cliente=estricto, precio='1', anterior=None).status_code, 403)
        pagina = estricto.get(reverse('gestionar_precios_obra', args=[self.obra.pk]))
        token = pagina.content.decode().split('data-csrf="')[1].split('"')[0]
        r = estricto.post(url, json.dumps({'precio': '1', 'anterior': None}), content_type='application/json',
                          HTTP_X_CSRFTOKEN=token)
        self.assertEqual(r.status_code, 200)

    def test_pantalla_muestra_miles_y_resalta_los_que_tienen_precio(self):
        self.p.precio = Decimal('18500')
        self.p.save()
        r = self.client.get(reverse('gestionar_precios_obra', args=[self.obra.pk]))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('value="18.500"', html)
        self.assertIn('data-guardado="18500.00"', html)
        self.assertEqual(html.count('lp-fila con-precio'), 1)            # 2-1 sí, 2-4 (creado al abrir) no
        self.assertIn('<strong id="lp-con-precio">1</strong> de 2', html)
        self.assertNotIn('Guardar Precios', html)                         # ya no hay formulario al final


class PantallasFacturacionTests(TestCase):
    """Histórico robusto, avisos visibles en todo el módulo y formato de pesos."""

    @classmethod
    def setUpTestData(cls):
        cls.staff = UsuarioBase.objects.create_user('pantallas_staff', password='clave-de-prueba', es_geolab=True)
        FuncionarioGeolab.objects.create(user=cls.staff, area='admin')
        c = Constructora.objects.create(nombre='Buc SAS', codigo='BUC1', ciudad='Bucaramanga')
        cls.obra = Obra.objects.create(nombre='Torre 1', codigo_obra='BUC1-1', constructora=c)
        cat = CategoriaServicio.objects.create(ciudad='Bucaramanga', codigo='1', nombre='CONCRETOS')
        cls.srv = TipoServicio.objects.create(categoria=cat, codigo='1-1', nombre='Compresión de cilindros 4"')
        for i in range(30):
            RegistroServicio.objects.create(obra=cls.obra, tipo_servicio=cls.srv, fecha_realizacion='2026-09-01',
                                            numero_informe=f'INF {i}', cantidad=2, precio_unitario_congelado=6750,
                                            creado_por=cls.staff)

    def setUp(self):
        self.client.login(username='pantallas_staff', password='clave-de-prueba')
        s = self.client.session
        s[SESSION_KEY] = 'Bucaramanga'
        s.save()

    def test_historico_ignora_filtros_malos_y_suma(self):
        url = reverse('historico_facturacion')
        for malo in ({'fecha_inicio': 'abc'}, {'fecha_fin': '2026-13-45'}, {'constructora': 'x'}, {'obra': '1;drop'}):
            with self.subTest(malo=malo):
                self.assertEqual(self.client.get(url, malo).status_code, 200)
        r = self.client.get(url, {'obra': self.obra.pk})
        self.assertEqual(r.context['totales']['total'], Decimal('405000'))          # 30 x 2 x 6.750
        self.assertEqual(r.context['totales']['n_pendientes'], 30)
        self.assertContains(r, '$ 405.000')

    def test_paginacion_conserva_filtros(self):
        r = self.client.get(reverse('historico_facturacion'), {'obra': self.obra.pk, 'page': 1})
        self.assertContains(r, f'?obra={self.obra.pk}&page=2')
        self.assertNotContains(r, 'page=1&page')

    def test_avisos_se_ven_en_la_pantalla_de_destino(self):
        registro = RegistroServicio.objects.first()
        factura = Factura.objects.create(constructora=self.obra.constructora, obra=self.obra, fecha_inicio_periodo='2026-09-01',
                                         fecha_fin_periodo='2026-09-30', subtotal=100, monto_iva=19, total=119)
        registro.factura = factura
        registro.save()
        # eliminar un registro facturado redirige al histórico con un error: antes no se mostraba
        r = self.client.post(reverse('eliminar_registro_facturacion', args=[registro.pk]), follow=True)
        self.assertContains(r, 'class="fx-toast error"')
        self.assertContains(r, 'No se puede eliminar un registro facturado.')
        with mock.patch('facturacion.views._regenerar_pdf', create=True):
            r = self.client.post(reverse('marcar_factura_pagada', args=[factura.pk]), follow=True)
        self.assertContains(r, f'Factura #{factura.pk} marcada como pagada.')
        self.assertContains(r, 'class="fx-toast success"')
        # ya mostrados: no reaparecen en la siguiente pantalla
        self.assertNotContains(self.client.get(reverse('dashboard_facturacion')), 'class="fx-toast')

    def test_registrar_servicio_entrega_servicios_como_json_seguro(self):
        r = self.client.get(reverse('crear_registro_facturacion'))
        self.assertContains(r, '<script id="rs-servicios" type="application/json">')
        self.assertContains(r, 'cilindros 4\\"')                                   # comillas escapadas en JSON

    def test_formato_pesos(self):
        from .templatetags.fx import pesos
        casos = {Decimal('18500'): '$ 18.500', Decimal('6750.5'): '$ 6.750,50', 0: '$ 0', None: '—',
                 Decimal('1234567.89'): '$ 1.234.567,89', Decimal('-500'): '$ -500'}
        for valor, esperado in casos.items():
            with self.subTest(valor=valor):
                self.assertEqual(pesos(valor), esperado)

    def test_catalogo_muestra_uso_y_bloquea_eliminar_con_registros(self):
        # srv: 30 registros en una obra con precio; otro servicio sin uso; un tercero con precio en 2 obras
        otra_obra = Obra.objects.create(nombre='Torre 2', codigo_obra='BUC1-2', constructora=self.obra.constructora)
        libre = TipoServicio.objects.create(categoria=self.srv.categoria, codigo='1-2', nombre='Diseño de mezclas')
        usado = TipoServicio.objects.create(categoria=self.srv.categoria, codigo='1-3', nombre='Núcleos')
        PrecioServicio.objects.create(obra=self.obra, tipo_servicio=self.srv, precio=6750)
        for o in (self.obra, otra_obra):
            PrecioServicio.objects.create(obra=o, tipo_servicio=usado, precio=1000)
        PrecioServicio.objects.create(obra=otra_obra, tipo_servicio=libre, precio=None)   # fila sin precio: no cuenta
        r = self.client.get(reverse('catalogo_servicios'), {'q': 'cilindros'})
        self.assertEqual(r.status_code, 200)
        servicios = {s.codigo: s for c in r.context['categorias'] for s in c.servicios.all()}
        self.assertEqual((servicios['1-1'].n_obras, servicios['1-1'].n_registros), (1, 30))   # sin multiplicar
        self.assertEqual((servicios['1-3'].n_obras, servicios['1-3'].n_registros), (2, 0))
        self.assertEqual((servicios['1-2'].n_obras, servicios['1-2'].n_registros), (0, 0))
        self.assertEqual(r.context['total_servicios'], 3)
        html = r.content.decode()
        self.assertIn('value="cilindros"', html)                                         # la búsqueda de antes sigue
        self.assertNotIn(reverse('eliminar_servicio_facturacion', args=[self.srv.pk]), html)   # tiene registros
        self.assertIn(reverse('eliminar_servicio_facturacion', args=[libre.pk]), html)
        self.assertEqual(html.count('lp-fila con-precio'), 2)

    def test_impuestos_marca_el_iva_en_uso_y_avisa_si_falta(self):
        url = reverse('lista_impuestos')
        self.assertContains(self.client.get(url), 'saldrían <strong>sin IVA</strong>')
        # crear desde el formulario: el porcentaje llega como número y el interruptor marca activo
        r = self.client.get(reverse('crear_impuesto'))
        self.assertContains(r, 'role="switch"')
        self.assertEqual(r.content.decode().count('>Activo<'), 1)                 # antes salía dos veces
        r = self.client.post(reverse('crear_impuesto'), {'nombre': 'IVA', 'porcentaje': '19', 'activo': 'on'}, follow=True)
        self.assertContains(r, 'Impuesto creado.')
        iva = Impuesto.objects.get(nombre='IVA')
        otro = Impuesto.objects.create(nombre='iva', porcentaje='5.00')          # segundo IVA activo, más nuevo
        Impuesto.objects.create(nombre='ReteICA', porcentaje='0.97', activo=False)
        r = self.client.get(url)
        self.assertEqual(r.context['iva_en_uso'], iva)                            # el más antiguo, como en las facturas
        self.assertContains(r, 'Las facturas nuevas se generan con <strong>IVA 19 %</strong>')
        self.assertContains(r, 'Hay 2 impuestos activos llamados IVA')
        self.assertEqual(r.content.decode().count('En uso en las facturas'), 1)
        # editar muestra el porcentaje sin coma decimal (el campo numérico no acepta "19,00")
        r = self.client.get(reverse('editar_impuesto', args=[iva.pk]))
        self.assertContains(r, 'value="19.00"')
        r = self.client.post(reverse('editar_impuesto', args=[otro.pk]), {'nombre': 'iva', 'porcentaje': 'abc'})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'class="error" id="err-pct"')



class FormatoCifrasTests(SimpleTestCase):
    """Toda cifra de Facturación sale con punto de miles y conserva los centavos."""

    def test_filtros(self):
        from .templatetags.fx import cifra, pesos
        self.assertEqual(pesos(Decimal('2815000')), '$ 2.815.000')
        self.assertEqual(pesos(Decimal('1234567.50')), '$ 1.234.567,50')
        self.assertEqual(pesos(Decimal('0.05')), '$ 0,05')
        self.assertEqual(cifra(13575), '13.575')
        self.assertEqual(cifra(0), '0')

    def test_pdf_de_factura(self):
        from types import SimpleNamespace as N
        from django.template.loader import render_to_string
        g = {'servicio': N(codigo='1-1', nombre='Cilindros'), 'cantidad': 1200, 'informes': ['4060-26', '4061-26'],
             'precio': Decimal('6750.50'), 'subtotal': Decimal('8100600.00'), 'con_iva': False}
        factura = N(pk=1, subtotal=Decimal('8100600'), monto_iva=Decimal('1539114.25'), total=Decimal('9639714.25'),
                    iva_transporte_facturado=False, fecha_inicio_periodo=None, fecha_fin_periodo=None,
                    fecha_emision=None, estado='PENDIENTE', get_estado_display=lambda: 'Pendiente',
                    constructora=N(nombre='X', nit='', codigo=''), obra=N(nombre='Y', codigo_obra=''))
        html = render_to_string('facturacion/factura_pdf.html', {
            'factura': factura, 'secciones': [('SERVICIOS DE LABORATORIO', [g]), ('TRANSPORTE', [])], 'logo_base64': ''})
        for texto in ('$ 6.750,50', '$ 8.100.600', '$ 1.539.114,25', '$ 9.639.714,25', '1.200', '4060-26, 4061-26'):
            self.assertIn(texto, html)
        self.assertNotIn('8100600', html)
        self.assertNotIn('TRANSPORTE', html)

    def test_pdf_agrupa_por_servicio_y_precio(self):
        from datetime import date
        from types import SimpleNamespace as N
        from facturacion.views import _agrupar_para_pdf
        cat = N(clave_orden='001')
        cil = N(codigo='1-1', nombre='Cilindros', clave_orden='001', categoria=cat)
        viaje = N(codigo='7-2', nombre='Viaje', clave_orden='002', categoria=cat)

        def r(pk, srv, dia, inf, cant, precio, iva=None):
            return N(pk=pk, tipo_servicio=srv, tipo_servicio_id=srv.codigo, fecha_realizacion=date(2026, 10, dia),
                     numero_informe=inf, cantidad=cant, precio_unitario_congelado=Decimal(precio),
                     subtotal=Decimal(precio) * cant, lleva_iva=iva)
        grupos = _agrupar_para_pdf([
            r(1, cil, 5, '4061-26', 10, 5255), r(2, cil, 2, '4060-26', 3, 5255), r(3, cil, 7, '4061-26', 2, 5255),
            r(4, cil, 9, 'INF 4070-26', 1, 6000), r(5, viaje, 2, 'REMISION 32', 1, 21020),
            r(6, viaje, 3, '', 1, 21020)])
        self.assertEqual(len(grupos), 3)
        primero, otro_precio, viajes = grupos
        self.assertEqual((primero['cantidad'], primero['subtotal']), (15, Decimal(5255 * 15)))
        self.assertEqual(primero['informes'], ['4060-26', '4061-26'])      # por fecha y sin repetir
        self.assertEqual(otro_precio['informes'], ['INF 4070-26'])
        self.assertEqual(viajes['informes'], ['REMISION 32(2026/10/02)', '2026/10/03'])
        separados = _agrupar_para_pdf([r(5, viaje, 2, 'X', 1, 21020, True), r(6, viaje, 3, 'Y', 1, 21020, False)],
                                      separar_iva=True)
        self.assertEqual([g['con_iva'] for g in separados], [False, True])


class PreciosPorObraTests(TestCase):
    """Centro de control de listas de precios: grupos por configurar / con lista / sin actividad."""

    @classmethod
    def setUpTestData(cls):
        from datetime import timedelta
        from django.utils import timezone
        from core.models import Informe
        cls.staff = UsuarioBase.objects.create_user('po_staff', password='clave-de-prueba', es_geolab=True)
        FuncionarioGeolab.objects.create(user=cls.staff, area='admin')
        c = Constructora.objects.create(nombre='Marval', codigo='BUC56', ciudad='Bucaramanga')
        cat = CategoriaServicio.objects.create(ciudad='Bucaramanga', codigo='1', nombre='CONCRETOS')
        srv = TipoServicio.objects.create(categoria=cat, codigo='1-1', nombre='Cilindros')
        TipoServicio.objects.create(categoria=cat, codigo='1-2', nombre='Vigas')
        cls.con = Obra.objects.create(nombre='Con lista', codigo_obra='BUC56-1', constructora=c)
        PrecioServicio.objects.create(obra=cls.con, tipo_servicio=srv, precio=18500)
        cls.activa = Obra.objects.create(nombre='Activa sin lista', codigo_obra='BUC56-2', constructora=c)
        cls.vieja = Obra.objects.create(nombre='Vieja', codigo_obra='BUC56-3', constructora=c)
        ahora = timezone.now()
        Informe.objects.create(titulo='INF 1', obra=cls.activa, fecha_creacion=ahora - timedelta(days=3))
        Informe.objects.create(titulo='INF 2', obra=cls.activa, fecha_creacion=ahora - timedelta(days=10))
        Informe.objects.create(titulo='INF 3', obra=cls.vieja, fecha_creacion=ahora - timedelta(days=400))
        otra = Constructora.objects.create(nombre='Ibague SAS', codigo='IBA1', ciudad='Ibagué')
        Obra.objects.create(nombre='Otra sede', codigo_obra='IBA1-1', constructora=otra)

    def setUp(self):
        self.client.login(username='po_staff', password='clave-de-prueba')
        s = self.client.session
        s[SESSION_KEY] = 'Bucaramanga'
        s.save()

    def test_constructora_y_sus_obras(self):
        r = self.client.get(reverse('precios_obras'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.context['grupos']), 1)              # solo la sede activa
        g = r.context['grupos'][0]
        self.assertEqual([o.pk for o in g['obras']], [self.con.pk, self.activa.pk, self.vieja.pk])
        self.assertEqual([o.n_precios for o in g['obras']], [1, 0, 0])
        self.assertEqual((r.context['con_precios'], r.context['total_obras']), (1, 3))
        self.assertContains(r, 'Con precios · 1')
        self.assertContains(r, 'Sin precios', count=2)
        self.assertContains(r, reverse('gestionar_precios_obra', args=[self.activa.pk]))
        self.assertNotContains(r, 'Otra sede')
