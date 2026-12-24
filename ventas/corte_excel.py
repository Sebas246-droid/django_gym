"""
El corte de caja del dia en Excel.

Sale de la misma pantalla de Cobros del dia, asi que las cifras son las
mismas que se ven ahi: mismo dia, misma sucursal, mismas reglas. Trae ademas
una casilla para el efectivo contado y la diferencia contra lo que dice el
sistema, que es para lo que se imprime un corte.

Se puede pedir un rango (`desde` y `hasta`) para sacar la semana o el mes en
un solo archivo; entonces trae tambien el total de cada dia.
"""

from datetime import datetime, timedelta

from django.http import HttpResponse
from django.utils.functional import cached_property
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from ventas.views import VentaListView

MONEDA = '"$"#,##0.00'
NEGRITA = Font(bold=True)
TITULO = Font(bold=True, size=14)
ENCABEZADO = PatternFill('solid', fgColor='E8E6F5')
CAPTURA = PatternFill('solid', fgColor='FFF4CC')
LINEA = Border(bottom=Side(style='thin', color='999999'))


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
        sede = ctx['sucursal_vista'].nombre if ctx['sucursal_vista'] else 'Todas'
        generado = timezone.localtime().strftime('%d/%m/%Y %H:%M')

        hoja['A1'] = f'Corte de caja - {self.gym.nombre}'
        hoja['A1'].font = TITULO
        if self.hasta == self.dia:
            periodo = f'Dia: {self.dia:%d/%m/%Y}'
        else:
            periodo = f'Del {self.dia:%d/%m/%Y} al {self.hasta:%d/%m/%Y}'
        hoja['A2'] = f'{periodo}    Sucursal: {sede}'
        hoja['A3'] = f'Generado el {generado} por {self.request.user}'
        fila = 5

        # --- Resumen por metodo, con el arqueo del efectivo -----------------
        fila = self._encabezado(hoja, fila, ['Forma de pago', 'Sistema'])
        efectivo_fila = None
        filas_banco = []
        primera = fila
        for etiqueta, importe in ctx['metodos']:
            hoja.cell(fila, 1, etiqueta)
            self._dinero(hoja.cell(fila, 2, float(importe)))
            if etiqueta == 'Efectivo':
                efectivo_fila = fila
            else:
                filas_banco.append(fila)
            fila += 1
        hoja.cell(fila, 1, 'Total cobrado').font = NEGRITA
        total = hoja.cell(fila, 2, f'=SUM(B{primera}:B{fila - 1})')
        self._dinero(total)
        total.font = NEGRITA
        fila += 1
        hoja.cell(fila, 1, 'Numero de cobros')
        hoja.cell(fila, 2, ctx['tickets'])
        fila += 2

        # --- Arqueo: efectivo cobrado menos salidas en efectivo --------------
        hoja.cell(fila, 1, 'Salidas de caja (efectivo)')
        salidas_fila = fila
        self._dinero(hoja.cell(fila, 2, -float(ctx['salidas_efectivo'])))
        fila += 1
        hoja.cell(fila, 1, 'Debe haber en caja').font = NEGRITA
        esperado_fila = fila
        esperado = hoja.cell(fila, 2, f'=B{efectivo_fila}+B{salidas_fila}')
        self._dinero(esperado)
        esperado.font = NEGRITA
        fila += 1
        hoja.cell(fila, 1, 'Efectivo contado en caja').font = NEGRITA
        contado = hoja.cell(fila, 2)
        contado.fill = CAPTURA
        self._dinero(contado)
        hoja.cell(fila, 3, 'Escribe aqui lo que hay en el cajon')
        fila += 1
        hoja.cell(fila, 1, 'Diferencia (contado - debe haber)').font = NEGRITA
        diferencia = hoja.cell(
            fila, 2, f'=IF(B{fila - 1}="","",B{fila - 1}-B{esperado_fila})'
        )
        self._dinero(diferencia)
        diferencia.font = NEGRITA
        fila += 2

        # --- Banco: tarjeta y transferencia menos lo pagado desde la cuenta ---
        hoja.cell(fila, 1, 'Entro al banco (tarjeta + transferencia)')
        entro_fila = fila
        self._dinero(hoja.cell(fila, 2, '=' + '+'.join(f'B{f}' for f in filas_banco)))
        fila += 1
        hoja.cell(fila, 1, 'Salidas del banco')
        salidas_banco_fila = fila
        self._dinero(hoja.cell(fila, 2, -float(ctx['salidas_banco'])))
        fila += 1
        hoja.cell(fila, 1, 'Neto en banco').font = NEGRITA
        neto = hoja.cell(fila, 2, f'=B{entro_fila}+B{salidas_banco_fila}')
        self._dinero(neto)
        neto.font = NEGRITA
        fila += 2

        # --- Por usuario ----------------------------------------------------
        fila = self._encabezado(hoja, fila, ['Usuario', 'Cobrado', 'Cobros'])
        for quien, suma, cuantos in ctx['por_usuario']:
            hoja.cell(fila, 1, quien)
            self._dinero(hoja.cell(fila, 2, float(suma)))
            hoja.cell(fila, 3, cuantos)
            fila += 1
        if not ctx['por_usuario']:
            hoja.cell(fila, 1, 'Sin cobros ese dia')
            fila += 1
        fila += 1

        # --- Salidas ---------------------------------------------------------
        if ctx['salidas']:
            fila = self._encabezado(
                hoja, fila, ['Salidas', 'Monto', 'Tipo', 'Concepto', 'Registro', 'Origen']
            )
            primera = fila
            for s in ctx['salidas']:
                hoja.cell(fila, 1, timezone.localtime(s.fecha).strftime('%d/%m/%Y %H:%M'))
                self._dinero(hoja.cell(fila, 2, float(s.monto)))
                hoja.cell(fila, 3, s.get_categoria_display())
                hoja.cell(fila, 4, s.concepto)
                hoja.cell(fila, 5, str(s.usuario) if s.usuario else '-')
                hoja.cell(fila, 6, s.origen)
                fila += 1
            hoja.cell(fila, 1, 'Total salidas').font = NEGRITA
            total_salidas = hoja.cell(fila, 2, f'=SUM(B{primera}:B{fila - 1})')
            self._dinero(total_salidas)
            total_salidas.font = NEGRITA
            fila += 2

        # --- Por dia, solo si es un rango -----------------------------------
        if self.hasta != self.dia:
            por_dia = {}
            for c in ctx['cobros']:
                dia = timezone.localtime(c['fecha']).date()
                suma_dia, cuantos = por_dia.get(dia, (0, 0))
                por_dia[dia] = (suma_dia + c['importe'], cuantos + 1)
            fila = self._encabezado(hoja, fila, ['Dia', 'Cobrado', 'Cobros'])
            dia = self.dia
            while dia <= self.hasta:
                suma_dia, cuantos = por_dia.get(dia, (0, 0))
                hoja.cell(fila, 1, dia.strftime('%d/%m/%Y'))
                self._dinero(hoja.cell(fila, 2, float(suma_dia)))
                hoja.cell(fila, 3, cuantos)
                fila += 1
                dia += timedelta(days=1)
            fila += 1

        # --- Detalle --------------------------------------------------------
        fila = self._encabezado(
            hoja,
            fila,
            ['Fecha', 'Hora', 'Tipo', 'Concepto', 'Cliente', 'Usuario',
             'Forma de pago', 'Importe'],
        )
        primera = fila
        for c in sorted(ctx['cobros'], key=lambda c: c['fecha']):
            local = timezone.localtime(c['fecha'])
            hoja.cell(fila, 1, local.strftime('%d/%m/%Y'))
            hoja.cell(fila, 2, local.strftime('%H:%M'))
            hoja.cell(fila, 3, c['tipo'])
            hoja.cell(fila, 4, f"{c['concepto']} - {c['detalle']}" if c.get('detalle') else c['concepto'])
            hoja.cell(fila, 5, str(c['cliente']) if c['cliente'] else 'Mostrador')
            hoja.cell(fila, 6, str(c['usuario']) if c['usuario'] else '-')
            hoja.cell(fila, 7, c['metodo'])
            self._dinero(hoja.cell(fila, 8, float(c['importe'])))
            fila += 1
        hoja.cell(fila, 7, 'Total').font = NEGRITA
        suma = hoja.cell(fila, 8, f'=SUM(H{primera}:H{fila - 1})' if fila > primera else 0)
        self._dinero(suma)
        suma.font = NEGRITA

        for columna, ancho in zip('ABCDEFGH', [30, 16, 12, 34, 28, 18, 16, 14]):
            hoja.column_dimensions[columna].width = ancho

    @staticmethod
    def _encabezado(hoja, fila, titulos):
        for col, texto in enumerate(titulos, start=1):
            celda = hoja.cell(fila, col, texto)
            celda.font = NEGRITA
            celda.fill = ENCABEZADO
            celda.border = LINEA
            celda.alignment = Alignment(vertical='center')
        return fila + 1

    @staticmethod
    def _dinero(celda):
        celda.number_format = MONEDA
