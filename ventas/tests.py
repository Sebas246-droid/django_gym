"""Pruebas del punto de venta."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db.models import Sum
from django.db.utils import IntegrityError
from django.test import TestCase
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from clientes.models import Cliente, ClienteMembresia, Membresia
from core.models import Gym, Plan, Sucursal
from core.roles import RECEPCION
from inventario.models import CategoriaProducto, InventarioSucursal, Producto
from ventas.models import Venta, VentaDetalle

User = get_user_model()


class PuntoDeVentaTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('init_saas')
        cls.gym = Gym.objects.create(
            nombre='Iron House', plan=Plan.objects.get(nombre='Pro')
        )
        cls.sucursal = Sucursal.objects.get(gym=cls.gym, nombre='Principal')
        cls.cajero = User.objects.create_user(
            username='caja', password='pass12345',
            gym=cls.gym, sucursal=cls.sucursal,
        )
        cls.cajero.groups.add(Group.objects.get(name=RECEPCION))

        cls.categoria = CategoriaProducto.objects.create(
            gym=cls.gym, nombre='Suplementos'
        )
        cls.producto = Producto.objects.create(
            gym=cls.gym, categoria=cls.categoria, codigo='P1',
            nombre='Proteina', precio_compra=300, precio_venta=500,
        )
        InventarioSucursal.objects.create(
            producto=cls.producto, sucursal=cls.sucursal, stock=10
        )

    def setUp(self):
        self.client.force_login(self.cajero)

    def agregar(self, producto=None):
        return self.client.post(
            reverse('ventas:pos_agregar', args=[(producto or self.producto).pk])
        )

    def carrito(self):
        return Venta.objects.filter(
            gym=self.gym, usuario=self.cajero, estado=Venta.BORRADOR, activo=True
        ).first()

    # --- Catalogo ---------------------------------------------------------

    def test_abrir_la_caja_no_crea_carritos_vacios(self):
        respuesta = self.client.get(reverse('ventas:pos'))

        self.assertEqual(respuesta.status_code, 200)
        self.assertIsNone(respuesta.context['venta'])
        self.assertEqual(Venta.objects.count(), 0)

    def test_las_tarjetas_traen_el_stock_de_la_sucursal(self):
        respuesta = self.client.get(reverse('ventas:pos'))

        producto = respuesta.context['productos'][0]
        self.assertEqual(producto.stock_actual, 10)

    def test_solo_muestra_productos_del_propio_gimnasio(self):
        otro_gym = Gym.objects.create(
            nombre='Otro', plan=Plan.objects.get(nombre='Basico')
        )
        Producto.objects.create(
            gym=otro_gym,
            categoria=CategoriaProducto.objects.create(gym=otro_gym, nombre='X'),
            codigo='P1', nombre='Ajeno', precio_venta=100,
        )

        respuesta = self.client.get(reverse('ventas:pos'))

        self.assertNotContains(respuesta, 'Ajeno')

    def test_la_busqueda_filtra(self):
        respuesta = self.client.get(reverse('ventas:pos'), {'q': 'zzz'})

        self.assertEqual(len(respuesta.context['productos']), 0)

    # --- Carrito ----------------------------------------------------------

    def test_agregar_crea_el_carrito_con_el_precio_de_venta(self):
        self.agregar()

        venta = self.carrito()
        linea = venta.detalles.get()
        self.assertEqual(linea.cantidad, 1)
        self.assertEqual(linea.precio, self.producto.precio_venta)
        self.assertEqual(venta.total, 500)

    def test_agregar_dos_veces_suma_cantidad_sin_duplicar_la_linea(self):
        self.agregar()
        self.agregar()

        venta = self.carrito()
        self.assertEqual(venta.detalles.count(), 1)
        self.assertEqual(venta.detalles.get().cantidad, 2)
        self.assertEqual(venta.total, 1000)

    def test_el_carrito_es_de_cada_cajero(self):
        self.agregar()
        otro = User.objects.create_user(
            username='caja2', password='pass12345',
            gym=self.gym, sucursal=self.sucursal,
        )
        otro.groups.add(Group.objects.get(name=RECEPCION))

        self.client.force_login(otro)
        respuesta = self.client.get(reverse('ventas:pos'))

        self.assertIsNone(respuesta.context['venta'])

    def test_menos_baja_la_cantidad_y_en_uno_quita_la_linea(self):
        self.agregar()
        self.agregar()
        linea = self.carrito().detalles.get()

        self.client.post(reverse('ventas:pos_linea', args=[linea.pk]), {'accion': 'menos'})
        self.assertEqual(self.carrito().detalles.get().cantidad, 1)

        self.client.post(reverse('ventas:pos_linea', args=[linea.pk]), {'accion': 'menos'})
        self.assertEqual(self.carrito().detalles.count(), 0)

    def test_vaciar_deja_la_caja_lista_para_el_siguiente(self):
        self.agregar()

        self.client.post(reverse('ventas:pos_cancelar'))

        self.assertIsNone(self.carrito())

    # --- Cobro ------------------------------------------------------------

    def test_cobrar_confirma_la_venta_y_descuenta_stock(self):
        self.agregar()
        self.agregar()

        respuesta = self.client.post(
            reverse('ventas:pos_cobrar'),
            {'metodo_pago': 'tarjeta', 'descuento': '100', 'cliente': ''},
        )

        venta = Venta.objects.get()
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(venta.estado, Venta.CONFIRMADA)
        self.assertEqual(venta.subtotal, 1000)
        self.assertEqual(venta.total, 900)
        self.assertEqual(venta.metodo_pago, 'tarjeta')
        self.assertEqual(self.producto.stock_en(self.sucursal), 8)

    def test_cobrar_deja_el_carrito_limpio(self):
        self.agregar()
        self.client.post(reverse('ventas:pos_cobrar'), {'metodo_pago': 'efectivo'})

        self.assertIsNone(self.carrito())

    def test_cobrar_con_cliente_lo_deja_en_la_venta(self):
        cliente = Cliente.objects.create(
            gym=self.gym, sucursal=self.sucursal, nombre='Ana Torres'
        )
        self.agregar()

        self.client.post(
            reverse('ventas:pos_cobrar'),
            {'metodo_pago': 'efectivo', 'cliente': cliente.pk},
        )

        self.assertEqual(Venta.objects.get().cliente, cliente)

    def test_no_se_cobra_sin_stock_suficiente(self):
        InventarioSucursal.objects.filter(producto=self.producto).update(stock=1)
        self.agregar()
        self.agregar()

        self.client.post(reverse('ventas:pos_cobrar'), {'metodo_pago': 'efectivo'})

        self.assertEqual(self.carrito().estado, Venta.BORRADOR)
        self.assertEqual(self.producto.stock_en(self.sucursal), 1)

    def test_el_carrito_vacio_no_se_cobra(self):
        respuesta = self.client.post(
            reverse('ventas:pos_cobrar'), {'metodo_pago': 'efectivo'}
        )

        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(Venta.objects.filter(estado=Venta.CONFIRMADA).count(), 0)

    def test_un_descuento_absurdo_no_deja_el_total_negativo(self):
        self.agregar()

        self.client.post(
            reverse('ventas:pos_cobrar'),
            {'metodo_pago': 'efectivo', 'descuento': '99999'},
        )

        self.assertEqual(Venta.objects.get().total, 0)

    def test_un_descuento_con_basura_se_toma_como_cero(self):
        self.agregar()

        self.client.post(
            reverse('ventas:pos_cobrar'),
            {'metodo_pago': 'efectivo', 'descuento': 'abc'},
        )

        self.assertEqual(Venta.objects.get().total, 500)

    # --- Con cuanto pagan ---------------------------------------------------

    def test_en_efectivo_guarda_con_cuanto_pago_y_el_cambio(self):
        self.agregar()

        self.client.post(
            reverse('ventas:pos_cobrar'),
            {'metodo_pago': 'efectivo', 'recibido': '1,000'},
        )

        venta = Venta.objects.get()
        self.assertEqual(venta.estado, Venta.CONFIRMADA)
        self.assertEqual(venta.recibido, 1000)
        self.assertEqual(venta.cambio, 500)
        ticket = self.client.get(reverse('ventas:venta_detail', args=[venta.pk]))
        self.assertContains(ticket, 'Pago con')
        self.assertContains(ticket, 'Cambio')

    def test_si_el_efectivo_no_alcanza_no_se_cobra(self):
        self.agregar()

        self.client.post(
            reverse('ventas:pos_cobrar'),
            {'metodo_pago': 'efectivo', 'recibido': '200'},
        )

        self.assertEqual(self.carrito().estado, Venta.BORRADOR)
        self.assertEqual(self.producto.stock_en(self.sucursal), 10)

    def test_el_efectivo_se_compara_contra_el_total_con_descuento(self):
        self.agregar()

        self.client.post(
            reverse('ventas:pos_cobrar'),
            {'metodo_pago': 'efectivo', 'descuento': '100', 'recibido': '400'},
        )

        venta = Venta.objects.get()
        self.assertEqual(venta.estado, Venta.CONFIRMADA)
        self.assertEqual(venta.cambio, 0)

    def test_con_tarjeta_no_hay_recibido_ni_cambio(self):
        self.agregar()

        self.client.post(
            reverse('ventas:pos_cobrar'),
            {'metodo_pago': 'tarjeta', 'recibido': '1000'},
        )

        venta = Venta.objects.get()
        self.assertIsNone(venta.recibido)
        self.assertIsNone(venta.cambio)

    def test_el_pos_trae_el_modal_de_cobro(self):
        self.agregar()

        respuesta = self.client.get(reverse('ventas:pos'))

        self.assertContains(respuesta, 'data-modal-cobro')
        self.assertContains(respuesta, 'Con cuanto paga')


class MembresiaComoLineaTest(PuntoDeVentaTest):
    """
    Una venta puede llevar una membresia en vez de un producto.

    Hoy no hay pantalla que arme esas lineas — se quitaron del punto de venta —
    pero el modelo lo sostiene, y estas pruebas cuidan lo que no se puede
    romper en silencio: que una linea no sea las dos cosas, que al confirmar se
    le asigne al socio, y que su dinero no se cuente dos veces.
    """

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.membresia = Membresia.objects.create(
            gym=cls.gym, nombre='Mensual', precio=600, duracion_dias=30
        )
        cls.socio = Cliente.objects.create(
            gym=cls.gym, sucursal=cls.sucursal, nombre='Ana Torres'
        )

    def venta_con_membresia(self, cantidad=1, cliente=None):
        venta = Venta.objects.create(
            gym=self.gym, sucursal=self.sucursal, usuario=self.cajero,
            cliente=cliente,
        )
        VentaDetalle.objects.create(
            venta=venta, membresia=self.membresia, cantidad=cantidad, precio=600
        )
        venta.recalcular_total()
        return venta

    def test_al_confirmar_se_le_asigna_al_socio(self):
        venta = self.venta_con_membresia(cliente=self.socio)

        ok, _ = venta.confirmar()

        self.assertTrue(ok)
        asignada = ClienteMembresia.objects.get(cliente=self.socio)
        self.assertEqual(asignada.membresia, self.membresia)
        self.assertEqual(asignada.precio, 600)
        self.assertEqual(asignada.venta_detalle, venta.detalles.get())

    def test_sin_socio_no_se_confirma(self):
        venta = self.venta_con_membresia()

        ok, mensaje = venta.confirmar()

        self.assertFalse(ok)
        self.assertIn('socio', mensaje)
        self.assertFalse(ClienteMembresia.objects.exists())

    def test_no_gasta_stock(self):
        venta = self.venta_con_membresia(cliente=self.socio)
        VentaDetalle.objects.create(
            venta=venta, producto=self.producto, cantidad=1, precio=500
        )
        venta.recalcular_total()

        venta.confirmar()

        self.assertEqual(self.producto.stock_en(self.sucursal), 9)
        self.assertEqual(Venta.objects.get(pk=venta.pk).total, 1100)

    def test_dos_periodos_se_encadenan(self):
        """Cantidad 2 son dos meses seguidos, no dos membresias encimadas."""
        self.venta_con_membresia(cantidad=2, cliente=self.socio).confirmar()

        primera, segunda = ClienteMembresia.objects.filter(
            cliente=self.socio
        ).order_by('inicio')
        self.assertEqual(segunda.inicio, primera.fin + timedelta(days=1))

    def test_una_linea_no_puede_ser_las_dos_cosas(self):
        venta = Venta.objects.create(gym=self.gym, sucursal=self.sucursal)
        with self.assertRaises(IntegrityError):
            VentaDetalle.objects.create(
                venta=venta, producto=self.producto, membresia=self.membresia,
                cantidad=1, precio=100,
            )

    def test_una_linea_vacia_tampoco(self):
        venta = Venta.objects.create(gym=self.gym, sucursal=self.sucursal)
        with self.assertRaises(IntegrityError):
            VentaDetalle.objects.create(venta=venta, cantidad=1, precio=100)

    def test_el_dinero_no_se_cuenta_dos_veces(self):
        """Su cobro ya esta en la venta: sumarlo aparte duplicaria el dia."""
        self.venta_con_membresia(cliente=self.socio).confirmar()

        hoy = timezone.localdate()
        aparte = ClienteMembresia.cobradas_aparte(self.gym, hoy)
        self.assertFalse(aparte.exists())

        mostrador = Venta.objects.filter(
            gym=self.gym, fecha__date=hoy, estado=Venta.CONFIRMADA
        ).aggregate(t=Sum('total'))['t']
        self.assertEqual(mostrador + sum(cm.total for cm in aparte), 600)

    def test_la_cobrada_por_su_pantalla_si_cuenta_aparte(self):
        ClienteMembresia.objects.create(
            gym=self.gym, cliente=self.socio, membresia=self.membresia, precio=600
        )
        aparte = ClienteMembresia.cobradas_aparte(self.gym, timezone.localdate())
        self.assertEqual(sum(cm.total for cm in aparte), 600)

    def test_una_cancelada_no_cuenta(self):
        ClienteMembresia.objects.create(
            gym=self.gym, cliente=self.socio, membresia=self.membresia,
            precio=600, estado='cancelada',
        )
        aparte = ClienteMembresia.cobradas_aparte(self.gym, timezone.localdate())
        self.assertFalse(aparte.exists())

    def test_el_punto_de_venta_ya_no_las_ofrece(self):
        respuesta = self.client.get(reverse('ventas:pos'))

        self.assertNotIn('membresias', respuesta.context)
        # El nombre del plan no debe salir en la rejilla (el menu lateral si
        # dice "Membresias", por eso se busca el nombre y no la palabra).
        self.assertNotContains(respuesta, self.membresia.nombre)


class HistorialDeVentasTest(PuntoDeVentaTest):
    """
    Ventas es historial, no una caja mas. La pantalla de armar la venta a mano
    creaba borradores en cero que se listaban como si fueran ventas.
    """

    def listar(self):
        return self.client.get(reverse('ventas:venta_list'))

    def cobrar(self, metodo='efectivo'):
        self.agregar()
        self.client.post(reverse('ventas:pos_cobrar'), {'metodo_pago': metodo})
        return Venta.objects.filter(estado=Venta.CONFIRMADA).order_by('-pk').first()

    def test_el_carrito_abierto_no_se_lista_como_venta(self):
        self.agregar()

        self.assertEqual(list(self.listar().context['ventas']), [])

    def test_lo_cobrado_si_aparece(self):
        self.agregar()
        self.client.post(reverse('ventas:pos_cobrar'), {'metodo_pago': 'efectivo'})

        self.assertEqual(len(self.listar().context['ventas']), 1)

    def test_manda_al_punto_de_venta_para_cobrar(self):
        self.assertContains(self.listar(), reverse('ventas:pos'))

    def test_ya_no_se_arma_una_venta_a_mano(self):
        """Las rutas del alta a mano no deben existir ni por url directa."""
        for nombre in (
            'venta_create', 'venta_confirmar',
            'venta_detalle_create', 'venta_detalle_delete',
        ):
            with self.assertRaises(NoReverseMatch):
                reverse(f'ventas:{nombre}', args=[1, 2])

    def test_el_ticket_no_deja_editar(self):
        self.agregar()
        self.client.post(reverse('ventas:pos_cobrar'), {'metodo_pago': 'efectivo'})
        venta = Venta.objects.get(estado=Venta.CONFIRMADA)

        cuerpo = self.client.get(
            reverse('ventas:venta_detail', args=[venta.pk])
        ).content.decode()

        self.assertNotIn('Agregar', cuerpo)
        self.assertNotIn('Quitar', cuerpo)

    def test_no_se_ve_el_ticket_de_otro_gimnasio(self):
        otro = Gym.objects.create(nombre='Otro', plan=Plan.objects.get(nombre='Basico'))
        ajena = Venta.objects.create(
            gym=otro, sucursal=Sucursal.objects.get(gym=otro), estado=Venta.CONFIRMADA
        )

        self.assertEqual(
            self.client.get(
                reverse('ventas:venta_detail', args=[ajena.pk])
            ).status_code,
            404,
        )


class CarritoPorSucursalTest(PuntoDeVentaTest):
    def test_al_cambiar_de_sede_no_arrastra_el_carrito_viejo(self):
        """
        Descontaria el stock de la sede anterior mientras la pantalla promete
        descontarlo de esta.
        """
        self.agregar()
        viejo = self.carrito()

        otra = Sucursal.objects.create(gym=self.gym, nombre='Norte')
        self.cajero.sucursal = otra
        self.cajero.save(update_fields=['sucursal'])

        self.agregar()

        nuevo = Venta.objects.filter(estado=Venta.BORRADOR, sucursal=otra).first()
        self.assertIsNotNone(nuevo)
        self.assertNotEqual(nuevo.pk, viejo.pk)


class CorteDelDiaTest(PuntoDeVentaTest):
    """
    Quien abre el historial casi siempre cierra turno: la pregunta es cuanto
    lleva hoy y en que se cobro, no que se vendio en marzo.
    """

    def cobrar(self, metodo='efectivo', dias_atras=0):
        self.agregar()
        self.client.post(reverse('ventas:pos_cobrar'), {'metodo_pago': metodo})
        venta = Venta.objects.filter(estado=Venta.CONFIRMADA).order_by('-pk').first()
        if dias_atras:
            Venta.objects.filter(pk=venta.pk).update(
                fecha=venta.fecha - timedelta(days=dias_atras)
            )
        return venta

    def ver(self, dia=None):
        return self.client.get(
            reverse('ventas:venta_list'), {'dia': dia} if dia else {}
        )

    def test_abre_en_hoy(self):
        contexto = self.ver().context
        self.assertEqual(contexto['dia'], timezone.localdate())
        self.assertTrue(contexto['es_hoy'])

    def test_suma_lo_cobrado_hoy_y_cuenta_los_tickets(self):
        self.cobrar()
        self.cobrar()

        contexto = self.ver().context

        self.assertEqual(contexto['tickets'], 2)
        self.assertEqual(contexto['total_dia'], 1000)

    def test_el_ticket_dice_que_se_vendio(self):
        venta = self.cobrar()
        linea = venta.detalles.get()
        respuesta = self.ver()
        fila = next(c for c in respuesta.context['cobros'] if c['tipo'] == 'Caja')
        self.assertEqual(fila['detalle'], linea.producto.nombre)
        self.assertContains(respuesta, 'cobro-detalle')

    def test_lo_de_ayer_no_entra_en_el_corte_de_hoy(self):
        self.cobrar(dias_atras=1)

        contexto = self.ver().context

        self.assertEqual(contexto['tickets'], 0)
        self.assertEqual(contexto['total_dia'], 0)
        self.assertEqual(list(contexto['ventas']), [])

    def test_se_puede_mirar_un_dia_anterior(self):
        ayer = timezone.localdate() - timedelta(days=1)
        self.cobrar(dias_atras=1)

        contexto = self.ver(ayer.isoformat()).context

        self.assertEqual(contexto['tickets'], 1)
        self.assertFalse(contexto['es_hoy'])

    def test_reparte_el_total_por_metodo_de_pago(self):
        self.cobrar('efectivo')
        self.cobrar('tarjeta')

        metodos = dict(self.ver().context['metodos'])

        self.assertEqual(metodos['Efectivo'], 500)
        self.assertEqual(metodos['Tarjeta'], 500)
        self.assertEqual(metodos['Transferencia'], 0, 'los ceros tambien se muestran')

    def test_suma_varios_cobros_del_mismo_metodo(self):
        """
        Con una venta por metodo el corte salia bien aunque el agrupado
        estuviera roto, que es como paso desapercibido. Con dos o mas del mismo
        metodo, el desglose mostraba solo el importe de la ultima: quien
        cuadraba el cajon contra ese numero encontraba un faltante inexistente.
        """
        self.cobrar('efectivo')
        self.cobrar('efectivo')
        self.cobrar('efectivo')

        contexto = self.ver().context
        metodos = dict(contexto['metodos'])

        self.assertEqual(metodos['Efectivo'], 1500)
        # El desglose y el total tienen que cuadrar entre si, siempre.
        self.assertEqual(sum(importe for _, importe in contexto['metodos']),
                         contexto['total_dia'])

    def test_el_desglose_cuadra_con_el_total_mezclando_metodos(self):
        self.cobrar('efectivo')
        self.cobrar('efectivo')
        self.cobrar('tarjeta')
        self.cobrar('transferencia')
        self.cobrar('transferencia')

        contexto = self.ver().context
        metodos = dict(contexto['metodos'])

        self.assertEqual(metodos['Efectivo'], 1000)
        self.assertEqual(metodos['Tarjeta'], 500)
        self.assertEqual(metodos['Transferencia'], 1000)
        self.assertEqual(contexto['total_dia'], 2500)

    def test_no_ofrece_adelantarse_a_manana(self):
        """No hay nada cobrado ahi, y el boton invitaria a buscarlo."""
        self.assertIsNone(self.ver().context['dia_siguiente'])

    def test_desde_un_dia_viejo_si_se_avanza(self):
        ayer = timezone.localdate() - timedelta(days=1)
        self.assertEqual(
            self.ver(ayer.isoformat()).context['dia_siguiente'], timezone.localdate()
        )

    def test_una_fecha_ilegible_en_la_url_no_rompe(self):
        respuesta = self.ver('el-martes')

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.context['dia'], timezone.localdate())

    def test_el_carrito_abierto_no_suma_al_corte(self):
        self.agregar()

        self.assertEqual(self.ver().context['total_dia'], 0)


class CancelarVentaTest(PuntoDeVentaTest):
    """Cancelar un ticket cobrado por error, solo como administrador."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from core.roles import ADMINISTRADOR

        cls.admin = User.objects.create_user(
            username='dueno', password='pass12345', gym=cls.gym, sucursal=cls.sucursal,
        )
        cls.admin.groups.add(Group.objects.get(name=ADMINISTRADOR))
        cls.membresia = Membresia.objects.create(
            gym=cls.gym, nombre='Mensual', precio=600, duracion_dias=30
        )
        cls.socio = Cliente.objects.create(
            gym=cls.gym, sucursal=cls.sucursal, nombre='Ana Torres'
        )

    def cobrar(self, cantidad=2):
        for _ in range(cantidad):
            self.agregar()
        self.client.post(reverse('ventas:pos_cobrar'), {'metodo_pago': 'efectivo'})
        return Venta.objects.filter(estado=Venta.CONFIRMADA).latest('pk')

    def cancelar(self, venta, usuario=None, motivo='Se cobro dos veces'):
        self.client.force_login(usuario or self.admin)
        return self.client.post(
            reverse('ventas:venta_cancelar', args=[venta.pk]), {'motivo': motivo}
        )

    def test_regresa_el_inventario_y_sale_del_corte(self):
        venta = self.cobrar()
        self.assertEqual(self.producto.stock_en(self.sucursal), 8)

        self.cancelar(venta)

        venta.refresh_from_db()
        self.assertEqual(venta.estado, Venta.CANCELADA)
        self.assertEqual(venta.cancelada_por, self.admin)
        self.assertEqual(venta.motivo_cancelacion, 'Se cobro dos veces')
        self.assertEqual(self.producto.stock_en(self.sucursal), 10)
        corte = self.client.get(reverse('ventas:venta_list')).context
        self.assertEqual(corte['total_dia'], 0)
        ficha = self.client.get(reverse('ventas:venta_detail', args=[venta.pk]))
        self.assertContains(ficha, 'Cancelada el')

    def test_cancelar_dos_veces_no_regresa_doble(self):
        venta = self.cobrar()
        self.cancelar(venta)
        self.cancelar(venta)
        self.assertEqual(self.producto.stock_en(self.sucursal), 10)

    def test_el_cajero_no_puede_cancelar(self):
        venta = self.cobrar()
        respuesta = self.cancelar(venta, usuario=self.cajero)
        self.assertEqual(respuesta.status_code, 403)
        venta.refresh_from_db()
        self.assertEqual(venta.estado, Venta.CONFIRMADA)

    def test_el_boton_solo_lo_ve_el_administrador(self):
        venta = self.cobrar()
        url = reverse('ventas:venta_detail', args=[venta.pk])
        self.assertNotContains(self.client.get(url), 'Cancelar venta')
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(url), 'Cancelar venta')

    def test_anula_la_membresia_que_traia(self):
        venta = Venta.objects.create(
            gym=self.gym, sucursal=self.sucursal, usuario=self.cajero, cliente=self.socio
        )
        VentaDetalle.objects.create(venta=venta, membresia=self.membresia, precio=600)
        venta.recalcular_total()
        venta.confirmar()
        self.assertTrue(self.socio.esta_al_corriente)

        self.cancelar(venta)

        self.assertFalse(self.socio.esta_al_corriente)

    def test_no_se_cancela_la_de_otro_gimnasio(self):
        otro = Gym.objects.create(nombre='Otro', plan=Plan.objects.get(nombre='Pro'))
        ajena = Venta.objects.create(
            gym=otro, sucursal=Sucursal.objects.get(gym=otro), estado=Venta.CONFIRMADA
        )
        self.assertEqual(self.cancelar(ajena).status_code, 404)


