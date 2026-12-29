"""
Historial de ventas: la otra pestana del punto de venta.

Se cobra en la caja, no aqui. Y se mira por dia, porque la pregunta de quien
abre esta pantalla casi siempre es "cuanto llevo hoy" al cerrar el turno, no
"que vendi en marzo".

Antes existia tambien un alta de venta a mano: creaba una venta vacia y se le
iban pegando lineas. Sobraba, porque el punto de venta hace lo mismo mejor, y
dejaba borradores en cero que se veian en el historial como si fueran ventas.
"""

from datetime import datetime, timedelta

from django.urls import reverse
from django.utils import timezone
from django.utils.functional import cached_property
from django.views.generic import DetailView, ListView

from clientes.models import Abono, ClienteMembresia
from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.views.generic import View

from core.mixins import AdminRequiredMixin, GymQuerysetMixin, GymRequiredMixin
from ventas.models import Salida, Venta


class VentaListView(GymQuerysetMixin, ListView):
    model = Venta
    template_name = 'ventas/venta_list.html'
    context_object_name = 'ventas'

    def get_queryset(self):
        # Un borrador es el carrito de alguien en la caja: ni se cobro ni toco
        # el inventario, asi que no es una venta y no va en el historial.
        qs = (
            super()
            .get_queryset()
            .filter(
                estado=Venta.CONFIRMADA,
                fecha__date__gte=self.dia,
                fecha__date__lte=self.hasta,
            )
            .select_related('cliente', 'sucursal', 'usuario')
            .prefetch_related('detalles__producto', 'detalles__membresia')
            .order_by('-fecha')
        )
        if self.sucursal_vista is not None:
            qs = qs.filter(sucursal=self.sucursal_vista)
        return qs

    @cached_property
    def dia(self):
        """El dia que se mira. Una fecha ilegible en la url no rompe: es hoy."""
        try:
            return datetime.strptime(self.request.GET['dia'], '%Y-%m-%d').date()
        except (KeyError, ValueError):
            return timezone.localdate()

    @cached_property
    def hasta(self):
        """Ultimo dia del corte. En pantalla es uno solo; el Excel abre rango."""
        return self.dia

    @cached_property
    def sucursal_vista(self):
        """
        De que sede es el corte. None significa todas juntas.

        Por omision se abre en la sede de quien mira, porque este corte es lo
        que se compara contra el efectivo del cajon y ese cajon es de una sola
        caja. Antes salia la suma de todo el gimnasio: con dos sucursales, el
        de Norte cuadraba su cajon contra un total que incluia a Centro y le
        aparecia un faltante que no existia.

        Con `?sucursal=todas` se ve el gimnasio completo, que es lo que quiere
        el dueno. Y un gimnasio de una sola sede no nota nada de esto.
        """
        pedida = self.request.GET.get('sucursal', '')
        if pedida == 'todas':
            return None
        if pedida.isdigit():
            elegida = self.sucursales.filter(pk=pedida).first()
            if elegida:
                return elegida
        return self.sucursal_de_trabajo

    def cobros(self):
        """
        Todo el dinero que entro ese dia, venga de donde venga, en una lista.

        La caja no es el unico lugar donde se cobra: una membresia vendida
        desde su propia pantalla y el abono de quien quedo a deber tambien son
        dinero en el cajon. Antes aqui solo salian las ventas de la caja, y el
        corte no cuadraba con el efectivo ni con el tablero.
        """
        filas = []
        for v in self.get_queryset():
            filas.append({
                'fecha': v.fecha,
                'tipo': 'Caja',
                'concepto': f'Ticket #{v.pk}',
                # Lo que se llevo: "Agua 1L x2, Proteina". Sin esto el ticket
                # no decia nada hasta abrirlo.
                'detalle': ', '.join(
                    f'{d.concepto.nombre} x{d.cantidad}' if d.cantidad > 1 else d.concepto.nombre
                    for d in v.detalles.all()
                ),
                'cliente': v.cliente,
                'usuario': v.usuario,
                'metodo': v.get_metodo_pago_display(),
                'importe': v.total,
                'enlace': reverse('ventas:venta_detail', args=[v.pk]),
                'enlace_texto': 'Ticket',
                # Corregir un ticket mueve inventario: solo el administrador.
                'corregir': reverse('ventas:venta_corregir', args=[v.pk]),
                'solo_admin': True,
            })

        membresias = ClienteMembresia.cobradas_aparte(
            self.gym, self.dia, self.sucursal_vista, hasta=self.hasta
        ).select_related('cliente', 'membresia', 'usuario')
        for cm in membresias:
            concepto = cm.membresia.nombre
            if cm.anticipo is not None:
                concepto += ' (pago parcial)'
            filas.append({
                'fecha': cm.fecha_pago,
                'tipo': 'Membresia',
                'concepto': concepto,
                'cliente': cm.cliente,
                'usuario': cm.usuario,
                'metodo': cm.get_metodo_pago_display(),
                'importe': cm.cobrado_al_vender,
                'enlace': reverse('clientes:cliente_detail', args=[cm.cliente_id]),
                'enlace_texto': 'Ficha',
                # Corregir precio, forma de pago o lo que entrego, sin tener
                # que ir a buscar la venta a la ficha del socio.
                'corregir': reverse('clientes:clientemembresia_update', args=[cm.pk]),
            })

        abonos = Abono.cobrados_en(
            self.gym, self.dia, self.sucursal_vista, hasta=self.hasta
        ).select_related('membresia__cliente', 'membresia__membresia', 'usuario')
        for abono in abonos:
            filas.append({
                'fecha': abono.fecha,
                'tipo': 'Abono',
                'concepto': f'Abono a {abono.membresia.membresia.nombre}',
                'cliente': abono.membresia.cliente,
                'usuario': abono.usuario,
                'metodo': abono.get_metodo_pago_display(),
                'importe': abono.monto,
                'enlace': reverse(
                    'clientes:cliente_detail', args=[abono.membresia.cliente_id]
                ),
                'enlace_texto': 'Ficha',
            })

        filas.sort(key=lambda f: f['fecha'], reverse=True)
        return filas

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        hoy = timezone.localdate()
        cobros = self.cobros()

        # El corte por metodo es lo que se compara contra el efectivo en el
        # cajon; por usuario, lo que cada quien tiene que entregar al cerrar.
        por_metodo = {}
        por_usuario = {}
        for fila in cobros:
            por_metodo[fila['metodo']] = por_metodo.get(fila['metodo'], 0) + fila['importe']
            quien = str(fila['usuario']) if fila['usuario'] else 'Sin usuario'
            suma, cuantos = por_usuario.get(quien, (0, 0))
            por_usuario[quien] = (suma + fila['importe'], cuantos + 1)

        # Lo que salio del cajon en ese tiempo. Solo las de efectivo cambian
        # lo que debe haber en el cajon; las demas se ven pero no se restan.
        salidas = list(
            Salida.del_periodo(self.gym, self.dia, self.hasta, self.sucursal_vista)
            .select_related('usuario')
            .order_by('fecha')
        )
        salidas_efectivo = sum(s.monto for s in salidas if s.de_caja)
        efectivo_cobrado = por_metodo.get('Efectivo', 0)
        # El banco se cuadra igual que la caja: lo que entro por tarjeta y
        # transferencia, menos lo que se pago desde la cuenta.
        salidas_banco = sum(s.monto for s in salidas if not s.de_caja)
        entro_banco = por_metodo.get('Tarjeta', 0) + por_metodo.get('Transferencia', 0)

        ctx.update({
            'salidas': salidas,
            'total_salidas': sum(s.monto for s in salidas),
            'salidas_efectivo': salidas_efectivo,
            'efectivo_en_caja': efectivo_cobrado - salidas_efectivo,
            'efectivo_cobrado': efectivo_cobrado,
            'entro_banco': entro_banco,
            'salidas_banco': salidas_banco,
            'neto_banco': entro_banco - salidas_banco,
            'cobros': cobros,
            'dia': self.dia,
            'es_hoy': self.dia == hoy,
            'dia_anterior': self.dia - timedelta(days=1),
            # Adelantarse a manana no tiene sentido: no hay nada cobrado ahi.
            'dia_siguiente': self.dia + timedelta(days=1) if self.dia < hoy else None,
            'hoy': hoy,
            'total_dia': sum(f['importe'] for f in cobros),
            'tickets': len(cobros),
            'metodos': [
                (etiqueta, por_metodo.get(etiqueta, 0))
                for _, etiqueta in Venta.METODOS_PAGO
            ],
            'por_usuario': sorted(
                ((quien, suma, cuantos) for quien, (suma, cuantos) in por_usuario.items()),
                key=lambda fila: -fila[1],
            ),
            'sucursales': self.sucursales,
            'sucursal_vista': self.sucursal_vista,
            # El selector solo estorba en un gimnasio de una sola sede.
            'varias_sucursales': self.sucursales.count() > 1,
            # Para que las flechas de dia no tiren la sucursal elegida.
            'param_sucursal': (
                f'{self.sucursal_vista.pk}' if self.sucursal_vista else 'todas'
            ),
        })
        return ctx


