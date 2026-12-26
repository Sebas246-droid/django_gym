"""Tablero del mes y reporte en Excel: mismas cifras, mismas reglas que el corte."""

from datetime import timedelta
from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from clientes.models import Abono, Asistencia, Cliente, ClienteMembresia, Membresia
from core.models import Gym, Plan, Sucursal
from core.reportes import Periodo, fin_de_mes, mes_de, variacion
from core.roles import ADMINISTRADOR
from ventas.models import Salida, Venta

User = get_user_model()


class BaseReporteTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('init_saas')
        cls.gym = Gym.objects.create(nombre='Iron House', plan=Plan.objects.get(nombre='Pro'))
        cls.sucursal = Sucursal.objects.get(gym=cls.gym, nombre='Principal')
        cls.admin = User.objects.create_user(
            username='dueno', password='pass12345', gym=cls.gym, sucursal=cls.sucursal
        )
        cls.admin.groups.add(Group.objects.get(name=ADMINISTRADOR))
        cls.recepcion = User.objects.create_user(
            username='recepcion', password='pass12345', gym=cls.gym, sucursal=cls.sucursal
        )
        cls.membresia = Membresia.objects.create(
            gym=cls.gym, nombre='Mensual', precio=600, duracion_dias=30
        )
        cls.socio = Cliente.objects.create(gym=cls.gym, sucursal=cls.sucursal, nombre='Ana')
        cls.staff = Cliente.objects.create(
            gym=cls.gym, sucursal=cls.sucursal, nombre='Coach', es_staff=True
        )
        otro = Gym.objects.create(nombre='Vecino', plan=Plan.objects.get(nombre='Pro'))
        Venta.objects.create(
            gym=otro, sucursal=Sucursal.objects.get(gym=otro), total=9999,
            subtotal=9999, estado=Venta.CONFIRMADA,
        )

    def setUp(self):
        self.client.force_login(self.admin)
        hoy = timezone.localdate()
        self.hoy = hoy
        Venta.objects.create(
            gym=self.gym, sucursal=self.sucursal, usuario=self.admin, total=300,
            subtotal=300, estado=Venta.CONFIRMADA, metodo_pago='tarjeta',
        )
        # Una cancelada no es dinero.
        Venta.objects.create(
            gym=self.gym, sucursal=self.sucursal, total=500, subtotal=500,
            estado=Venta.CANCELADA,
        )
        self.cm = ClienteMembresia.objects.create(
            gym=self.gym, cliente=self.socio, membresia=self.membresia,
            sucursal=self.sucursal, inicio=hoy, precio=600, anticipo=200,
            metodo_pago='efectivo', usuario=self.admin,
        )
        Abono.objects.create(
            gym=self.gym, membresia=self.cm, sucursal=self.sucursal, monto=100,
            metodo_pago='efectivo', usuario=self.admin,
        )
        Salida.objects.create(
            gym=self.gym, sucursal=self.sucursal, concepto='Luz', monto=150,
            categoria='servicios', metodo_pago='efectivo', usuario=self.admin,
        )
        Salida.objects.create(
            gym=self.gym, sucursal=self.sucursal, concepto='Error', monto=999,
            usuario=self.admin, cancelada_en=timezone.now(),
        )
        Asistencia.objects.create(gym=self.gym, sucursal=self.sucursal, cliente=self.socio)
        Asistencia.objects.create(gym=self.gym, sucursal=self.sucursal, cliente=self.staff)


class PeriodoTest(BaseReporteTest):
    def periodo(self):
        return Periodo(self.gym, self.hoy.replace(day=1), self.hoy)

    def test_suma_caja_membresia_entregada_y_abonos(self):
        p = self.periodo()
        # 300 en caja + 200 que entrego de la membresia + 100 de abono.
        self.assertEqual(p.total_ingresos, Decimal('600'))
        self.assertEqual(dict(p.ingresos_por_tipo),
                         {'Punto de venta': 300, 'Membresias': 200, 'Abonos': 100})

    def test_salidas_sin_canceladas_y_utilidad(self):
        p = self.periodo()
        self.assertEqual(p.total_salidas, Decimal('150'))
        self.assertEqual(p.utilidad, Decimal('450'))

    def test_el_staff_no_cuenta_como_entrada(self):
        p = self.periodo()
        self.assertEqual(p.total_entradas, 1)
        self.assertEqual(p.socios_distintos, 1)

    def test_por_dia_cuadra_con_los_totales(self):
        p = self.periodo()
        self.assertEqual(sum(d['ingresos'] for d in p.por_dia), p.total_ingresos)
        self.assertEqual(len(p.por_dia), self.hoy.day)

    def test_utilidades_de_fechas(self):
        self.assertEqual(mes_de('2026-02').month, 2)
        self.assertEqual(fin_de_mes(mes_de('2028-02')).day, 29)
        self.assertEqual(mes_de('basura', self.hoy), self.hoy.replace(day=1))
        self.assertEqual(variacion(150, 100), 50)
        self.assertIsNone(variacion(10, 0))


