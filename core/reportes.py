"""
Las cifras de un periodo: lo que entro, lo que salio y quien vino.

Lo usan el tablero y el reporte en Excel, para que las dos pantallas den
exactamente los mismos numeros. Sigue las reglas del corte de caja:

- Ingresos son lo cobrado en caja, las membresias cobradas desde su pantalla
  (solo lo que entregaron al venderlas) y los abonos. Una membresia vendida en
  caja ya viene dentro del total de esa venta: contarla aparte la duplicaria.
- Salidas son los gastos y retiros que no se cancelaron.
- Entradas son las checadas de entrada de socios; las del staff son horas de
  trabajo, no visitas.
"""

from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone
from django.utils.functional import cached_property

from clientes.models import Abono, Asistencia, Cliente, ClienteMembresia
from ventas.models import Salida, Venta

CERO = Decimal('0')


def local(momento):
    return timezone.localtime(momento)


def mes_de(texto, hoy=None):
    """'2026-12' -> 1 de diciembre. Lo que no se entiende es el mes en curso."""
    hoy = hoy or timezone.localdate()
    try:
        anio, mes = (int(p) for p in (texto or '').split('-'))
        return date(anio, mes, 1)
    except (TypeError, ValueError):
        return hoy.replace(day=1)


def fin_de_mes(inicio):
    siguiente = (inicio.replace(day=28) + timedelta(days=4)).replace(day=1)
    return siguiente - timedelta(days=1)


def mes_anterior(inicio):
    return (inicio - timedelta(days=1)).replace(day=1)


