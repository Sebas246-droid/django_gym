"""
Reporte de ventas y asistencia en Excel, de un mes o de un rango de fechas.

Sale de las mismas cuentas que el tablero (core.reportes), asi que lo que dice
el archivo es lo que se ve en pantalla. Una hoja por tema: el resumen para el
dueno, el dia por dia con su grafica, y el detalle de ingresos, salidas y
entradas para quien quiera revisar renglon por renglon.
"""

from datetime import datetime, timedelta

from django.http import HttpResponse
from django.utils import timezone
from django.views import View
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from core import excel_estilo as e
from core.mixins import AdminRequiredMixin, GymRequiredMixin
from core.reportes import Periodo, fin_de_mes, local, mes_de

MONEDA = '"$"#,##0.00'
TITULO = Font(bold=True, size=14)
NEGRITA = Font(bold=True)
TENUE = Font(color='777777')
TOTAL = PatternFill('solid', fgColor='F3F3F7')
POSITIVO = Font(bold=True, color='1B7A3A')
NEGATIVO = Font(bold=True, color='B42318')

MESES = [
    'enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio',
    'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre',
]


class ReporteExcelView(AdminRequiredMixin, GymRequiredMixin, View):
    #: Mas de un ano en un archivo ya no se lee, y pesa.
    MAX_DIAS = 366

    def _fecha(self, nombre):
        try:
            return datetime.strptime(self.request.GET.get(nombre, ''), '%Y-%m-%d').date()
        except ValueError:
            return None

    def _rango(self):
        hoy = timezone.localdate()
        if self.request.GET.get('modo') == 'rango':
            desde = self._fecha('desde') or hoy.replace(day=1)
            hasta = self._fecha('hasta') or hoy
            desde, hasta = min(desde, hasta), max(desde, hasta)
            hasta = min(hasta, hoy, desde + timedelta(days=self.MAX_DIAS - 1))
            desde = min(desde, hasta)
            return desde, hasta, f'{desde:%d/%m/%Y} al {hasta:%d/%m/%Y}'
        inicio = min(mes_de(self.request.GET.get('mes'), hoy), hoy.replace(day=1))
        hasta = min(fin_de_mes(inicio), hoy)
        return inicio, hasta, f'{MESES[inicio.month - 1].capitalize()} {inicio.year}'

    def _sede(self):
        pedida = self.request.GET.get('sucursal', '')
        if pedida.isdigit():
            return self.sucursales.filter(pk=pedida).first()
        return None

    def get(self, request):
        desde, hasta, nombre_periodo = self._rango()
        sede = self._sede()
        periodo = Periodo(self.gym, desde, hasta, sede)

        libro = Workbook()
        self._resumen(libro.active, periodo, nombre_periodo, sede)
        self._por_dia(libro.create_sheet('Por dia'), periodo)
        self._ingresos(libro.create_sheet('Ingresos'), periodo)
        self._salidas(libro.create_sheet('Salidas'), periodo)
        self._asistencias(libro.create_sheet('Asistencias'), periodo)

        if desde.day == 1 and hasta in (fin_de_mes(desde), timezone.localdate()) \
                and request.GET.get('modo') != 'rango':
            archivo = f'reporte-{desde:%Y-%m}.xlsx'
        else:
            archivo = f'reporte-{desde:%Y-%m-%d}-al-{hasta:%Y-%m-%d}.xlsx'
        respuesta = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        respuesta['Content-Disposition'] = f'attachment; filename="{archivo}"'
        libro.save(respuesta)
        return respuesta

    # --- Ayudas -----------------------------------------------------------

    @staticmethod
    def _encabezado(hoja, fila, titulos):
        hoja.sheet_view.showGridLines = False
        for col, titulo in enumerate(titulos, start=1):
            celda = hoja.cell(row=fila, column=col, value=titulo)
            celda.font = Font(bold=True, color='FFFFFF')
            celda.fill = e.relleno(e.TINTA)
        hoja.row_dimensions[fila].height = 20
        hoja.freeze_panes = hoja.cell(row=fila + 1, column=1)

    @staticmethod
    def _anchos(hoja, anchos):
        for col, ancho in enumerate(anchos, start=1):
            hoja.column_dimensions[get_column_letter(col)].width = ancho

    def _tabla_montos(self, hoja, fila, titulo, pares, total):
        fila = e.titulo(hoja, fila, titulo)
        fila = e.cabecera_tabla(hoja, fila, ['Concepto', 'Monto', '% del total'])
        if not pares:
            hoja.cell(row=fila, column=2, value='Sin movimientos').font = TENUE
            return fila + 2
        for n, (nombre, monto) in enumerate(pares):
            e.renglon(
                hoja, fila, n,
                [nombre, float(monto), float(monto / total) if total else 0],
                dinero=[1], formatos={2: '0%'},
            )
            fila += 1
        return fila + 1

    # --- Hojas ------------------------------------------------------------

    def _resumen(self, hoja, p, nombre_periodo, sede):
        """
        Lo primero que se ve: tarjetas con lo que debe haber en caja y en el
        banco por lo del periodo, lo que salio y la utilidad; debajo las
        cifras y de donde vino y a donde se fue el dinero.
        """
        hoja.title = 'Resumen'
        # Pares de columnas de ~46 de ancho: las cuatro tarjetas salen iguales.
        e.preparar(hoja, [26, 16, 14, 28, 26, 16, 14, 28])
        e.encabezado(
            hoja,
            f'Reporte de ventas y asistencia  ·  {self.gym.nombre}',
            f'{nombre_periodo}   ·   {sede.nombre if sede else "Todas las sucursales"}',
            f'Generado el {timezone.localtime():%d/%m/%Y %H:%M} por {self.request.user}',
        )

        metodos = dict(p.ingresos_por_metodo)
        efectivo = metodos.get('Efectivo', 0)
        al_banco = metodos.get('Tarjeta', 0) + metodos.get('Transferencia', 0)
        salidas_caja = sum((s.monto for s in p.salidas if s.de_caja), 0)
        salidas_banco = p.total_salidas - salidas_caja
        fila = e.tarjetas(hoja, 6, [
            ('caja', 'DEBE HABER EN CAJA', efectivo - salidas_caja,
             f'Efectivo {e.miles(efectivo)}  −  salidas {e.miles(salidas_caja)}'),
            ('banco', 'NETO EN BANCO', al_banco - salidas_banco,
             f'Tarjeta y transf. {e.miles(al_banco)}  −  salidas {e.miles(salidas_banco)}'),
            ('salidas', 'SALIDAS', p.total_salidas,
             f'Caja {e.miles(salidas_caja)}  ·  banco {e.miles(salidas_banco)}'),
            ('neutro', 'UTILIDAD', p.utilidad,
             f'Ingresos {e.miles(p.total_ingresos)}  −  salidas {e.miles(p.total_salidas)}'),
        ])
        fila += 2

        # Cifras a la izquierda; caja y banco a la derecha.
        inicio = fila
        fila = e.titulo(hoja, fila, 'Cifras del periodo')
        cifras = [
            ('Ingresos', p.total_ingresos, MONEDA),
            ('Salidas', p.total_salidas, MONEDA),
            ('Utilidad (ingresos - salidas)', p.utilidad, MONEDA),
            ('Entradas de socios', p.total_entradas, '0'),
            ('Socios distintos que vinieron', p.socios_distintos, '0'),
            ('Socios nuevos', p.socios_nuevos, '0'),
            ('Membresias vendidas', p.membresias_vendidas, '0'),
            ('Cobros registrados', len(p.ingresos), '0'),
        ]
        for n, (nombre, valor, formato) in enumerate(cifras):
            e.renglon(hoja, fila, n, [nombre, float(valor)], formatos={1: formato})
            if nombre.startswith('Utilidad'):
                hoja.cell(fila, 3).font = POSITIVO if valor >= 0 else NEGATIVO
                hoja.cell(fila, 2).font = NEGRITA
            fila += 1

        derecha = inicio
        e.seccion(hoja, derecha, 6, 'Caja', 'caja')
        derecha = e.cuadre(hoja, derecha + 1, 6, [
            ('Efectivo cobrado', efectivo),
            ('Salidas de caja (efectivo)', -salidas_caja),
            ('Debe haber en caja', efectivo - salidas_caja),
        ]) + 1
        e.seccion(hoja, derecha, 6, 'Banco', 'banco')
        e.cuadre(hoja, derecha + 1, 6, [
            ('Tarjeta', metodos.get('Tarjeta', 0)),
            ('Transferencia', metodos.get('Transferencia', 0)),
            ('Salidas del banco', -salidas_banco),
            ('Neto en banco', al_banco - salidas_banco),
        ])
        fila = max(fila, derecha + 6) + 1

        fila = self._tabla_montos(
            hoja, fila, 'Ingresos por concepto', p.ingresos_por_tipo, p.total_ingresos
        )
        fila = self._tabla_montos(
            hoja, fila, 'Ingresos por forma de pago', p.ingresos_por_metodo, p.total_ingresos
        )
        self._tabla_montos(
            hoja, fila, 'Salidas por tipo de gasto', p.salidas_por_categoria, p.total_salidas
        )
        e.imprimir_a_lo_ancho(hoja)

    def _por_dia(self, hoja, p):
        self._encabezado(hoja, 1, ['Fecha', 'Ingresos', 'Salidas', 'Utilidad', 'Entradas'])
        fila = 2
        for d in p.por_dia:
            hoja.cell(row=fila, column=1, value=d['dia']).number_format = 'DD/MM/YYYY'
            for col, clave in ((2, 'ingresos'), (3, 'salidas'), (4, 'utilidad')):
                hoja.cell(row=fila, column=col, value=float(d[clave])).number_format = MONEDA
            hoja.cell(row=fila, column=5, value=d['entradas'])
            fila += 1
        ultima = fila - 1
        hoja.cell(row=fila, column=1, value='Total').font = NEGRITA
        for col in range(2, 6):
            letra = get_column_letter(col)
            celda = hoja.cell(row=fila, column=col, value=f'=SUM({letra}2:{letra}{ultima})')
            celda.font = NEGRITA
            celda.fill = TOTAL
            if col < 5:
                celda.number_format = MONEDA
        hoja.cell(row=fila, column=1).fill = TOTAL
        self._anchos(hoja, [13, 15, 15, 15, 11])

        if ultima >= 2:
            grafica = BarChart()
            grafica.title = 'Ingresos y salidas por dia'
            grafica.y_axis.title = 'Pesos'
            grafica.y_axis.numFmt = '"$"#,##0'
            grafica.height = 9
            grafica.width = 24
            datos = Reference(hoja, min_col=2, max_col=3, min_row=1, max_row=ultima)
            grafica.add_data(datos, titles_from_data=True)
            grafica.set_categories(Reference(hoja, min_col=1, min_row=2, max_row=ultima))
            grafica.series[0].graphicalProperties.solidFill = '257DE0'
            grafica.series[1].graphicalProperties.solidFill = 'F47230'
            hoja.add_chart(grafica, 'G2')

    def _ingresos(self, hoja, p):
        self._encabezado(hoja, 1, [
            'Fecha', 'Hora', 'Tipo', 'Concepto', 'Cliente', 'Forma de pago',
            'Cobro', 'Sucursal', 'Importe',
        ])
        fila = 2
        for f in p.ingresos:
            valores = [
                f['fecha'].date(), f['fecha'].strftime('%H:%M'), f['tipo'], f['concepto'],
                f['cliente'], f['metodo'], f['usuario'], f['sucursal'], float(f['importe']),
            ]
            for col, valor in enumerate(valores, start=1):
                hoja.cell(row=fila, column=col, value=valor)
            hoja.cell(row=fila, column=1).number_format = 'DD/MM/YYYY'
            hoja.cell(row=fila, column=9).number_format = MONEDA
            fila += 1
        self._fila_total(hoja, fila, 9)
        self._anchos(hoja, [12, 7, 11, 30, 28, 15, 20, 16, 13])

    def _salidas(self, hoja, p):
        self._encabezado(hoja, 1, [
            'Fecha', 'Hora', 'Tipo de gasto', 'Concepto', 'Origen',
            'Registro', 'Sucursal', 'Nota', 'Monto',
        ])
        fila = 2
        for s in p.salidas:
            momento = local(s.fecha)
            valores = [
                momento.date(), momento.strftime('%H:%M'), s.get_categoria_display(),
                s.concepto, s.origen, str(s.usuario or ''),
                s.sucursal.nombre if s.sucursal else '', s.nota, float(s.monto),
            ]
            for col, valor in enumerate(valores, start=1):
                hoja.cell(row=fila, column=col, value=valor)
            hoja.cell(row=fila, column=1).number_format = 'DD/MM/YYYY'
            hoja.cell(row=fila, column=9).number_format = MONEDA
            fila += 1
        self._fila_total(hoja, fila, 9)
        self._anchos(hoja, [12, 7, 20, 30, 15, 20, 16, 26, 13])

    def _asistencias(self, hoja, p):
        self._encabezado(hoja, 1, [
            'Fecha', 'Hora', 'Numero', 'Socio', 'Sucursal', 'Entrenamiento',
        ])
        fila = 2
        for a in p.entradas:
            momento = local(a.fecha_hora)
            valores = [
                momento.date(), momento.strftime('%H:%M'), a.cliente.numero_usuario,
                a.cliente.nombre, a.sucursal.nombre if a.sucursal else '',
                a.entrenamiento.nombre if a.entrenamiento else '',
            ]
            for col, valor in enumerate(valores, start=1):
                hoja.cell(row=fila, column=col, value=valor)
            hoja.cell(row=fila, column=1).number_format = 'DD/MM/YYYY'
            fila += 1
        hoja.cell(row=fila, column=1, value='Total de entradas').font = NEGRITA
        hoja.cell(row=fila, column=4, value=len(p.entradas)).font = NEGRITA
        self._anchos(hoja, [12, 7, 9, 32, 16, 22])

    @staticmethod
    def _fila_total(hoja, fila, col):
        letra = get_column_letter(col)
        hoja.cell(row=fila, column=1, value='Total').font = NEGRITA
        if fila > 2:
            celda = hoja.cell(row=fila, column=col, value=f'=SUM({letra}2:{letra}{fila - 1})')
        else:
            celda = hoja.cell(row=fila, column=col, value=0)
        celda.font = NEGRITA
        celda.number_format = MONEDA
        celda.alignment = Alignment(horizontal='right')