class VentaDetailView(GymQuerysetMixin, DetailView):
    """El ticket, ya cobrado. Solo de lectura."""

    model = Venta
    template_name = 'ventas/venta_detail.html'
    context_object_name = 'venta'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['detalles'] = self.object.detalles.select_related('producto', 'membresia')
        return ctx


class VentaCancelarView(AdminRequiredMixin, GymRequiredMixin, View):
    """
    Cancelar un ticket cobrado por error. Solo el administrador: cancelar
    regresa dinero del corte, y eso no lo decide quien tiene el cajon.
    """

    def post(self, request, pk):
        with transaction.atomic():
            venta = get_object_or_404(
                Venta.objects.select_for_update(), pk=pk, gym=self.gym
            )
            ok, mensaje = venta.cancelar(request.user, request.POST.get('motivo', ''))
        (messages.success if ok else messages.error)(request, mensaje)
        return redirect('ventas:venta_detail', pk=pk)


class VentaCorregirView(AdminRequiredMixin, GymRequiredMixin, View):
    """
    Corregir un ticket cobrado: el producto, la cantidad o la forma de pago.
    Solo el administrador, como cancelar: mueve inventario y el corte.
    """

    template_name = 'ventas/venta_corregir.html'

    def _venta(self, pk, bloquear=False):
        qs = Venta.objects.select_for_update() if bloquear else Venta.objects
        return get_object_or_404(qs, pk=pk, gym=self.gym, estado=Venta.CONFIRMADA)

    def _productos(self):
        from inventario.models import Producto

        return Producto.objects.filter(gym=self.gym, activo=True).order_by('nombre')

    def get(self, request, pk):
        from django.shortcuts import render

        venta = self._venta(pk)
        return render(request, self.template_name, {
            'venta': venta,
            'lineas': venta.detalles.select_related('producto').filter(producto__isnull=False),
            'membresias': venta.detalles.select_related('membresia').filter(membresia__isnull=False),
            'productos': self._productos(),
            'metodos': Venta.METODOS_PAGO,
            'menu': 'pos',
        })

    def post(self, request, pk):
        productos = {str(p.pk): p for p in self._productos()}
        with transaction.atomic():
            venta = self._venta(pk, bloquear=True)
            cambios = []
            for detalle in venta.detalles.select_related('producto').filter(producto__isnull=False):
                producto = productos.get(request.POST.get(f'producto_{detalle.pk}'), detalle.producto)
                try:
                    cantidad = int(request.POST.get(f'cantidad_{detalle.pk}', detalle.cantidad))
                except ValueError:
                    cantidad = 0
                cambios.append((detalle, producto, cantidad))
            metodo = request.POST.get('metodo_pago')
            if metodo not in dict(Venta.METODOS_PAGO):
                metodo = None
            ok, mensaje = venta.corregir(cambios, metodo, request.user)
            if not ok:
                transaction.set_rollback(True)
        (messages.success if ok else messages.error)(request, mensaje)
        if not ok:
            return redirect('ventas:venta_corregir', pk=pk)
        return redirect('ventas:venta_detail', pk=pk)
