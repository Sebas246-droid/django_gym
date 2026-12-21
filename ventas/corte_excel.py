"""
El corte de caja del dia en Excel.

Sale de la misma pantalla de Cobros del dia, asi que las cifras son las
mismas que se ven ahi: mismo dia, misma sucursal, mismas reglas. Trae ademas
una casilla para el efectivo contado y la diferencia contra lo que dice el
sistema, que es para lo que se imprime un corte.
"""

from django.http import HttpResponse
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
    def render_to_response(self, context, **kwargs):
        libro = Workbook()
        hoja = libro.active
        hoja.title = 'Corte'
        self._llenar(hoja, context)

        nombre = f'corte-{context["dia"]:%Y-%m-%d}.xlsx'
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
        hoja['A2'] = f'Dia: {ctx["dia"]:%d/%m/%Y}    Sucursal: {sede}'
        hoja['A3'] = f'Generado el {generado} por {self.request.user}'
        fila = 5

        # --- Resumen por metodo, con el arqueo del efectivo -----------------
        fila = self._encabezado(hoja, fila, ['Forma de pago', 'Sistema'])
        efectivo_fila = None
        primera = fila
        for etiqueta, importe in ctx['metodos']:
            hoja.cell(fila, 1, etiqueta)
            self._dinero(hoja.cell(fila, 2, float(importe)))
            if etiqueta == 'Efectivo':
                efectivo_fila = fila
            fila += 1
        hoja.cell(fila, 1, 'Total cobrado').font = NEGRITA
        total = hoja.cell(fila, 2, f'=SUM(B{primera}:B{fila - 1})')
        self._dinero(total)
        total.font = NEGRITA
        fila += 1
        hoja.cell(fila, 1, 'Numero de cobros')
        hoja.cell(fila, 2, ctx['tickets'])
        fila += 2

        hoja.cell(fila, 1, 'Efectivo contado en caja').font = NEGRITA
        contado = hoja.cell(fila, 2)
        contado.fill = CAPTURA
        self._dinero(contado)
        hoja.cell(fila, 3, 'Escribe aqui lo que hay en el cajon')
        fila += 1
        hoja.cell(fila, 1, 'Diferencia (contado - sistema)').font = NEGRITA
        diferencia = hoja.cell(
            fila, 2, f'=IF(B{fila - 1}="","",B{fila - 1}-B{efectivo_fila})'
        )
        self._dinero(diferencia)
        diferencia.font = NEGRITA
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

        # --- Detalle --------------------------------------------------------
        fila = self._encabezado(
            hoja,
            fila,
            ['Hora', 'Tipo', 'Concepto', 'Cliente', 'Usuario', 'Forma de pago', 'Importe'],
        )
        primera = fila
        for c in sorted(ctx['cobros'], key=lambda c: c['fecha']):
            hoja.cell(fila, 1, timezone.localtime(c['fecha']).strftime('%H:%M'))
            hoja.cell(fila, 2, c['tipo'])
            hoja.cell(fila, 3, c['concepto'])
            hoja.cell(fila, 4, str(c['cliente']) if c['cliente'] else 'Mostrador')
            hoja.cell(fila, 5, str(c['usuario']) if c['usuario'] else '-')
            hoja.cell(fila, 6, c['metodo'])
            self._dinero(hoja.cell(fila, 7, float(c['importe'])))
            fila += 1
        hoja.cell(fila, 6, 'Total').font = NEGRITA
        suma = hoja.cell(fila, 7, f'=SUM(G{primera}:G{fila - 1})' if fila > primera else 0)
        self._dinero(suma)
        suma.font = NEGRITA

        for columna, ancho in zip('ABCDEFG', [30, 16, 34, 28, 18, 16, 14]):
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