class Periodo:
    def __init__(self, gym, desde, hasta, sede=None):
        self.gym = gym
        self.desde = desde
        self.hasta = hasta
        self.sede = sede

    @property
    def dias(self):
        return [
            self.desde + timedelta(days=n)
            for n in range((self.hasta - self.desde).days + 1)
        ]

    # --- Ingresos ---------------------------------------------------------

    @cached_property
    def ingresos(self):
        """Cada cobro del periodo, de donde venga, del mas viejo al mas nuevo."""
        filas = []
        ventas = Venta.objects.filter(
            gym=self.gym,
            estado=Venta.CONFIRMADA,
            fecha__date__gte=self.desde,
            fecha__date__lte=self.hasta,
        ).select_related('cliente', 'usuario', 'sucursal')
        if self.sede is not None:
            ventas = ventas.filter(sucursal=self.sede)
        for v in ventas:
            filas.append({
                'fecha': local(v.fecha),
                'tipo': 'Caja',
                'concepto': f'Ticket #{v.pk}',
                'cliente': v.cliente.nombre if v.cliente else 'Mostrador',
                'usuario': str(v.usuario) if v.usuario else '',
                'metodo': v.get_metodo_pago_display(),
                'sucursal': v.sucursal.nombre if v.sucursal else '',
                'importe': v.total,
            })

        membresias = ClienteMembresia.cobradas_aparte(
            self.gym, self.desde, self.sede, hasta=self.hasta
        ).select_related('cliente', 'membresia', 'usuario', 'sucursal')
        for cm in membresias:
            if not cm.cobrado_al_vender:
                continue
            concepto = cm.membresia.nombre
            if cm.anticipo is not None:
                concepto += ' (pago parcial)'
            filas.append({
                'fecha': local(cm.fecha_pago),
                'tipo': 'Membresia',
                'concepto': concepto,
                'cliente': cm.cliente.nombre,
                'usuario': str(cm.usuario) if cm.usuario else '',
                'metodo': cm.get_metodo_pago_display(),
                'sucursal': cm.sucursal.nombre if cm.sucursal else '',
                'importe': cm.cobrado_al_vender,
            })

        abonos = Abono.cobrados_en(
            self.gym, self.desde, self.sede, hasta=self.hasta
        ).select_related('membresia__cliente', 'membresia__membresia', 'usuario', 'sucursal')
        for a in abonos:
            filas.append({
                'fecha': local(a.fecha),
                'tipo': 'Abono',
                'concepto': f'Abono a {a.membresia.membresia.nombre}',
                'cliente': a.membresia.cliente.nombre,
                'usuario': str(a.usuario) if a.usuario else '',
                'metodo': a.get_metodo_pago_display(),
                'sucursal': a.sucursal.nombre if a.sucursal else '',
                'importe': a.monto,
            })
        filas.sort(key=lambda f: f['fecha'])
        return filas

    @cached_property
    def total_ingresos(self):
        return sum((f['importe'] for f in self.ingresos), CERO)

    @cached_property
    def ingresos_por_tipo(self):
        """Membresias, caja y abonos, de mayor a menor."""
        nombres = {
            'Membresia': 'Membresias',
            'Caja': 'Punto de venta',
            'Abono': 'Abonos',
        }
        suma = defaultdict(lambda: CERO)
        for f in self.ingresos:
            suma[nombres[f['tipo']]] += f['importe']
        return sorted(suma.items(), key=lambda par: -par[1])

    @cached_property
    def ingresos_por_metodo(self):
        suma = defaultdict(lambda: CERO)
        for f in self.ingresos:
            suma[f['metodo']] += f['importe']
        return sorted(suma.items(), key=lambda par: -par[1])

    # --- Salidas ----------------------------------------------------------

    @cached_property
    def salidas(self):
        return list(
            Salida.del_periodo(self.gym, self.desde, self.hasta, self.sede)
            .select_related('usuario', 'sucursal')
            .order_by('fecha')
        )

    @cached_property
    def total_salidas(self):
        return sum((s.monto for s in self.salidas), CERO)

    @cached_property
    def salidas_por_categoria(self):
        suma = defaultdict(lambda: CERO)
        for s in self.salidas:
            suma[s.get_categoria_display()] += s.monto
        return sorted(suma.items(), key=lambda par: -par[1])

    @property
    def utilidad(self):
        return self.total_ingresos - self.total_salidas

    # --- Asistencia -------------------------------------------------------

    @cached_property
    def entradas(self):
        qs = Asistencia.objects.filter(
            gym=self.gym,
            tipo=Asistencia.ENTRADA,
            cliente__es_staff=False,
            fecha_hora__date__gte=self.desde,
            fecha_hora__date__lte=self.hasta,
        ).select_related('cliente', 'sucursal', 'entrenamiento')
        if self.sede is not None:
            qs = qs.filter(sucursal=self.sede)
        return list(qs.order_by('fecha_hora'))

    @property
    def total_entradas(self):
        return len(self.entradas)

    @cached_property
    def socios_distintos(self):
        return len({a.cliente_id for a in self.entradas})

    @cached_property
    def entradas_por_hora(self):
        """Cuantas entradas hubo en cada hora del dia, para ver la hora pico."""
        return Counter(local(a.fecha_hora).hour for a in self.entradas)

    @cached_property
    def socios_nuevos(self):
        qs = Cliente.objects.filter(
            gym=self.gym,
            activo=True,
            es_staff=False,
            created_at__date__gte=self.desde,
            created_at__date__lte=self.hasta,
        )
        if self.sede is not None:
            qs = qs.filter(sucursal=self.sede)
        return qs.count()

    @cached_property
    def membresias_vendidas(self):
        """Cuantas se vendieron, cobradas o no, en caja o en su pantalla."""
        qs = ClienteMembresia.objects.filter(
            gym=self.gym,
            activo=True,
            fecha_pago__date__gte=self.desde,
            fecha_pago__date__lte=self.hasta,
        ).exclude(estado=ClienteMembresia.CANCELADA)
        if self.sede is not None:
            qs = qs.filter(sucursal=self.sede)
        return qs.count()

    # --- Dia por dia ------------------------------------------------------

    @cached_property
    def por_dia(self):
        ingresos = defaultdict(lambda: CERO)
        for f in self.ingresos:
            ingresos[f['fecha'].date()] += f['importe']
        salidas = defaultdict(lambda: CERO)
        for s in self.salidas:
            salidas[local(s.fecha).date()] += s.monto
        entradas = Counter(local(a.fecha_hora).date() for a in self.entradas)
        return [
            {
                'dia': dia,
                'ingresos': ingresos[dia],
                'salidas': salidas[dia],
                'utilidad': ingresos[dia] - salidas[dia],
                'entradas': entradas[dia],
            }
            for dia in self.dias
        ]


def variacion(actual, anterior):
    """Cambio en porcentaje contra el periodo anterior. None si no hay base."""
    if not anterior:
        return None
    return round((actual - anterior) * 100 / anterior)

