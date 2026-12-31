from django.db import models
from django.utils import timezone

from core.archivos import RutaPorGym, validar_comprobante
from core.models import GymModel, TimeStampedModel
from inventario.models import Movimiento, Producto


class Venta(GymModel):
    """Venta de mostrador. Al confirmar descuenta stock de la sucursal."""

    BORRADOR = 'borrador'
    CONFIRMADA = 'confirmada'
    CANCELADA = 'cancelada'
    ESTADOS = [
        (BORRADOR, 'Borrador'),
        (CONFIRMADA, 'Confirmada'),
        (CANCELADA, 'Cancelada'),
    ]

    METODOS_PAGO = [
        ('efectivo', 'Efectivo'),
        ('tarjeta', 'Tarjeta'),
        ('transferencia', 'Transferencia'),
    ]

    sucursal = models.ForeignKey(
        'core.Sucursal', on_delete=models.PROTECT, related_name='ventas'
    )
    cliente = models.ForeignKey(
        'clientes.Cliente',
        on_delete=models.SET_NULL,
        related_name='ventas',
        null=True,
        blank=True,
    )
    usuario = models.ForeignKey(
        'accounts.User', on_delete=models.PROTECT, related_name='ventas', null=True
    )
    fecha = models.DateTimeField(default=timezone.now)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    descuento = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    metodo_pago = models.CharField(
        max_length=15, choices=METODOS_PAGO, default='efectivo'
    )
    # Con cuanto pago en efectivo; el cambio sale de aqui. Vacio si fue con
    # tarjeta o transferencia, o si se cobro sin capturarlo.
    recibido = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    estado = models.CharField(max_length=10, choices=ESTADOS, default=BORRADOR)
    # Una venta mal cobrada no se borra: se cancela. Asi el ticket sigue ahi
    # con quien lo cancelo y por que, y el inventario cuadra con su libro.
    cancelada_en = models.DateTimeField(null=True, blank=True)
    cancelada_por = models.ForeignKey(
        'accounts.User',
        on_delete=models.PROTECT,
        related_name='ventas_canceladas',
        null=True,
        blank=True,
    )
    motivo_cancelacion = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ['-fecha']
        verbose_name = 'Venta'
        verbose_name_plural = 'Ventas'

    def __str__(self):
        return f'Venta #{self.pk}'

    def recalcular_total(self):
        subtotal = sum(d.subtotal for d in self.detalles.all())
        total = max(subtotal - self.descuento, 0)
        Venta.objects.filter(pk=self.pk).update(subtotal=subtotal, total=total)
        self.subtotal, self.total = subtotal, total
        return total

    @property
    def cambio(self):
        if self.recibido is None:
            return None
        return max(self.recibido - self.total, 0)

    @property
    def piezas(self):
        return sum(d.cantidad for d in self.detalles.all())

    def stock_suficiente(self):
        """Los detalles sin stock disponible. Las membresias no gastan stock."""
        faltantes = []
        for detalle in self.detalles.select_related('producto').filter(
            producto__isnull=False
        ):
            if detalle.producto.stock_en(self.sucursal) < detalle.cantidad:
                faltantes.append(detalle)
        return faltantes

    @property
    def tiene_membresias(self):
        return self.detalles.filter(membresia__isnull=False).exists()

    def confirmar(self):
        if self.estado == self.CONFIRMADA:
            return False, 'La venta ya estaba confirmada.'
        if not self.detalles.exists():
            return False, 'La venta no tiene nada que cobrar.'
        # Sin socio no hay a quien asignarle la membresia que se esta cobrando.
        if self.tiene_membresias and self.cliente_id is None:
            return False, 'Elige al socio: la venta lleva una membresia.'
        faltantes = self.stock_suficiente()
        if faltantes:
            nombres = ', '.join(str(d.producto) for d in faltantes)
            return False, f'Sin stock suficiente: {nombres}'

        for detalle in self.detalles.select_related('producto', 'membresia'):
            if detalle.es_membresia:
                self._asignar_membresia(detalle)
            else:
                # Sale por el libro de movimientos, no tocando el stock
                # directo: si no, la venta no aparece en el historial y las
                # existencias cambian sin que nada explique por que.
                Movimiento.registrar(
                    producto=detalle.producto,
                    sucursal=self.sucursal,
                    tipo=Movimiento.SALIDA,
                    motivo=Movimiento.VENTA,
                    cantidad=detalle.cantidad,
                    precio=detalle.precio,
                    usuario=self.usuario,
                    venta_detalle=detalle,
                )

        self.estado = self.CONFIRMADA
        self.recalcular_total()
        self.save(update_fields=['estado', 'updated_at'])
        return True, 'Venta confirmada.'

    def cancelar(self, usuario, motivo=''):
        """
        Deshace un cobro: regresa al inventario lo que salio y anula la
        membresia que se asigno. Deja de contar en el corte porque el corte
        solo suma ventas confirmadas.
        """
        if self.estado != self.CONFIRMADA:
            return False, 'Solo se cancela una venta cobrada.'

        for detalle in self.detalles.select_related('producto'):
            if detalle.es_membresia:
                from clientes.models import ClienteMembresia

                detalle.membresias_asignadas.update(estado=ClienteMembresia.CANCELADA)
            else:
                Movimiento.registrar(
                    producto=detalle.producto,
                    sucursal=self.sucursal,
                    tipo=Movimiento.ENTRADA,
                    motivo=Movimiento.DEVOLUCION,
                    cantidad=detalle.cantidad,
                    precio=detalle.precio,
                    usuario=usuario,
                    nota=f'Cancelacion de la venta #{self.pk}',
                    venta_detalle=detalle,
                )

        self.estado = self.CANCELADA
        self.cancelada_en = timezone.now()
        self.cancelada_por = usuario
        self.motivo_cancelacion = (motivo or '').strip()[:200]
        self.save(update_fields=[
            'estado', 'cancelada_en', 'cancelada_por', 'motivo_cancelacion', 'updated_at'
        ])
        return True, f'Venta #{self.pk} cancelada. El inventario se regreso.'

    def corregir(self, cambios, metodo_pago, usuario):
        """
        Arregla un ticket ya cobrado sin cancelarlo: otro producto (se cobro
        el agua de litro y medio y era de litro), otra cantidad u otra forma
        de pago. `cambios`: (detalle, producto, cantidad) por cada linea de
        producto. Las membresias no se tocan aqui.

        Lo que salio del inventario regresa y sale lo correcto, por el libro de
        movimientos, asi las existencias cuadran. El ticket conserva su fecha:
        el dinero sigue en el corte del dia en que se cobro.
        """
        if self.estado != self.CONFIRMADA:
            return False, 'Solo se corrige una venta cobrada.'

        # Lo que hace falta de mas de cada producto, ya contando lo que regresa.
        falta = {}
        for detalle, producto, cantidad in cambios:
            if cantidad < 1:
                return False, 'La cantidad tiene que ser al menos 1.'
            falta[producto] = falta.get(producto, 0) + cantidad
            falta[detalle.producto] = falta.get(detalle.producto, 0) - detalle.cantidad
        sin_stock = [
            p.nombre for p, n in falta.items() if n > 0 and p.stock_en(self.sucursal) < n
        ]
        if sin_stock:
            return False, f'Sin stock suficiente en {self.sucursal}: {", ".join(sin_stock)}.'

        nota = f'Correccion de la venta #{self.pk}'
        hubo = False
        for detalle, producto, cantidad in cambios:
            if producto == detalle.producto and cantidad == detalle.cantidad:
                continue
            hubo = True
            Movimiento.registrar(
                producto=detalle.producto, sucursal=self.sucursal,
                tipo=Movimiento.ENTRADA, motivo=Movimiento.DEVOLUCION,
                cantidad=detalle.cantidad, precio=detalle.precio,
                usuario=usuario, nota=nota, venta_detalle=detalle,
            )
            if producto != detalle.producto:
                # Otro producto, su precio; la misma, se respeta lo cobrado.
                detalle.producto = producto
                detalle.precio = producto.precio_venta
            detalle.cantidad = cantidad
            detalle.save(update_fields=['producto', 'precio', 'cantidad', 'updated_at'])
            Movimiento.registrar(
                producto=producto, sucursal=self.sucursal,
                tipo=Movimiento.SALIDA, motivo=Movimiento.VENTA,
                cantidad=cantidad, precio=detalle.precio,
                usuario=usuario, nota=nota, venta_detalle=detalle,
            )

        if metodo_pago and metodo_pago != self.metodo_pago:
            hubo = True
            self.metodo_pago = metodo_pago
            self.save(update_fields=['metodo_pago', 'updated_at'])
            # La membresia cobrada en el mismo ticket se pago igual.
            from clientes.models import ClienteMembresia

            ClienteMembresia.objects.filter(venta_detalle__venta=self).update(
                metodo_pago=metodo_pago
            )
        if not hubo:
            return True, 'No habia nada que cambiar.'
        self.recalcular_total()
        return True, f'Venta #{self.pk} corregida. Total: {self.total}.'

    def _asignar_membresia(self, detalle):
        """
        Le da al socio la membresia que acaba de pagar. Una linea con cantidad
        mayor a uno son periodos seguidos, encadenados uno tras otro.
        """
        from clientes.models import ClienteMembresia

        for _ in range(detalle.cantidad):
            ClienteMembresia.objects.create(
                gym=self.gym,
                cliente=self.cliente,
                # La sede sale de la venta, no del usuario: es donde de verdad
                # se cobro, y no cambia si mueven al cajero de sucursal.
                sucursal=self.sucursal,
                membresia=detalle.membresia,
                inicio=self.cliente.inicio_siguiente_membresia,
                precio=detalle.precio,
                metodo_pago=self.metodo_pago,
                fecha_pago=self.fecha,
                usuario=self.usuario,
                venta_detalle=detalle,
            )