class SalidasTest(PuntoDeVentaTest):
    """Gastos y retiros: se registran en caja y se restan del efectivo del corte."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from core.roles import ADMINISTRADOR

        cls.admin = User.objects.create_user(
            username='dueno', password='pass12345', gym=cls.gym, sucursal=cls.sucursal,
        )
        cls.admin.groups.add(Group.objects.get(name=ADMINISTRADOR))

    def registrar(self, monto='150', metodo='efectivo', **extra):
        return self.client.post(reverse('ventas:salida_create'), {
            'categoria': 'limpieza', 'concepto': 'Garrafon y cloro',
            'monto': monto, 'metodo_pago': metodo, **extra,
        })

    def test_el_cajero_registra_una_salida(self):
        respuesta = self.registrar()
        self.assertRedirects(respuesta, reverse('ventas:salida_list'))
        from ventas.models import Salida

        salida = Salida.objects.get()
        self.assertEqual(salida.usuario, self.cajero)
        self.assertEqual(salida.sucursal, self.sucursal)
        self.assertEqual(salida.monto, 150)

    def test_monto_en_cero_no_se_guarda(self):
        from ventas.models import Salida

        self.registrar(monto='0')
        self.assertFalse(Salida.objects.exists())

    def test_el_corte_resta_solo_las_de_efectivo(self):
        self.agregar()
        self.client.post(reverse('ventas:pos_cobrar'), {'metodo_pago': 'efectivo'})
        self.registrar(monto='150', metodo='efectivo')
        self.registrar(monto='1000', metodo='transferencia')

        ctx = self.client.get(reverse('ventas:venta_list')).context
        self.assertEqual(ctx['total_dia'], 500, 'las salidas no cambian lo cobrado')
        self.assertEqual(ctx['salidas_efectivo'], 150)
        self.assertEqual(ctx['efectivo_en_caja'], 350)
        self.assertEqual(ctx['total_salidas'], 1150)

    def test_la_lista_suma_por_tipo(self):
        self.registrar(monto='150')
        self.registrar(monto='50')
        self.registrar(monto='3000', categoria='renta', concepto='Renta de diciembre')
        ctx = self.client.get(reverse('ventas:salida_list')).context
        self.assertEqual(ctx['total'], 3200)
        self.assertEqual(ctx['por_categoria'][0][0], 'Renta')

    def test_solo_el_admin_cancela_y_deja_de_contar(self):
        from ventas.models import Salida

        self.registrar()
        salida = Salida.objects.get()
        url = reverse('ventas:salida_cancelar', args=[salida.pk])
        self.assertEqual(self.client.post(url).status_code, 403)

        self.client.force_login(self.admin)
        self.client.post(url)
        salida.refresh_from_db()
        self.assertTrue(salida.cancelada)
        ctx = self.client.get(reverse('ventas:salida_list')).context
        self.assertEqual(ctx['total'], 0)
        # Tampoco se resta en el corte del dia ni en lo que debe haber en caja.
        corte = self.client.get(reverse('ventas:venta_list')).context
        self.assertEqual(corte['salidas'], [])
        self.assertEqual(corte['salidas_efectivo'], 0)

    def test_el_admin_edita_monto_y_fecha_y_el_corte_cambia(self):
        from ventas.models import Salida

        self.registrar(monto='150')
        salida = Salida.objects.get()
        url = reverse('ventas:salida_update', args=[salida.pk])
        datos = {
            'fecha': timezone.localtime(salida.fecha).strftime('%Y-%m-%dT%H:%M'),
            'categoria': salida.categoria, 'concepto': 'Garrafon corregido',
            'monto': '90', 'metodo_pago': 'efectivo', 'nota': '',
        }
        # Recepcion no edita: cambia lo que debe haber en caja.
        self.assertEqual(self.client.get(url).status_code, 403)

        self.client.force_login(self.admin)
        self.assertContains(self.client.get(url), 'Guardar cambios')
        self.client.post(url, datos)
        salida.refresh_from_db()
        self.assertEqual(salida.monto, 90)
        self.assertEqual(salida.concepto, 'Garrafon corregido')
        self.assertEqual(
            self.client.get(reverse('ventas:venta_list')).context['salidas_efectivo'], 90
        )

        # Movida a ayer: deja de restarse hoy.
        ayer = timezone.localtime(salida.fecha) - timedelta(days=1)
        self.client.post(url, {**datos, 'fecha': ayer.strftime('%Y-%m-%dT%H:%M')})
        self.assertEqual(
            self.client.get(reverse('ventas:venta_list')).context['salidas_efectivo'], 0
        )

    def test_lo_pagado_desde_el_banco_se_cuadra_aparte_de_la_caja(self):
        self.registrar(monto='150', metodo='efectivo')
        self.registrar(monto='400', metodo='transferencia')
        corte = self.client.get(reverse('ventas:venta_list'))
        ctx = corte.context
        self.assertEqual(ctx['salidas_efectivo'], 150)
        self.assertEqual(ctx['salidas_banco'], 400)
        self.assertEqual(ctx['neto_banco'], ctx['entro_banco'] - 400)
        self.assertContains(corte, 'Neto en banco')
        self.assertContains(corte, 'Banco (transferencia)')
        formulario = self.client.get(reverse('ventas:salida_create'))
        self.assertContains(formulario, 'De donde salio el dinero')
        self.assertContains(formulario, 'Caja (efectivo)')

    def test_una_cancelada_ya_no_se_edita(self):
        from ventas.models import Salida

        self.registrar()
        salida = Salida.objects.get()
        self.client.force_login(self.admin)
        self.client.post(reverse('ventas:salida_cancelar', args=[salida.pk]))
        url = reverse('ventas:salida_update', args=[salida.pk])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_el_excel_trae_las_salidas_y_el_arqueo(self):
        from io import BytesIO

        from openpyxl import load_workbook

        self.registrar(monto='150')
        respuesta = self.client.get(reverse('ventas:corte_excel'))
        hoja = load_workbook(BytesIO(respuesta.content)).active
        valores = [c for fila in hoja.iter_rows(values_only=True) for c in fila]
        self.assertIn('Garrafon y cloro', valores)
        self.assertIn('Debe haber en caja', valores)
        self.assertIn(-150.0, valores)

    def test_desde_el_corte_se_registra_y_regresa(self):
        corte = reverse('ventas:venta_list')
        self.assertContains(self.client.get(corte), reverse('ventas:salida_create'))
        respuesta = self.registrar(volver=corte)
        self.assertRedirects(respuesta, corte)


class CorregirVentaTest(PuntoDeVentaTest):
    """Se cobro el agua de litro y medio y era la de litro: se corrige sin cancelar."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from core.roles import ADMINISTRADOR

        cls.admin = User.objects.create_user(
            username='dueno', password='pass12345', gym=cls.gym, sucursal=cls.sucursal,
        )
        cls.admin.groups.add(Group.objects.get(name=ADMINISTRADOR))

    def vender(self):
        # Se crea aqui y no en setUpTestData: las pruebas heredadas de la caja
        # cuentan los productos del catalogo.
        self.otro = Producto.objects.create(
            gym=self.gym, categoria=self.categoria, codigo='P2',
            nombre='Agua 1lt', precio_compra=5, precio_venta=15,
        )
        InventarioSucursal.objects.create(producto=self.otro, sucursal=self.sucursal, stock=3)
        self.agregar()
        self.client.post(reverse('ventas:pos_cobrar'), {'metodo_pago': 'efectivo'})
        self.venta = Venta.objects.get(estado=Venta.CONFIRMADA)
        self.linea = self.venta.detalles.get()
        self.url = reverse('ventas:venta_corregir', args=[self.venta.pk])

    def stock(self, producto):
        return InventarioSucursal.objects.get(producto=producto, sucursal=self.sucursal).stock

    def test_recepcion_no_corrige(self):
        self.vender()
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_cambiar_producto_mueve_inventario_y_total(self):
        self.vender()
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(self.url), 'Guardar correccion')
        self.client.post(self.url, {
            f'producto_{self.linea.pk}': self.otro.pk,
            f'cantidad_{self.linea.pk}': '2',
            'metodo_pago': 'transferencia',
        })
        self.venta.refresh_from_db()
        self.linea.refresh_from_db()
        self.assertEqual(self.linea.producto, self.otro)
        self.assertEqual(self.linea.precio, 15)
        self.assertEqual(self.venta.total, 30)
        self.assertEqual(self.venta.metodo_pago, 'transferencia')
        # La proteina regresa completa y del agua salen dos.
        self.assertEqual(self.stock(self.producto), 10)
        self.assertEqual(self.stock(self.otro), 1)
        # El corte ya cuenta el ticket corregido.
        corte = self.client.get(reverse('ventas:venta_list')).context
        self.assertEqual(corte['total_dia'], 30)

    def test_sin_stock_no_se_corrige(self):
        self.vender()
        self.client.force_login(self.admin)
        self.client.post(self.url, {
            f'producto_{self.linea.pk}': self.otro.pk,
            f'cantidad_{self.linea.pk}': '5',
            'metodo_pago': 'efectivo',
        })
        self.linea.refresh_from_db()
        self.assertEqual(self.linea.producto, self.producto)
        self.assertEqual(self.stock(self.otro), 3)
        self.assertEqual(self.stock(self.producto), 9)

    def test_la_misma_cantidad_de_mas_si_alcanza(self):
        self.vender()
        self.client.force_login(self.admin)
        self.client.post(self.url, {
            f'producto_{self.linea.pk}': self.producto.pk,
            f'cantidad_{self.linea.pk}': '3',
            'metodo_pago': 'efectivo',
        })
        self.venta.refresh_from_db()
        self.assertEqual(self.venta.total, 1500)
        self.assertEqual(self.stock(self.producto), 7)
