"""
El corte de caja del dia en Excel.

Sale de la misma pantalla de Cobros del dia, asi que las cifras son las
mismas que se ven ahi: mismo dia, misma sucursal, mismas reglas. Trae ademas
una casilla para el efectivo contado y la diferencia contra lo que dice el
sistema, que es para lo que se imprime un corte.

Se puede pedir un rango (`desde` y `hasta`) para sacar la semana o el mes en
un solo archivo; entonces trae tambien el total de cada dia.
"""

import copy
from datetime import datetime, timedelta

from django.http import HttpResponse, QueryDict
from django.utils.functional import cached_property
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Border, Font, PatternFill

from core import excel_estilo as e

from ventas.views import VentaListView

CAPTURA = PatternFill('solid', fgColor='FFF4CC')


class CorteExcelView(VentaListView):
    #: Mas de un ano en una hoja ya no se lee, y pesa.
    MAX_DIAS = 366

    def _fecha(self, nombre):
        try:
            return datetime.strptime(self.request.GET[nombre], '%Y-%m-%d').date()
        except (KeyError, ValueError):
            return None

    @cached_property
    def dia(self):
        hoy = timezone.localdate()
        desde = self._fecha('desde') or self._fecha('dia') or hoy
        return min(desde, hoy)

    @cached_property
    def hasta(self):
        hoy = timezone.localdate()
        hasta = min(self._fecha('hasta') or self.dia, hoy)
        hasta = max(hasta, self.dia)
        return min(hasta, self.dia + timedelta(days=self.MAX_DIAS - 1))

    @classmethod
    def llenar_hoja(cls, request, desde, hasta, sede, hoja):
        """
        La hoja del corte para otro archivo (el reporte del tablero): mismas
        cuentas y mismo formato que el corte que se baja de Cobros del dia,
        asi los dos Excel nunca dicen cosas distintas.
        """
        pedido = copy.copy(request)
        pedido.GET = QueryDict(mutable=True)
        pedido.GET.update({
            'desde': desde.isoformat(),
            'hasta': hasta.isoformat(),
            'sucursal': str(sede.pk) if sede else 'todas',
        })
        vista = cls()
        vista.setup(pedido)
        vista.object_list = vista.get_queryset()
        hoja.title = 'Corte'
        vista._llenar(hoja, vista.get_context_data())

    def render_to_response(self, context, **kwargs):
        libro = Workbook()
        hoja = libro.active
        hoja.title = 'Corte'
        self._llenar(hoja, context)

        if self.hasta == self.dia:
            nombre = f'corte-{self.dia:%Y-%m-%d}.xlsx'
        else:
            nombre = f'corte-{self.dia:%Y-%m-%d}-al-{self.hasta:%Y-%m-%d}.xlsx'
        respuesta = HttpResponse(
            content_type=(
                'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
        )
        respuesta['Content-Disposition'] = f'attachment; filename="{nombre}"'
        libro.save(respuesta)
        return respuesta

    def _llenar(self, hoja, ctx):
        """
        Arriba lo que se busca al abrir: cuanto debe haber en caja y en el
        banco, cuanto salio y cuanto se cobro, en tarjetas grandes. Debajo el
        cuadre de cada uno y el detalle. El estilo es el de core.excel_estilo,
        el mismo del reporte del tablero.

        Las cifras van ya calculadas (no formulas): asi se ven tambien en la
        vista previa del telefono, que no calcula.
        """
        e.preparar(hoja, [32, 16, 24, 34, 24, 18, 16, 15])
        sede = ctx['sucursal_vista'].nombre if ctx['sucursal_vista'] else 'Todas las sucursales'
        if self.hasta == self.dia:
            periodo = f'{self.dia:%d/%m/%Y}'
        else:
            periodo = f'Del {self.dia:%d/%m/%Y} al {self.hasta:%d/%m/%Y}'
        e.encabezado(
            hoja,
            f'Corte de caja  ·  {self.gym.nombre}',
            f'{periodo}   ·   {sede}',
            f'Generado el {timezone.localtime():%d/%m/%Y %H:%M} por {self.request.user}',
        )

        efectivo = float(ctx['efectivo_cobrado'])
        salidas_caja = float(ctx['salidas_efectivo'])
        salidas_banco = float(ctx['salidas_banco'])
        en_caja = float(ctx['efectivo_en_caja'])
        neto_banco = float(ctx['neto_banco'])
        metodos = dict(ctx['metodos'])
        cobros = ctx['tickets']

        e.tarjetas(hoja, 6, [
            ('caja', 'DEBE HABER EN CAJA', en_caja,
             f'Efectivo {e.miles(efectivo)}  −  salidas {e.miles(salidas_caja)}'),
            ('banco', 'NETO EN BANCO', neto_banco,
             f'Tarjeta y transf. {e.miles(float(ctx["entro_banco"]))}  −  salidas {e.miles(salidas_banco)}'),
            ('salidas', 'SALIDAS', salidas_caja + salidas_banco,
             f'Caja {e.miles(salidas_caja)}  ·  banco {e.miles(salidas_banco)}'),
            ('neutro', 'COBRADO', float(ctx['total_dia']),
             f'{cobros} cobro{"s" if cobros != 1 else ""}'),
        ])

        # --- Cuadre de caja y de banco, lado a lado --------------------------
        fila = 11
        e.seccion(hoja, fila, 2, 'Caja', 'caja')
        f = e.cuadre(hoja, fila + 1, 2, [
            ('Efectivo cobrado', efectivo),
            ('Salidas de caja (efectivo)', -salidas_caja),
            ('Debe haber en caja', en_caja),
        ])
        # Para el arqueo: lo que se cuenta en el cajon y la diferencia.
        esperado_fila = f - 1
        hoja.cell(f, 2, 'Efectivo contado en caja').font = Font(bold=True)
        contado = hoja.cell(f, 3)
        contado.fill = CAPTURA
        contado.border = Border(left=e.FINA, right=e.FINA, top=e.FINA, bottom=e.FINA)
        contado.number_format = e.MONEDA
        hoja.cell(f + 1, 2, 'Escribe arriba lo que hay en el cajon').font = Font(
            size=9, italic=True, color=e.GRIS
        )
        hoja.cell(f + 2, 2, 'Diferencia (contado - debe haber)').font = Font(bold=True)
        diferencia = hoja.cell(f + 2, 3, f'=IF(C{f}="","",C{f}-C{esperado_fila})')
        diferencia.number_format = e.MONEDA
        diferencia.font = Font(bold=True)
        fin_caja = f + 3

        e.seccion(hoja, fila, 5, 'Banco', 'banco')
        fin_banco = e.cuadre(hoja, fila + 1, 5, [
            ('Tarjeta', float(metodos.get('Tarjeta', 0))),
            ('Transferencia', float(metodos.get('Transferencia', 0))),
            ('Salidas del banco', -salidas_banco),
            ('Neto en banco', neto_banco),
        ])
        fila = max(fin_caja, fin_banco) + 2

        # --- Por usuario ----------------------------------------------------
        fila = e.titulo(hoja, fila, 'Lo que cobro cada quien')
        fila = e.cabecera_tabla(hoja, fila, ['Usuario', 'Cobrado', 'Cobros'])
        for n, (quien, suma, cuantos) in enumerate(ctx['por_usuario']):
            e.renglon(hoja, fila, n, [quien, float(suma), cuantos], dinero=[1])
            fila += 1
        if not ctx['por_usuario']:
            hoja.cell(fila, 2, 'Sin cobros').font = Font(color=e.GRIS, italic=True)
            fila += 1
        fila += 1

        # --- Salidas ---------------------------------------------------------
        if ctx['salidas']:
            fila = e.titulo(hoja, fila, 'Salidas')
            fila = e.cabecera_tabla(
                hoja, fila, ['Fecha', 'Monto', 'Tipo', 'Concepto', 'Registro', 'Origen']
            )
            for n, s in enumerate(ctx['salidas']):
                e.renglon(hoja, fila, n, [
                    timezone.localtime(s.fecha).strftime('%d/%m/%Y %H:%M'),
                    float(s.monto), s.get_categoria_display(), s.concepto,
                    str(s.usuario) if s.usuario else '-', s.origen,
                ], dinero=[1])
                fila += 1
            e.total(hoja, fila, 2, 'Total salidas', ctx['total_salidas'], 3)
            fila += 2

        # --- Por dia, solo si es un rango -----------------------------------
        if self.hasta != self.dia:
            por_dia = {}
            for c in ctx['cobros']:
                dia = timezone.localtime(c['fecha']).date()
                suma_dia, cuantos = por_dia.get(dia, (0, 0))
                por_dia[dia] = (suma_dia + c['importe'], cuantos + 1)
            fila = e.titulo(hoja, fila, 'Por dia')
            fila = e.cabecera_tabla(hoja, fila, ['Dia', 'Cobrado', 'Cobros'])
            dia, n = self.dia, 0
            while dia <= self.hasta:
                suma_dia, cuantos = por_dia.get(dia, (0, 0))
                e.renglon(hoja, fila, n, [dia.strftime('%d/%m/%Y'), float(suma_dia), cuantos], dinero=[1])
                fila += 1
                n += 1
                dia += timedelta(days=1)
            fila += 1

        # --- Detalle --------------------------------------------------------
        fila = e.titulo(hoja, fila, 'Detalle de cobros')
        fila = e.cabecera_tabla(
            hoja, fila,
            ['Fecha', 'Hora', 'Tipo', 'Concepto', 'Cliente', 'Usuario', 'Forma de pago', 'Importe'],
        )
        for n, c in enumerate(sorted(ctx['cobros'], key=lambda c: c['fecha'])):
            local = timezone.localtime(c['fecha'])
            e.renglon(hoja, fila, n, [
                local.strftime('%d/%m/%Y'), local.strftime('%H:%M'), c['tipo'],
                f"{c['concepto']} - {c['detalle']}" if c.get('detalle') else c['concepto'],
                str(c['cliente']) if c['cliente'] else 'Mostrador',
                str(c['usuario']) if c['usuario'] else '-',
                c['metodo'], float(c['importe']),
            ], dinero=[7])
            fila += 1
        e.total(hoja, fila, 8, 'Total', ctx['total_dia'], 9)
        e.imprimir_a_lo_ancho(hoja)