class VentaDetalle(TimeStampedModel):
    """
    Una linea de la venta: un producto o una membresia, nunca las dos.

    Una membresia tambien es una venta, asi que se cobra por aqui en vez de
    llevar su dinero aparte. La diferencia es lo que pasa al confirmar: el
    producto descuenta stock y la membresia se le asigna al socio.
    """

    venta = models.ForeignKey(Venta, on_delete=models.CASCADE, related_name='detalles')
    producto = models.ForeignKey(
        Producto,
        on_delete=models.PROTECT,
        related_name='ventas_detalle',
        null=True,
        blank=True,
    )
    membresia = models.ForeignKey(
        'clientes.Membresia',
        on_delete=models.PROTECT,
        related_name='ventas_detalle',
        null=True,
        blank=True,
    )
    cantidad = models.PositiveIntegerField(default=1)
    precio = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    class Meta:
        verbose_name = 'Detalle de venta'
        verbose_name_plural = 'Detalles de venta'
        constraints = [
            # La base tambien lo exige: una linea sin nada, o con las dos cosas,
            # no significa nada y romperia el cobro.
            models.CheckConstraint(
                condition=(
                    models.Q(producto__isnull=False, membresia__isnull=True)
                    | models.Q(producto__isnull=True, membresia__isnull=False)
                ),
                name='detalle_producto_o_membresia',
            )
        ]

    def __str__(self):
        return f'{self.concepto} x{self.cantidad}'

    @property
    def concepto(self):
        return self.producto or self.membresia

    @property
    def es_membresia(self):
        return self.membresia_id is not None

    @property
    def subtotal(self):
        return self.cantidad * self.precio


