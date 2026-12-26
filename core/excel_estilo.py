"""
El estilo de los Excel que se descargan (corte del dia y reporte del mes).

Los dos abren igual: arriba el titulo y el periodo, luego tarjetas grandes de
color con lo que se busca al abrir el archivo, y debajo tablas con
encabezado oscuro, renglones alternados y sin cuadricula. Asi se leen como un
reporte y no como una hoja de calculo.
"""

from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

TINTA = '1F2430'
GRIS = '6B6F7B'
COLORES = {
    'caja': '1B6B44',
    'banco': '1F4E9A',
    'salidas': 'C2361A',
    'neutro': '3D3F4A',
}
MONEDA = '"$"#,##0.00;[Red]-"$"#,##0.00'
CEBRA = PatternFill('solid', fgColor='F6F6F9')
FINA = Side(style='thin', color='E3E3EA')
LINEA = Border(bottom=FINA)
TOTAL = Border(top=Side(style='medium', color=TINTA))
BLANCA = Side(style='thick', color='FFFFFF')


def relleno(color):
    return PatternFill('solid', fgColor=color)


def miles(monto):
    """6 000 como en el resto del sistema, no 6,000."""
    return f'{monto:,.0f}'.replace(',', ' ')


def preparar(hoja, anchos):
    """Sin cuadricula, columna A de margen y los anchos desde la B."""
    hoja.sheet_view.showGridLines = False
    hoja.column_dimensions['A'].width = 2
    for i, ancho in enumerate(anchos):
        hoja.column_dimensions[chr(ord('B') + i)].width = ancho


def encabezado(hoja, titulo, periodo, detalle):
    """Titulo grande, el periodo en azul y una linea chica de detalle."""
    hoja.row_dimensions[2].height = 30
    hoja.cell(2, 2, titulo).font = Font(bold=True, size=18, color=TINTA)
    hoja.cell(3, 2, periodo).font = Font(bold=True, size=12, color=COLORES['banco'])
    hoja.cell(4, 2, detalle).font = Font(size=9, color=GRIS)


def tarjetas(hoja, fila, piezas):
    """
    Una fila de tarjetas de color, cada una de dos columnas desde la B.
    `piezas`: (color, ETIQUETA, valor en pesos, nota chica).
    """
    hoja.row_dimensions[fila].height = 22
    hoja.row_dimensions[fila + 1].height = 38
    hoja.row_dimensions[fila + 2].height = 22
    for n, (color, etiqueta, valor, nota) in enumerate(piezas):
        col = 2 + n * 2
        fondo = relleno(COLORES[color])
        for f in (fila, fila + 1, fila + 2):
            hoja.merge_cells(start_row=f, start_column=col, end_row=f, end_column=col + 1)
            for c in (col, col + 1):
                hoja.cell(f, c).fill = fondo
                # Linea blanca entre tarjetas: se leen como piezas separadas.
                hoja.cell(f, c).border = Border(
                    left=BLANCA if c == col else None,
                    right=BLANCA if c == col + 1 else None,
                )
        celda = hoja.cell(fila, col, etiqueta)
        celda.font = Font(bold=True, size=9, color='FFFFFF')
        celda.alignment = Alignment(horizontal='left', vertical='bottom', indent=1)
        celda = hoja.cell(fila + 1, col, float(valor))
        celda.font = Font(bold=True, size=22, color='FFFFFF')
        celda.number_format = '"$"#,##0;-"$"#,##0'
        celda.alignment = Alignment(horizontal='left', vertical='center', indent=1)
        celda = hoja.cell(fila + 2, col, nota)
        celda.font = Font(size=9, color='FFFFFF')
        celda.alignment = Alignment(horizontal='left', vertical='top', indent=1)
    return fila + 3


def seccion(hoja, fila, col, texto, color):
    """Barra de color con el nombre de un bloque (Caja, Banco...)."""
    for c in (col, col + 1):
        hoja.cell(fila, c).fill = relleno(COLORES[color])
    celda = hoja.cell(fila, col, texto.upper())
    celda.font = Font(bold=True, size=10, color='FFFFFF')
    celda.alignment = Alignment(indent=1, vertical='center')
    hoja.row_dimensions[fila].height = 20


def cuadre(hoja, fila, col, renglones):
    """
    Etiqueta y monto, uno por renglon; el ultimo es el resultado, en negritas
    y con raya arriba. Regresa la fila siguiente.
    """
    for i, (etiqueta, monto) in enumerate(renglones):
        a = hoja.cell(fila, col, etiqueta)
        b = hoja.cell(fila, col + 1, float(monto))
        b.number_format = MONEDA
        b.alignment = Alignment(horizontal='right')
        if i == len(renglones) - 1:
            for c in (a, b):
                c.font = Font(bold=True, size=12, color=TINTA)
                c.border = TOTAL
        else:
            a.font = Font(color=GRIS)
            for c in (a, b):
                c.border = LINEA
        fila += 1
    return fila


def titulo(hoja, fila, texto):
    hoja.cell(fila, 2, texto).font = Font(bold=True, size=12, color=TINTA)
    return fila + 1


def cabecera_tabla(hoja, fila, titulos):
    for col, texto in enumerate(titulos, start=2):
        celda = hoja.cell(fila, col, texto)
        celda.font = Font(bold=True, size=10, color='FFFFFF')
        celda.fill = relleno(TINTA)
        celda.alignment = Alignment(vertical='center', indent=1 if col == 2 else 0)
    hoja.row_dimensions[fila].height = 20
    return fila + 1


def renglon(hoja, fila, n, valores, dinero=(), formatos=None):
    for i, valor in enumerate(valores):
        celda = hoja.cell(fila, 2 + i, valor)
        celda.border = LINEA
        if n % 2:
            celda.fill = CEBRA
        if i in dinero:
            celda.number_format = MONEDA
        elif formatos and i in formatos:
            celda.number_format = formatos[i]


def total(hoja, fila, col_etiqueta, etiqueta, valor, col_valor):
    a = hoja.cell(fila, col_etiqueta, etiqueta)
    b = hoja.cell(fila, col_valor, float(valor))
    b.number_format = MONEDA
    for c in (a, b):
        c.font = Font(bold=True, color=TINTA)
        c.border = TOTAL


def imprimir_a_lo_ancho(hoja):
    hoja.page_setup.orientation = 'landscape'
    hoja.page_setup.fitToWidth = 1
    hoja.page_setup.fitToHeight = 0
    hoja.sheet_properties.pageSetUpPr.fitToPage = True
