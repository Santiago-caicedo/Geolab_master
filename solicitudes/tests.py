from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from core.models import Obra
from solicitudes.models import Notificacion, RemisionMuestras
from users.models import Constructora, UsuarioBase


class NotificacionesTests(TestCase):
    """Campana: clic en una notificación la marca leída; marcar todas; comando."""

    def setUp(self):
        self.staff = UsuarioBase.objects.create_user('staff', password='x', es_geolab=True)
        self.otro = UsuarioBase.objects.create_user('otro', password='x', es_cliente=True)
        c = Constructora.objects.create(codigo='BUC1', nombre='UNO', ciudad='Bucaramanga')
        obra = Obra.objects.create(nombre='A', codigo_obra='BUC1-1', constructora=c)
        self.rem = RemisionMuestras.objects.create(obra=obra, estado='completada')
        self.n_staff = Notificacion.objects.create(tipo='nueva_remision', titulo='Nueva', mensaje='m',
                                                   remision=self.rem, solo_staff=True)
        self.n_otro = Notificacion.objects.create(tipo='sistema', titulo='Tuya', mensaje='m',
                                                  destinatario=self.otro, solo_staff=False)
        self.client.force_login(self.staff)

    def test_abrir_marca_leida_y_lleva_a_la_remision(self):
        r = self.client.get(reverse('abrir_notificacion', args=[self.n_staff.pk]))
        self.assertRedirects(r, reverse('detalle_remision', args=[self.rem.pk]), fetch_redirect_response=False)
        self.n_staff.refresh_from_db()
        self.assertTrue(self.n_staff.leida)
        self.assertIsNotNone(self.n_staff.fecha_lectura)

    def test_no_abre_la_notificacion_de_otro_usuario(self):
        r = self.client.get(reverse('abrir_notificacion', args=[self.n_otro.pk]))
        self.assertEqual(r.status_code, 404)
        self.n_otro.refresh_from_db()
        self.assertFalse(self.n_otro.leida)

    def test_marcar_todas_vuelve_a_la_pagina_de_origen(self):
        r = self.client.post(reverse('marcar_todas_leidas'), {'next': '/empresas/'})
        self.assertRedirects(r, '/empresas/', fetch_redirect_response=False)
        self.n_staff.refresh_from_db()
        self.assertTrue(self.n_staff.leida)
        self.n_otro.refresh_from_db()
        self.assertFalse(self.n_otro.leida)   # la de otro usuario no se toca
        # un next externo se ignora
        r = self.client.post(reverse('marcar_todas_leidas'), {'next': 'https://malo.com/'})
        self.assertRedirects(r, reverse('lista_notificaciones'), fetch_redirect_response=False)

    def test_comando_marca_todas_o_por_usuario(self):
        out = StringIO()
        call_command('marcar_notificaciones_leidas', '--dry-run', stdout=out)
        self.assertIn('[DRY-RUN] 2', out.getvalue())
        self.assertEqual(Notificacion.objects.filter(leida=False).count(), 2)
        call_command('marcar_notificaciones_leidas', '--usuario', 'otro', stdout=out)
        self.assertEqual(list(Notificacion.objects.filter(leida=False)), [self.n_staff])
        call_command('marcar_notificaciones_leidas', stdout=out)
        self.assertFalse(Notificacion.objects.filter(leida=False).exists())

    def test_la_campana_muestra_hora_de_colombia(self):
        from datetime import datetime, timezone as tz
        # 20:30 UTC del 1 de marzo = 15:30 en Bogotá
        Notificacion.objects.filter(pk=self.n_staff.pk).update(fecha_creacion=datetime(2026, 3, 1, 20, 30, tzinfo=tz.utc))
        r = self.client.get(reverse('obtener_notificaciones_recientes'))
        fechas = {n['id']: n['fecha'] for n in r.json()['notificaciones']}
        self.assertEqual(fechas[self.n_staff.pk], '01/03/2026 15:30')


class DimensionObligatoriaTests(TestCase):
    """Una remisión no se envía con muestras sin dimensión, ni con una dimensión que no es de su tipo."""

    def _form(self, **cambios):
        from solicitudes.forms import MuestraForm
        datos = {'numero_muestra': 1, 'cantidad': 1, 'tipo_muestra': 'concreto', 'dimension_especimen': '6_pulg',
                 'localizacion': 'Columna 1', 'fecha_toma': '2026-12-01', 'edad_ensayo_dias': 7, 'fc_resistencia': '21'}
        datos.update(cambios)
        return MuestraForm(datos)

    def test_con_dimension_es_valida(self):
        self.assertTrue(self._form().is_valid())
        self.assertTrue(self._form(tipo_muestra='varilla', dimension_especimen='1_2_pulg').is_valid())

    def test_sin_dimension_no_pasa(self):
        f = self._form(dimension_especimen='')
        self.assertFalse(f.is_valid())
        self.assertEqual(f.errors['dimension_especimen'], ['Elija la dimensión del espécimen.'])

    def test_dimension_que_no_es_del_tipo_no_pasa(self):
        for tipo, dim in (('concreto', '1_2_pulg'), ('varilla', '6_pulg')):
            f = self._form(tipo_muestra=tipo, dimension_especimen=dim)
            self.assertFalse(f.is_valid(), (tipo, dim))
            self.assertIn('dimension_especimen', f.errors)

    def test_el_envio_del_remitente_se_rechaza_sin_dimension(self):
        from solicitudes.models import Muestra
        from users.models import ClienteExterno
        c = Constructora.objects.create(codigo='BUC2', nombre='DOS', ciudad='Bucaramanga')
        obra = Obra.objects.create(nombre='B', codigo_obra='BUC2-1', constructora=c)
        u = UsuarioBase.objects.create_user('rem', password='x', es_cliente=True, first_name='Ana')
        ClienteExterno.objects.create(user=u, empresa=c, rol='remitente').obras_asignadas.add(obra)
        self.client.force_login(u)
        datos = {'muestras-TOTAL_FORMS': 1, 'muestras-INITIAL_FORMS': 0, 'muestras-MIN_NUM_FORMS': 0,
                 'muestras-MAX_NUM_FORMS': 1000, 'muestras-0-numero_muestra': 1, 'muestras-0-cantidad': 1,
                 'muestras-0-tipo_muestra': 'concreto', 'muestras-0-dimension_especimen': '',
                 'muestras-0-localizacion': 'Columna 1', 'muestras-0-fecha_toma': '2026-12-01',
                 'muestras-0-edad_ensayo_dias': 7, 'cliente_fecha': '2026-12-01', 'cliente_estado': 'Bueno',
                 'cliente_firma_nombre': 'Ana'}
        r = self.client.post(reverse('crear_remision_cliente', args=[obra.pk]), datos)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Elija la dimensión del espécimen.')
        self.assertFalse(Muestra.objects.exists())
        self.assertFalse(RemisionMuestras.objects.filter(obra=obra).exists())