class Salida(GymModel):
    """
    Dinero que sale del gimnasio: la renta, la luz, un sueldo, el garrafon, un
    retiro del cajon.

    Las de efectivo se restan en el corte del dia, porque salieron del mismo
    cajon que se cuenta al cerrar. Las demas cuentan en el resumen de gastos
    pero no en el arqueo del cajon.
    """

    CATEGORIAS = [
        ('renta', 'Renta'),
        ('servicios', 'Luz, agua e internet'),
        ('sueldos', 'Sueldos y comisiones'),
        ('proveedores', 'Proveedores y compras'),
        ('mantenimiento', 'Mantenimiento y reparaciones'),
        ('limpieza', 'Limpieza'),
        ('publicidad', 'Publicidad'),
        ('retiro', 'Retiro de caja'),
        ('otro', 'Otro'),
    ]

    sucursal = models.ForeignKey(
        'core.Sucursal', on_delete=models.PROTECT, related_name='salidas'
    )
    fecha = models.DateTimeField(default=timezone.now)
    categoria = models.CharField(max_length=15, choices=CATEGORIAS, default='otro')
    concepto = models.CharField(
        max_length=150, help_text='Que se pago, por ejemplo "Recibo de luz de diciembre".'
    )
    monto = models.DecimalField(max_digits=12, decimal_places=2)
    metodo_pago = models.CharField(
        'Como se pago', max_length=15, choices=Venta.METODOS_PAGO, default='efectivo'
    )
    comprobante = models.FileField(
        upload_to=RutaPorGym('salidas'),
        blank=True,
        null=True,
        validators=validar_comprobante,
        help_text='Foto del recibo o la factura. Opcional.',
    )
    nota = models.CharField(max_length=200, blank=True)
    usuario = models.ForeignKey(
        'accounts.User',
        on_delete=models.PROTECT,
        related_name='salidas_registradas',
        null=True,
    )
    # Como las ventas, una salida mal capturada no se borra: se cancela, y
    # queda quien y cuando.
    cancelada_en = models.DateTimeField(null=True, blank=True)
    cancelada_por = models.ForeignKey(
        'accounts.User',
        on_delete=models.PROTECT,
        related_name='salidas_canceladas',
        null=True,
        blank=True,
    )

    class Meta:
        ordering = ['-fecha']
        verbose_name = 'Salida'
        verbose_name_plural = 'Salidas'

    def __str__(self):
        return f'{self.concepto} ({self.monto})'

    @property
    def cancelada(self):
        return self.cancelada_en is not None

    #: De donde sale el dinero: el efectivo sale del cajon; tarjeta y
    #: transferencia, de la cuenta del banco. Es lo que se cuadra en el corte.
    ORIGENES = [
        ('efectivo', 'Caja (efectivo)'),
        ('transferencia', 'Banco (transferencia)'),
        ('tarjeta', 'Banco (tarjeta)'),
    ]

    @property
    def de_caja(self):
        return self.metodo_pago == 'efectivo'

    @property
    def origen(self):
        return dict(self.ORIGENES).get(self.metodo_pago, self.get_metodo_pago_display())

    @classmethod
    def del_periodo(cls, gym, desde, hasta=None, sucursal=None):
        """Las salidas vigentes entre dos dias, de una sede o de todas."""
        qs = cls.objects.filter(
            gym=gym,
            activo=True,
            cancelada_en__isnull=True,
            fecha__date__gte=desde,
            fecha__date__lte=hasta or desde,
        )
        if sucursal is not None:
            qs = qs.filter(sucursal=sucursal)
        return qs
