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

from ventas.views import VentaListView

MONEDA = '"$"#,##0.00;[Red]-"$"#,##0.00'
NEGRITA = Font(bold=True)
TINTA = '1F2430'
GRIS = '6B6F7B'
CAPTURA = PatternFill('solid', fgColor='FFF4CC')
CEBRA = PatternFill('solid', fgColor='F6F6F9')
FINA = Side(style='thin', color='E3E3EA')
LINEA = Border(bottom=FINA)
TOTAL = Border(top=Side(style='medium', color=TINTA))

#: Las tarjetas de arriba: lo que se busca al abrir el archivo.
COLORES = {
    'caja': '1B6B44',
    'banco': '1F4E9A',
    'salidas': 'C2361A',
    'cobrado': '3D3F4A',
}


def miles(monto):
    """6 000 como en el resto del sistema, no 6,000."""
    return f'{monto:,.0f}'.replace(',', ' ')


def relleno(color):
    return PatternFill('solid', fgColor=color)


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
        """
        Arriba lo que se busca al abrir: cuanto debe haber en caja y en el
        banco, cuanto salio y cuanto se cobro, en tarjetas grandes. Debajo el
        cuadre de cada uno y el detalle. Sin cuadricula, para que se lea como
        un reporte y no como una hoja de calculo.

        Las cifras van ya calculadas (no formulas): asi se ven tambien en la
        vista previa del telefono, que no calcula.
        """
        hoja.sheet_view.showGridLines = False
        hoja.column_dimensions['A'].width = 2
        anchos = [32, 16, 24, 34, 24, 18, 16, 15]
        for columna, ancho in zip('BCDEFGHI', anchos):
            hoja.column_dimensions[columna].width = ancho

        sede = ctx['sucursal_vista'].nombre if ctx['sucursal_vista'] else 'Todas las sucursales'
        generado = timezone.localtime().strftime('%d/%m/%Y %H:%M')
        if self.hasta == self.dia:
            periodo = f'{self.dia:%d/%m/%Y}'
        else:
            periodo = f'Del {self.dia:%d/%m/%Y} al {self.hasta:%d/%m/%Y}'

        # --- Encabezado -----------------------------------------------------
        hoja.row_dimensions[2].height = 30
        celda = hoja.cell(2, 2, f'Corte de caja  ·  {self.gym.nombre}')
        celda.font = Font(bold=True, size=18, color=TINTA)
        celda = hoja.cell(3, 2, f'{periodo}   ·   {sede}')
        celda.font = Font(bold=True, size=12, color=COLORES['banco'])
        celda = hoja.cell(4, 2, f'Generado el {generado} por {self.request.user}')
        celda.font = Font(size=9, color=GRIS)

        efectivo = float(ctx['efectivo_cobrado'])
        salidas_caja = float(ctx['salidas_efectivo'])
        salidas_banco = float(ctx['salidas_banco'])
        en_caja = float(ctx['efectivo_en_caja'])
        neto_banco = float(ctx['neto_banco'])
        metodos = dict(ctx['metodos'])

        # --- Tarjetas -------------------------------------------------------
        tarjetas = [
            ('caja', 'DEBE HABER EN CAJA', en_caja,
             f'Efectivo {miles(efectivo)}  −  salidas {miles(salidas_caja)}'),
            ('banco', 'NETO EN BANCO', neto_banco,
             f'Tarjeta y transf. {miles(float(ctx["entro_banco"]))}  −  salidas {miles(salidas_banco)}'),
            ('salidas', 'SALIDAS', salidas_caja + salidas_banco,
             f'Caja {miles(salidas_caja)}  ·  banco {miles(salidas_banco)}'),
            ('cobrado', 'COBRADO', float(ctx['total_dia']),
             f'{ctx["tickets"]} cobro{"s" if ctx["tickets"] != 1 else ""}'),
        ]
        hoja.row_dimensions[6].height = 22
        hoja.row_dimensions[7].height = 38
        hoja.row_dimensions[8].height = 22
        for n, (clave, etiqueta, valor, nota) in enumerate(tarjetas):
            col = 2 + n * 2
            fondo = relleno(COLORES[clave])
            for fila in (6, 7, 8):
                hoja.merge_cells(start_row=fila, start_column=col, end_row=fila, end_column=col + 1)
                for c in (col, col + 1):
                    hoja.cell(fila, c).fill = fondo
                    # Linea blanca entre tarjetas: se leen como piezas separadas.
                    hoja.cell(fila, c).border = Border(
                        left=Side(style='thick', color='FFFFFF') if c == col else None,
                        right=Side(style='thick', color='FFFFFF') if c == col + 1 else None,
                    )
            celda = hoja.cell(6, col, etiqueta)
            celda.font = Font(bold=True, size=9, color='FFFFFF')
            celda.alignment = Alignment(horizontal='left', vertical='bottom', indent=1)
            celda = hoja.cell(7, col, valor)
            celda.font = Font(bold=True, size=22, color='FFFFFF')
            celda.number_format = '"$"#,##0;-"$"#,##0'
            celda.alignment = Alignment(horizontal='left', vertical='center', indent=1)
            celda = hoja.cell(8, col, nota)
            celda.font = Font(size=9, color='FFFFFF')
            celda.alignment = Alignment(horizontal='left', vertical='top', indent=1)

        # --- Cuadre de caja y de banco, lado a lado --------------------------
        fila = 11
        self._seccion(hoja, fila, 2, 'Caja', COLORES['caja'])
        self._seccion(hoja, fila, 5, 'Banco', COLORES['banco'])
        caja = [
            ('Efectivo cobrado', efectivo, False),
            ('Salidas de caja (efectivo)', -salidas_caja, False),
            ('Debe haber en caja', en_caja, True),
        ]
        banco = [
            ('Tarjeta', float(metodos.get('Tarjeta', 0)), False),
            ('Transferencia', float(metodos.get('Transferencia', 0)), False),
            ('Salidas del banco', -salidas_banco, False),
            ('Neto en banco', neto_banco, True),
        ]
        for lado, renglones in ((2, caja), (5, banco)):
            f = fila + 1
            for etiqueta, monto, es_total in renglones:
                a = hoja.cell(f, lado, etiqueta)
                b = hoja.cell(f, lado + 1, monto)
                self._dinero(b)
                b.alignment = Alignment(horizontal='right')
                if es_total:
                    for c in (a, b):
                        c.font = Font(bold=True, size=12, color=TINTA)
                        c.border = TOTAL
                else:
                    a.font = Font(color=GRIS)
                    for c in (a, b):
                        c.border = LINEA
                f += 1
            if lado == 2:
                # Para el arqueo: lo que se cuenta en el cajon y la diferencia.
                esperado_fila = f - 1
                hoja.cell(f, 2, 'Efectivo contado en caja').font = NEGRITA
                contado = hoja.cell(f, 3)
                contado.fill = CAPTURA
                contado.border = Border(
                    left=FINA, right=FINA, top=FINA, bottom=FINA
                )
                self._dinero(contado)
                nota = hoja.cell(f + 1, 2, 'Escribe arriba lo que hay en el cajon')
                nota.font = Font(size=9, italic=True, color=GRIS)
                hoja.cell(f + 2, 2, 'Diferencia (contado - debe haber)').font = NEGRITA
                diferencia = hoja.cell(
                    f + 2, 3, f'=IF(C{f}="","",C{f}-C{esperado_fila})'
                )
                self._dinero(diferencia)
                diferencia.font = NEGRITA
                fin_caja = f + 3
            else:
                fin_banco = f
        fila = max(fin_caja, fin_banco) + 2

        # --- Por usuario ----------------------------------------------------
        fila = self._titulo(hoja, fila, 'Lo que cobro cada quien')
        fila = self._encabezado(hoja, fila, ['Usuario', 'Cobrado', 'Cobros'])
        for n, (quien, suma, cuantos) in enumerate(ctx['por_usuario']):
            self._renglon(hoja, fila, n, [quien, float(suma), cuantos], dinero=[1])
            fila += 1
        if not ctx['por_usuario']:
            hoja.cell(fila, 2, 'Sin cobros').font = Font(color=GRIS, italic=True)
            fila += 1
        fila += 1

        # --- Salidas ---------------------------------------------------------
        if ctx['salidas']:
            fila = self._titulo(hoja, fila, 'Salidas')
            fila = self._encabezado(
                hoja, fila, ['Fecha', 'Monto', 'Tipo', 'Concepto', 'Registro', 'Origen']
            )
            for n, s in enumerate(ctx['salidas']):
                self._renglon(hoja, fila, n, [
                    timezone.localtime(s.fecha).strftime('%d/%m/%Y %H:%M'),
                    float(s.monto), s.get_categoria_display(), s.concepto,
                    str(s.usuario) if s.usuario else '-', s.origen,
                ], dinero=[1])
                fila += 1
            self._total(hoja, fila, 2, 'Total salidas', float(ctx['total_salidas']), 3)
            fila += 2

        # --- Por dia, solo si es un rango -----------------------------------
        if self.hasta != self.dia:
            por_dia = {}
            for c in ctx['cobros']:
                dia = timezone.localtime(c['fecha']).date()
                suma_dia, cuantos = por_dia.get(dia, (0, 0))
                por_dia[dia] = (suma_dia + c['importe'], cuantos + 1)
            fila = self._titulo(hoja, fila, 'Por dia')
            fila = self._encabezado(hoja, fila, ['Dia', 'Cobrado', 'Cobros'])
            dia, n = self.dia, 0
            while dia <= self.hasta:
                suma_dia, cuantos = por_dia.get(dia, (0, 0))
                self._renglon(hoja, fila, n, [dia.strftime('%d/%m/%Y'), float(suma_dia), cuantos], dinero=[1])
                fila += 1
                n += 1
                dia += timedelta(days=1)
            fila += 1

        # --- Detalle --------------------------------------------------------
        fila = self._titulo(hoja, fila, 'Detalle de cobros')
        fila = self._encabezado(
            hoja,
            fila,
            ['Fecha', 'Hora', 'Tipo', 'Concepto', 'Cliente', 'Usuario',
             'Forma de pago', 'Importe'],
        )
        for n, c in enumerate(sorted(ctx['cobros'], key=lambda c: c['fecha'])):
            local = timezone.localtime(c['fecha'])
            self._renglon(hoja, fila, n, [
                local.strftime('%d/%m/%Y'), local.strftime('%H:%M'), c['tipo'],
                f"{c['concepto']} - {c['detalle']}" if c.get('detalle') else c['concepto'],
                str(c['cliente']) if c['cliente'] else 'Mostrador',
                str(c['usuario']) if c['usuario'] else '-',
                c['metodo'], float(c['importe']),
            ], dinero=[7])
            fila += 1
        self._total(hoja, fila, 8, 'Total', float(ctx['total_dia']), 9)

        # Impreso: todo a lo ancho de una hoja.
        hoja.page_setup.orientation = 'landscape'
        hoja.page_setup.fitToWidth = 1
        hoja.page_setup.fitToHeight = 0
        hoja.sheet_properties.pageSetUpPr.fitToPage = True

    @staticmethod
    def _seccion(hoja, fila, col, texto, color):
        for c in (col, col + 1):
            hoja.cell(fila, c).fill = relleno(color)
        celda = hoja.cell(fila, col, texto.upper())
        celda.font = Font(bold=True, size=10, color='FFFFFF')
        celda.alignment = Alignment(indent=1, vertical='center')
        hoja.row_dimensions[fila].height = 20

    @staticmethod
    def _titulo(hoja, fila, texto):
        celda = hoja.cell(fila, 2, texto)
        celda.font = Font(bold=True, size=12, color=TINTA)
        return fila + 1

    @classmethod
    def _renglon(cls, hoja, fila, n, valores, dinero=()):
        for i, valor in enumerate(valores):
            celda = hoja.cell(fila, 2 + i, valor)
            celda.border = LINEA
            if n % 2:
                celda.fill = CEBRA
            if i in dinero:
                cls._dinero(celda)

    @classmethod
    def _total(cls, hoja, fila, col_etiqueta, etiqueta, valor, col_valor):
        a = hoja.cell(fila, col_etiqueta, etiqueta)
        b = hoja.cell(fila, col_valor, valor)
        cls._dinero(b)
        for c in (a, b):
            c.font = Font(bold=True, color=TINTA)
            c.border = TOTAL

    @staticmethod
    def _encabezado(hoja, fila, titulos):
        for col, texto in enumerate(titulos, start=2):
            celda = hoja.cell(fila, col, texto)
            celda.font = Font(bold=True, size=10, color='FFFFFF')
            celda.fill = relleno(TINTA)
            celda.alignment = Alignment(vertical='center', indent=1 if col == 2 else 0)
        hoja.row_dimensions[fila].height = 20
        return fila + 1

    @staticmethod
    def _dinero(celda):
        celda.number_format = MONEDA