class TableroDelMesTest(BaseReporteTest):
    def test_el_dueno_ve_ingresos_salidas_y_utilidad(self):
        respuesta = self.client.get(reverse('core:dashboard'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.context['mes'].total_ingresos, Decimal('600'))
        self.assertContains(respuesta, 'Ingresos y salidas por dia')
        self.assertContains(respuesta, 'Utilidad')
        self.assertContains(respuesta, 'Descargar Excel')
        self.assertContains(respuesta, 'Horas pico')

    def test_recepcion_ve_la_asistencia_pero_no_el_dinero_del_mes(self):
        self.client.force_login(self.recepcion)
        respuesta = self.client.get(reverse('core:dashboard'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Entradas por dia')
        self.assertNotContains(respuesta, 'Ingresos y salidas por dia')
        self.assertNotContains(respuesta, 'Descargar Excel')

    def test_se_puede_ver_el_mes_anterior_pero_no_el_futuro(self):
        anterior = (self.hoy.replace(day=1) - timedelta(days=1)).replace(day=1)
        respuesta = self.client.get(reverse('core:dashboard'), {'mes': f'{anterior:%Y-%m}'})
        self.assertEqual(respuesta.context['mes'].total_ingresos, 0)
        self.assertEqual(respuesta.context['mes_inicio'], anterior)
        futuro = self.client.get(reverse('core:dashboard'), {'mes': '2999-01'})
        self.assertEqual(futuro.context['mes_inicio'], self.hoy.replace(day=1))


class ReporteExcelTest(BaseReporteTest):
    def libro(self, **params):
        respuesta = self.client.get(reverse('core:reporte_excel'), params)
        self.assertEqual(respuesta.status_code, 200)
        return respuesta, load_workbook(BytesIO(respuesta.content))

    def test_del_mes_trae_las_cinco_hojas_y_las_cifras(self):
        respuesta, libro = self.libro(modo='mes', mes=f'{self.hoy:%Y-%m}')
        self.assertIn(f'reporte-{self.hoy:%Y-%m}.xlsx', respuesta['Content-Disposition'])
        self.assertEqual(
            libro.sheetnames,
            ['Corte', 'Resumen', 'Por dia', 'Ingresos', 'Salidas', 'Asistencias'],
        )
        # La hoja Corte es la del Excel de Cobros del dia, con caja y banco.
        corte = [c for f in libro['Corte'].iter_rows(values_only=True) for c in f]
        self.assertIn('DEBE HABER EN CAJA', corte)
        self.assertIn('NETO EN BANCO', corte)
        # Etiqueta y valor van en las columnas B y C (la A es margen).
        resumen = {f[1]: f[2] for f in libro['Resumen'].iter_rows(values_only=True) if f[1]}
        self.assertEqual(resumen['Ingresos'], 600)
        self.assertEqual(resumen['Salidas'], 150)
        self.assertEqual(resumen['Utilidad (ingresos - salidas)'], 450)
        self.assertEqual(resumen['Entradas de socios'], 1)
        # Tres cobros y una salida en el detalle, mas encabezado y total.
        self.assertEqual(libro['Ingresos'].max_row, 5)
        self.assertEqual(libro['Salidas'].max_row, 3)

    def test_por_rango_de_fechas(self):
        respuesta, libro = self.libro(
            modo='rango', desde=(self.hoy - timedelta(days=40)).isoformat(),
            hasta=self.hoy.isoformat(),
        )
        self.assertIn('-al-', respuesta['Content-Disposition'])
        self.assertEqual(libro['Por dia'].max_row, 41 + 1 + 1)

    def test_rango_al_reves_o_al_futuro_no_truena(self):
        _, libro = self.libro(
            modo='rango', desde='2999-01-01', hasta=self.hoy.isoformat(),
        )
        self.assertEqual(libro.sheetnames[:2], ['Corte', 'Resumen'])

    def test_recepcion_no_lo_puede_descargar(self):
        self.client.force_login(self.recepcion)
        respuesta = self.client.get(reverse('core:reporte_excel'))
        self.assertEqual(respuesta.status_code, 403)
