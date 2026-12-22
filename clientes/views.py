import base64
import json
from datetime import date, timedelta

from django.contrib import messages
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q
from django.db.models.functions import Length
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.generic import (
    CreateView,
    DetailView,
    ListView,
    TemplateView,
    UpdateView,
    View,
)

from clientes import credencial, lectores, reglamento, rostros
from clientes.forms import AbonoForm, ClienteForm, ClienteMembresiaForm, MembresiaForm
from clientes.models import (
    Abono,
    Asistencia,
    Cliente,
    ClienteMembresia,
    ConsentimientoRostro,
    FirmaReglamento,
    Huella,
    Membresia,
    Rostro,
    jornadas,
)
from core.mixins import (
    AdminRequiredMixin,
    GymFormMixin,
    GymQuerysetMixin,
    GymRequiredMixin,
    SoftDeleteView,
)
from entrenamiento.models import Entrenamiento


# --- Clientes -------------------------------------------------------------


class ClienteListView(GymQuerysetMixin, ListView):
    model = Cliente
    template_name = 'clientes/cliente_list.html'
    context_object_name = 'clientes'
    # Quince por pagina: con mas, en la tablet habia que bajar mucho y la
    # pagina tardaba en armar las etiquetas de cada uno.
    paginate_by = 15

    #: Los mismos cortes que muestra el tablero, para poder abrir la lista de
    #: quienes hay detras de cada numero.
    ESTADOS = [
        ('sin_membresia', 'Sin membresia'),
        ('vencida', 'Vencida'),
        ('por_vencer', 'Por vencer'),
        ('al_corriente', 'Al corriente'),
        ('deben', 'Deben'),
        ('incompletos', 'Incompletos'),
        ('staff', 'Staff'),
    ]
    #: Se toma del modelo para que el corte sea el mismo que el del tablero.
    DIAS_POR_VENCER = ClienteMembresia.DIAS_AVISO

    #: Como se puede ordenar, tocando el titulo de la columna. El numero se
    #: guarda como texto: por largo y luego por valor, o el 1000 quedaria
    #: antes que el 999.
    ORDENES = {
        'nombre': ['nombre'],
        '-nombre': ['-nombre'],
        'numero': [Length('numero_usuario'), 'numero_usuario'],
        '-numero': [Length('numero_usuario').desc(), '-numero_usuario'],
        'registro': ['created_at'],
        '-registro': ['-created_at'],
    }

    @property
    def orden(self):
        orden = self.request.GET.get('orden', '')
        return orden if orden in self.ORDENES else 'nombre'

    def get_queryset(self):
        qs = (
            super().get_queryset()
            .select_related('sucursal', 'firma_reglamento', 'registrado_por')
            .order_by(*self.ORDENES[self.orden], 'pk')
        )
        q = self.request.GET.get('q', '').strip()
        if q:
            qs = qs.filter(
                Q(nombre__icontains=q)
                | Q(telefono__icontains=q)
                | Q(correo__icontains=q)
                | Q(numero_usuario__startswith=q)
            )
        return self._por_estado(qs)

    def _por_estado(self, qs):
        estado = self.request.GET.get('estado')
        if estado not in dict(self.ESTADOS):
            return qs
        if estado == 'staff':
            return qs.filter(es_staff=True)
        if estado == 'incompletos':
            return qs.filter(Cliente.INCOMPLETO).distinct()
        if estado == 'deben':
            return qs.filter(
                pk__in=ClienteMembresia.con_saldo(self.gym).values('cliente_id')
            )
        # Los cortes de membresia son de socios: el staff no compra.
        qs = qs.filter(es_staff=False)

        hoy = timezone.localdate()
        vigentes = ClienteMembresia.vigentes_en(hoy).filter(gym=self.gym)
        con_vigente = vigentes.values('cliente_id')

        if estado == 'sin_membresia':
            # Nunca compro, se le vencio o se le cancelo: para el caso es lo
            # mismo, hoy no puede entrar.
            return qs.exclude(pk__in=con_vigente)

        if estado == 'vencida':
            # Mas fino que el anterior: solo quien ya fue socio y se le acabo.
            # Es el corte al que manda el tablero, porque a quien nunca compro
            # no se le habla para renovar.
            no_canceladas = ClienteMembresia.objects.filter(
                gym=self.gym, activo=True
            ).exclude(estado=ClienteMembresia.CANCELADA)
            cubiertos = no_canceladas.filter(fin__gte=hoy).values('cliente_id')
            ya_fueron = no_canceladas.filter(fin__lt=hoy).values('cliente_id')
            return qs.filter(pk__in=ya_fueron).exclude(pk__in=cubiertos)

        pronto = vigentes.filter(
            fin__lte=hoy + timedelta(days=self.DIAS_POR_VENCER)
        ).values('cliente_id')
        if estado == 'por_vencer':
            return qs.filter(pk__in=pronto)
        return qs.filter(pk__in=con_vigente).exclude(pk__in=pronto)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['q'] = self.request.GET.get('q', '')
        ctx['estados'] = self.ESTADOS
        ctx['estado'] = self.request.GET.get('estado', '')
        ctx['dias_por_vencer'] = self.DIAS_POR_VENCER
        ctx['orden'] = self.orden

        # Cuanto debe cada uno de la pagina, en una sola consulta.
        pagina = list(ctx['clientes'])
        adeudos = {}
        for cm in ClienteMembresia.con_saldo(self.gym).filter(cliente__in=pagina):
            adeudos[cm.cliente_id] = adeudos.get(cm.cliente_id, 0) + cm.debe_calc
        for cliente in pagina:
            cliente.adeudo = adeudos.get(cliente.pk, 0)
        ctx['clientes'] = pagina
        return ctx


class ClienteDetailView(GymQuerysetMixin, DetailView):
    model = Cliente
    template_name = 'clientes/cliente_detail.html'
    context_object_name = 'cliente'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['membresias'] = self.object.membresias.select_related(
            'membresia', 'usuario'
        ).prefetch_related('abonos')
        # Lo que debe entre todas sus membresias, para verlo sin bajar a la tabla.
        ctx['adeudo'] = sum(cm.saldo for cm in ctx['membresias'] if cm.debe)
        ctx['asistencias'] = self.object.asistencias.select_related('entrenamiento')[:20]
        # El historico esta ordenado del mas reciente al mas viejo.
        ctx['dedos'] = Huella.DEDOS
        return ctx


class ClienteCreateView(GymFormMixin, CreateView):
    model = Cliente
    form_class = ClienteForm
    template_name = 'core/form.html'
    success_url = reverse_lazy('clientes:cliente_list')
    extra_context = {'titulo': 'Nuevo cliente'}

    def get_success_url(self):
        # Recien inscrito, lo que sigue es que firme el reglamento: se hace
        # ahi mismo, con el socio todavia en el mostrador.
        return reverse('clientes:reglamento_firmar', args=[self.object.pk])

    def form_valid(self, form):
        if not self.gym.puede_crear_cliente():
            messages.error(
                self.request,
                f'Tu plan {self.gym.plan.nombre} permite '
                f'{self.gym.plan.clientes_max} clientes.',
            )
            return redirect('clientes:cliente_list')
        form.instance.registrado_por = self.request.user
        return super().form_valid(form)


class ClientePorTelefonoView(GymRequiredMixin, View):
    """
    Quien ya tiene ese telefono. Lo pregunta el formulario de alta mientras se
    teclea, para ofrecer su ficha antes de que se inscriba a alguien dos veces.
    """

    def get(self, request):
        socios = Cliente.con_telefono(
            self.gym, request.GET.get('tel'), excluir=request.GET.get('excluir') or None
        )
        vender = reverse('clientes:clientemembresia_create')
        return JsonResponse({
            'socios': [
                {
                    'nombre': c.nombre,
                    'numero': c.numero_usuario,
                    'ficha': reverse('clientes:cliente_detail', args=[c.pk]),
                    'editar': reverse('clientes:cliente_update', args=[c.pk]),
                    'vender': f'{vender}?cliente={c.pk}',
                }
                for c in socios[:5]
            ]
        })


class ClienteUpdateView(GymFormMixin, UpdateView):
    model = Cliente
    form_class = ClienteForm
    template_name = 'core/form.html'
    success_url = reverse_lazy('clientes:cliente_list')
    extra_context = {'titulo': 'Editar cliente'}


class ClienteDeleteView(SoftDeleteView):
    model = Cliente
    success_url = reverse_lazy('clientes:cliente_list')


class ClienteCredencialView(GymQuerysetMixin, DetailView):
    """
    Credencial del socio, sola en la pagina. Lo que ensena es la imagen que se
    manda: no hay una version en CSS para la pantalla y otra para el archivo.
    """

    model = Cliente
    template_name = 'clientes/credencial.html'
    context_object_name = 'cliente'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        # Una URL distinta en cada visita: ni una copia guardada de antes del
        # cambio de nombre o de foto se puede colar en el <img>.
        ctx['version'] = int(timezone.now().timestamp())
        return ctx


class ClienteCredencialImagenView(GymQuerysetMixin, DetailView):
    """
    La credencial en PNG, que es lo que se puede mandar por WhatsApp.

    Va detras del login como todo lo demas: se comparte el archivo, nunca el
    enlace. Un enlace abierto seria la ficha de un socio a la vista de
    cualquiera que lo reenvie.
    """

    model = Cliente

    def get(self, request, *args, **kwargs):
        cliente = self.get_object()
        respuesta = HttpResponse(credencial.png(cliente), content_type='image/png')
        # inline, no attachment: la pagina la ensena con un <img>, y el boton de
        # descargar ya trae su propio nombre de archivo.
        respuesta['Content-Disposition'] = (
            f'inline; filename="{cliente.nombre_de_archivo}"'
        )
        # Se dibuja al momento con el nombre, logo y foto de ahora. Sin esto el
        # navegador se queda con la tarjeta vieja aunque ya se haya cambiado
        # el nombre del gimnasio o la foto del socio.
        respuesta['Cache-Control'] = 'no-store'
        return respuesta


# --- Membresias (catalogo) ------------------------------------------------


class MembresiaListView(GymQuerysetMixin, ListView):
    model = Membresia
    template_name = 'clientes/membresia_list.html'
    context_object_name = 'membresias'


class MembresiaCreateView(GymFormMixin, CreateView):
    model = Membresia
    form_class = MembresiaForm
    template_name = 'core/form.html'
    success_url = reverse_lazy('clientes:membresia_list')
    extra_context = {'titulo': 'Nueva membresia'}


class MembresiaUpdateView(GymFormMixin, UpdateView):
    model = Membresia
    form_class = MembresiaForm
    template_name = 'core/form.html'
    success_url = reverse_lazy('clientes:membresia_list')
    extra_context = {'titulo': 'Editar membresia'}


class MembresiaDeleteView(SoftDeleteView):
    model = Membresia
    success_url = reverse_lazy('clientes:membresia_list')


# --- Venta de membresia ---------------------------------------------------


class ClienteMembresiaListView(GymQuerysetMixin, ListView):
    model = ClienteMembresia
    template_name = 'clientes/clientemembresia_list.html'
    context_object_name = 'ventas_membresia'
    paginate_by = 30

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .select_related('cliente', 'membresia', 'usuario')
            .prefetch_related('abonos')
        )


class ClienteMembresiaCreateView(GymFormMixin, CreateView):
    model = ClienteMembresia
    form_class = ClienteMembresiaForm
    template_name = 'clientes/clientemembresia_form.html'
    success_url = reverse_lazy('clientes:clientemembresia_list')
    extra_context = {'titulo': 'Vender membresia'}
    mensaje_exito = None  # este flujo da su propio aviso, con las fechas

    def get_initial(self):
        inicial = super().get_initial()
        inicial['inicio'] = timezone.localdate()
        cliente_id = self.request.GET.get('cliente')
        if not cliente_id:
            return inicial

        inicial['cliente'] = cliente_id
        cliente = Cliente.objects.filter(
            pk=cliente_id, gym=self.gym, activo=True
        ).first()
        if cliente is not None:
            # Renovando, la fecha que se propone es la que no le quita dias.
            inicial['inicio'] = cliente.inicio_siguiente_membresia
        return inicial

    def form_valid(self, form):
        form.instance.usuario = self.request.user
        # La sede queda grabada en la venta: si despues mueven de sucursal a
        # quien cobro, el historico no se reescribe solo.
        form.instance.sucursal = self.sucursal_de_trabajo
        # El alta desde el modal la hace el formulario, que no sabe quien
        # atiende: se completa aqui.
        if getattr(form, 'cliente_creado', None) is not None:
            Cliente.objects.filter(pk=form.cliente_creado.pk).update(
                registrado_por=self.request.user
            )
        respuesta = super().form_valid(form)

        anterior = getattr(form, 'encadenada_tras', None)
        if anterior is None:
            messages.success(self.request, 'Membresia registrada y cobro guardado.')
        else:
            messages.success(
                self.request,
                f'Cobro guardado. Como la anterior corre hasta el '
                f'{anterior.fin.strftime("%d/%m/%Y")}, esta arranca el '
                f'{self.object.inicio.strftime("%d/%m/%Y")} y vence el '
                f'{self.object.fin.strftime("%d/%m/%Y")}.',
            )
        return respuesta


class ClienteMembresiaUpdateView(GymFormMixin, UpdateView):
    """Corregir un cobro mal capturado: precio, fechas o metodo de pago."""

    model = ClienteMembresia
    form_class = ClienteMembresiaForm
    template_name = 'clientes/clientemembresia_form.html'
    success_url = reverse_lazy('clientes:clientemembresia_list')
    extra_context = {'titulo': 'Editar venta de membresia'}
    mensaje_exito = 'Venta de membresia corregida.'

    def get_queryset(self):
        # Una cancelada ya no se edita: primero habria que reactivarla.
        return super().get_queryset().exclude(estado='cancelada')

    def _volver(self):
        """
        A donde regresar: la pantalla desde la que se vino a corregir, si es
        de este sitio. Sin eso, quien corrige desde el corte del dia terminaba
        en otra lista y tenia que volver a buscar el dia.
        """
        destino = self.request.POST.get('volver') or self.request.GET.get('volver')
        if destino and url_has_allowed_host_and_scheme(
            destino,
            allowed_hosts={self.request.get_host()},
            require_https=self.request.is_secure(),
        ):
            return destino
        return None

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['volver'] = self._volver()
        return ctx

    def get_success_url(self):
        return self._volver() or super().get_success_url()


class ClienteMembresiaCancelarView(GymRequiredMixin, View):
    """
    Cancela el cobro sin borrarlo: el historial del socio y el corte de caja
    tienen que seguir mostrando que existio y que se deshizo.
    """

    def post(self, request, pk):
        venta = get_object_or_404(
            ClienteMembresia, pk=pk, gym=self.gym, activo=True
        )
        if venta.estado == 'cancelada':
            messages.info(request, 'Esa venta ya estaba cancelada.')
        else:
            venta.estado = 'cancelada'
            venta.save(update_fields=['estado', 'updated_at'])
            messages.success(
                request, f'Se cancelo la membresia de {venta.cliente.nombre}.'
            )
        return redirect(self._volver(request))

    def _volver(self, request):
        """
        La pantalla de origen viaja en el POST, asi que hay que comprobar que
        apunte a este sitio: si no, cualquiera podria usarla para mandar a un
        usuario con sesion a una pagina de fuera.
        """
        destino = request.POST.get('volver')
        if destino and url_has_allowed_host_and_scheme(
            destino, allowed_hosts={request.get_host()}, require_https=request.is_secure()
        ):
            return destino
        return 'clientes:clientemembresia_list'


class AbonoCreateView(GymFormMixin, CreateView):
    """Cobrar una parte, o todo, de lo que quedo a deber una membresia."""

    model = Abono
    form_class = AbonoForm
    template_name = 'clientes/abono_form.html'
    mensaje_exito = None  # el aviso dice cuanto falta, lo arma form_valid

    @cached_property
    def venta(self):
        # Se busca hasta que ya paso el login: antes no hay gimnasio con que
        # filtrar, y la de otro gimnasio tiene que dar 404.
        return get_object_or_404(
            ClienteMembresia.objects.select_related('cliente', 'membresia'),
            pk=self.kwargs['pk'],
            gym=self.gym,
            activo=True,
        )

    def get(self, request, *args, **kwargs):
        if not self.venta.debe:
            messages.info(request, 'Esa membresia ya esta pagada.')
            return redirect('clientes:cliente_detail', self.venta.cliente_id)
        return super().get(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['saldo'] = self.venta.saldo if self.venta.debe else 0
        return kwargs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['venta'] = self.venta
        return ctx

    def form_valid(self, form):
        form.instance.membresia = self.venta
        form.instance.usuario = self.request.user
        form.instance.sucursal = self.sucursal_de_trabajo
        respuesta = super().form_valid(form)
        saldo = self.venta.saldo
        if saldo:
            messages.success(
                self.request, f'Abono de {self.object.monto} guardado. Aun debe {saldo}.'
            )
        else:
            messages.success(
                self.request, f'Abono de {self.object.monto} guardado. Ya quedo pagada.'
            )
        return respuesta

    def get_success_url(self):
        return reverse('clientes:cliente_detail', args=[self.venta.cliente_id])


# --- Asistencias ----------------------------------------------------------


class StaffAsistenciaView(AdminRequiredMixin, GymRequiredMixin, TemplateView):
    """
    Horas del staff por dia, sacadas de sus checadas en el acceso.

    Se abre en la semana que corre porque es lo que se revisa para pagar; con
    las fechas se ve cualquier otro periodo, como una quincena.
    """

    template_name = 'clientes/staff_asistencia.html'
    extra_context = {'menu': 'asistencia_staff'}
    #: Un rango mas largo que esto no se lee en una pantalla.
    MAX_DIAS = 62

    def _fecha(self, nombre, defecto):
        try:
            return date.fromisoformat(self.request.GET.get(nombre, ''))
        except ValueError:
            return defecto

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        hoy = timezone.localdate()
        hasta = min(self._fecha('hasta', hoy), hoy)
        desde = self._fecha('desde', hasta - timedelta(days=6))
        desde = max(min(desde, hasta), hasta - timedelta(days=self.MAX_DIAS))

        staff = list(
            Cliente.objects.filter(gym=self.gym, activo=True, es_staff=True)
        )
        checadas = (
            Asistencia.objects.filter(
                gym=self.gym,
                cliente__in=staff,
                fecha_hora__date__gte=desde,
                fecha_hora__date__lte=hasta,
            )
            .order_by('fecha_hora')
        )
        por_persona_dia = {}
        for a in checadas:
            dia = timezone.localtime(a.fecha_hora).date()
            por_persona_dia.setdefault((a.cliente_id, dia), []).append(a)

        resumen = []
        for persona in staff:
            filas, segundos, abiertas = [], 0, 0
            dias = sorted(
                dia for (pk, dia) in por_persona_dia if pk == persona.pk
            )
            for dia in dias:
                for entrada, salida in jornadas(por_persona_dia[(persona.pk, dia)]):
                    duracion = None
                    if entrada and salida:
                        duracion = salida.fecha_hora - entrada.fecha_hora
                        segundos += duracion.total_seconds()
                    elif dia != hoy:
                        # Hoy sin salida es que sigue trabajando, no un olvido.
                        abiertas += 1
                    filas.append({
                        'dia': dia,
                        'entrada': entrada,
                        'salida': salida,
                        'horas': self._horas(duracion.total_seconds()) if duracion else None,
                    })
            resumen.append({
                'persona': persona,
                'filas': filas,
                'dias': len(dias),
                'horas': self._horas(segundos),
                'abiertas': abiertas,
            })

        ctx.update({
            'desde': desde,
            'hasta': hasta,
            'hoy': hoy,
            'resumen': resumen,
        })
        return ctx

    @staticmethod
    def _horas(segundos):
        """8 h 05 min se lee mejor que 8.08 horas al momento de pagar."""
        minutos = int(segundos // 60)
        return f'{minutos // 60} h {minutos % 60:02d} min'



class AsistenciaListView(GymQuerysetMixin, ListView):
    model = Asistencia
    template_name = 'clientes/asistencia_list.html'
    context_object_name = 'asistencias'
    paginate_by = 30
    solo_activos = False

    def get_queryset(self):
        return super().get_queryset().select_related(
            'cliente', 'sucursal', 'entrenamiento', 'usuario'
        )


class CheckinView(GymRequiredMixin, TemplateView):
    """
    Kiosco de acceso: pantalla unica para una tablet fija en la entrada.
    El cliente teclea su numero y obtiene el veredicto; nada mas.
    """

    template_name = 'clientes/kiosco.html'
    extra_context = {'menu': 'checkin'}

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)

        # El resultado del acceso viaja por sesion para que recargar no repita
        # el registro (patron POST-Redirect-GET).
        ctx['resultado'] = self.request.session.pop('acceso', None)

        # Tantas casillas como digitos usa la numeracion del gimnasio.
        digitos = max(
            (len(n) for n in Cliente.objects.filter(gym=self.gym, activo=True)
             .values_list('numero_usuario', flat=True) if n),
            default=4,
        )
        ctx['digitos'] = digitos
        ctx['digitos_rango'] = range(digitos)

        # El boton de huella solo aparece si alguien la tiene enrolada: en un
        # gimnasio sin lector no debe salir nada.
        # El boton de rostro solo aparece si alguien lo tiene enrolado: en un
        # gimnasio que no lo usa no debe salir nada.
        ctx['hay_rostros'] = self.gym.acceso_rostro and Rostro.objects.filter(
            gym=self.gym, activo=True, cliente__activo=True
        ).exists()

        ctx['hay_huellas'] = Huella.objects.filter(
            gym=self.gym, activo=True, cliente__activo=True
        ).exists()

        # Segundo paso: solo se ofrece a quien acaba de pasar y aun no eligio.
        resultado = ctx['resultado'] or {}
        if (
            resultado.get('asistencia_id')
            and resultado.get('estado') in ('ok', 'aviso')
            and not resultado.get('staff')
            and not resultado.get('salida')
        ):
            ctx['entrenamientos'] = Entrenamiento.objects.filter(
                gym=self.gym, activo=True
            )
        # Con segundo paso la pantalla espera mas antes de volver al teclado.
        ctx['segundos'] = 16 if ctx.get('entrenamientos') else 7

        # Unica pantalla auxiliar: buscar el numero para quien no lo recuerda.
        ctx['buscando'] = 'buscar' in self.request.GET
        q = self.request.GET.get('q', '').strip()
        ctx['q'] = q
        if q:
            ctx['coincidencias'] = Cliente.objects.filter(
                gym=self.gym, activo=True
            ).filter(
                Q(nombre__icontains=q) | Q(telefono__icontains=q)
                | Q(numero_usuario__startswith=q)
            )[:8]
        return ctx

    def post(self, request, *args, **kwargs):
        numero = request.POST.get('numero_usuario', '').strip()
        tipo = request.POST.get('tipo') or None
        entrenamiento_id = request.POST.get('entrenamiento') or None

        request.session['acceso'] = self._resolver(numero, tipo, entrenamiento_id)
        return redirect('clientes:checkin')

    # --- Logica del acceso ------------------------------------------------

    @staticmethod
    def _fecha(valor):
        return valor.strftime('%d/%m/%Y')

    @staticmethod
    def _dias(cantidad):
        return '1 dia' if cantidad == 1 else f'{cantidad} dias'

    def _resolver(self, numero, tipo, entrenamiento_id):
        if not numero.isdigit():
            return {
                'estado': 'invalido',
                'titulo': 'Numero invalido',
                'mensaje': 'Teclea solo digitos, por ejemplo 1000.',
            }

        cliente = Cliente.objects.filter(
            gym=self.gym, numero_usuario=numero, activo=True
        ).first()
        if not cliente:
            return {
                'estado': 'invalido',
                'titulo': 'No encontrado',
                'mensaje': f'Ningun cliente activo tiene el numero {numero}.',
                'numero': numero,
            }
        return self._veredicto(cliente, tipo, entrenamiento_id)

    def _veredicto(self, cliente, tipo, entrenamiento_id=None):
        """
        Registra la entrada y arma lo que ve el socio en la pantalla.

        Parte del cliente y no del numero tecleado a proposito: por aqui entra
        tambien el acceso por huella, y las dos formas de identificarse tienen
        que dar exactamente el mismo veredicto.
        """
        if cliente.es_staff:
            return self._veredicto_staff(cliente)

        if tipo is None and self.gym.checada_alterna:
            asistencia = self._checada_alterna(cliente, self.REPETIDA, entrenamiento_id)
            if asistencia.tipo == Asistencia.SALIDA:
                hora = timezone.localtime(asistencia.fecha_hora).strftime('%H:%M')
                # De salida no hay nada que revisar ni que elegir.
                return {
                    'estado': 'ok',
                    'salida': True,
                    'cliente_id': cliente.pk,
                    'asistencia_id': asistencia.pk,
                    'nombre': cliente.nombre,
                    'numero': cliente.numero_usuario,
                    'foto': cliente.foto.url if cliente.foto else '',
                    'inicial': cliente.nombre[:1].upper(),
                    'tipo': asistencia.get_tipo_display(),
                    'hora': hora,
                    'titulo': 'Hasta luego',
                    'mensaje': f'Salida registrada a las {hora}.',
                    'detalle': 'Gracias por venir.',
                }
        else:
            asistencia = self._registrar(cliente, tipo, entrenamiento_id)
        vigente = cliente.membresia_vigente
        base = {
            'cliente_id': cliente.pk,
            'asistencia_id': asistencia.pk,
            'nombre': cliente.nombre,
            'numero': cliente.numero_usuario,
            'foto': cliente.foto.url if cliente.foto else '',
            'inicial': cliente.nombre[:1].upper(),
            'tipo': asistencia.get_tipo_display(),
            'hora': timezone.localtime(asistencia.fecha_hora).strftime('%H:%M'),
        }

        if vigente:
            dias = cliente.dias_restantes
            estado = 'ok' if dias > 3 else 'aviso'
            return base | {
                'estado': estado,
                'titulo': 'Adelante' if estado == 'ok' else 'Pasa, pero renueva',
                'mensaje': (
                    f'{vigente.membresia.nombre} vigente hasta el '
                    f'{self._fecha(vigente.fin)}.'
                ),
                'detalle': (
                    f'Te quedan {self._dias(dias)}.'
                    if estado == 'ok'
                    else f'Solo te quedan {self._dias(dias)}: pasa a renovar.'
                ),
            }

        ultima = cliente.ultima_membresia
        if ultima:
            mensaje = (
                f'Tu membresia {ultima.membresia.nombre} vencio el '
                f'{self._fecha(ultima.fin)}.'
            )
        else:
            mensaje = 'Todavia no tienes una membresia registrada.'
        return base | {
            'estado': 'vencida',
            'titulo': 'Membresia vencida',
            'mensaje': mensaje,
            'detalle': 'Pasa a recepcion para renovar.',
        }

    def _veredicto_staff(self, cliente):
        """
        El staff siempre pasa, y la misma checada sirve para llegar y para
        irse: si su ultima de hoy fue una entrada, esta es la salida. Asi no
        hay que elegir nada en la pantalla y el reporte de horas sale solo.
        """
        asistencia = self._checada_alterna(cliente, self.REPETIDA_STAFF)
        tipo = asistencia.tipo
        hora = timezone.localtime(asistencia.fecha_hora).strftime('%H:%M')
        llega = tipo == Asistencia.ENTRADA
        return {
            'estado': 'ok',
            'staff': True,
            'cliente_id': cliente.pk,
            'asistencia_id': asistencia.pk,
            'nombre': cliente.nombre,
            'numero': cliente.numero_usuario,
            'foto': cliente.foto.url if cliente.foto else '',
            'inicial': cliente.nombre[:1].upper(),
            'tipo': asistencia.get_tipo_display(),
            'hora': hora,
            'titulo': 'Bienvenido' if llega else 'Hasta luego',
            'mensaje': f'Staff. {"Entrada" if llega else "Salida"} registrada a las {hora}.',
            'detalle': (
                'Al irte vuelve a checar para registrar tu salida.'
                if llega
                else 'Buen descanso.'
            ),
        }

    #: Lo que se tarda en volver a checar sin que sea otra visita. El kiosco
    #: recibia el mismo acceso dos y tres veces: doble toque, el rostro que
    #: reconoce varias veces seguidas, o quien vuelve a teclear porque no vio
    #: la pantalla. Cada uno quedaba como una entrada mas en el historial.
    REPETIDA = timedelta(minutes=5)
    #: Al staff la misma checada le sirve para llegar y para irse: con una
    #: ventana mas corta, el que sale rapido a algo si queda registrado.
    REPETIDA_STAFF = timedelta(minutes=2)

    def _checada_alterna(self, cliente, ventana, entrenamiento_id=None):
        """
        Una sola checada para llegar y para irse: si la ultima de hoy fue
        entrada, esta es la salida. Dentro de `ventana` es un toque repetido y
        se devuelve la misma, o la segunda lo daba por ido un segundo despues
        de llegar.
        """
        with transaction.atomic():
            self._bloquear(cliente)
            ultima = (
                cliente.asistencias.filter(fecha_hora__date=timezone.localdate())
                .order_by('-fecha_hora')
                .first()
            )
            if ultima and ultima.fecha_hora >= timezone.now() - ventana:
                if (
                    entrenamiento_id
                    and ultima.tipo == Asistencia.ENTRADA
                    and not ultima.entrenamiento_id
                ):
                    return self._registrar(cliente, Asistencia.ENTRADA, entrenamiento_id)
                return ultima
            if ultima and ultima.tipo == Asistencia.ENTRADA:
                return self._registrar(cliente, Asistencia.SALIDA, None)
            return self._registrar(cliente, Asistencia.ENTRADA, entrenamiento_id)

    @staticmethod
    def _bloquear(cliente):
        """
        Dos peticiones del mismo socio llegaban con medio segundo de
        diferencia y las dos veian que no habia entrada reciente. Bloquear su
        renglon las pone en fila: la segunda ya ve la que hizo la primera.
        """
        Cliente.objects.select_for_update().filter(pk=cliente.pk).first()

    def _registrar(self, cliente, tipo, entrenamiento_id):
        entrenamiento = None
        if entrenamiento_id:
            entrenamiento = Entrenamiento.objects.filter(
                pk=entrenamiento_id, gym=self.gym
            ).first()
        if tipo not in dict(Asistencia.TIPOS):
            tipo = Asistencia.ENTRADA
        with transaction.atomic():
            self._bloquear(cliente)
            reciente = (
                cliente.asistencias.filter(
                    tipo=tipo, fecha_hora__gte=timezone.now() - self.REPETIDA
                )
                .order_by('-fecha_hora')
                .first()
            )
            if reciente is not None:
                if entrenamiento and not reciente.entrenamiento_id:
                    reciente.entrenamiento = entrenamiento
                    reciente.save(update_fields=['entrenamiento', 'updated_at'])
                return reciente
            return self._crear_asistencia(cliente, tipo, entrenamiento)

    def _crear_asistencia(self, cliente, tipo, entrenamiento):
        return Asistencia.objects.create(
            gym=self.gym,
            sucursal=self.request.user.sucursal or cliente.sucursal,
            cliente=cliente,
            usuario=self.request.user,
            entrenamiento=entrenamiento,
            tipo=tipo,
        )


class AsistenciaEntrenamientoView(GymRequiredMixin, View):
    """
    Segundo paso del kiosco: ya adentro, la persona elige que va a entrenar.
    Se aplica sobre la asistencia que se acaba de registrar.
    """

    def post(self, request, pk):
        asistencia = get_object_or_404(Asistencia, pk=pk, gym=request.user.gym)
        entrenamiento = Entrenamiento.objects.filter(
            pk=request.POST.get('entrenamiento'), gym=request.user.gym, activo=True
        ).first()

        if entrenamiento:
            asistencia.entrenamiento = entrenamiento
            asistencia.save(update_fields=['entrenamiento', 'updated_at'])
            cliente = asistencia.cliente
            request.session['acceso'] = {
                'estado': 'ok',
                'titulo': 'Listo',
                'nombre': cliente.nombre,
                'numero': cliente.numero_usuario,
                'foto': cliente.foto.url if cliente.foto else '',
                'inicial': cliente.nombre[:1].upper(),
                'mensaje': f'Hoy toca {entrenamiento.nombre}.',
                'detalle': 'Que tengas buen entrenamiento.',
            }
        return redirect('clientes:checkin')


class AsistenciaRegistrarView(GymRequiredMixin, View):
    """Registro directo desde la ficha del cliente o desde la busqueda."""

    def post(self, request, pk):
        cliente = get_object_or_404(Cliente, pk=pk, gym=request.user.gym, activo=True)
        vista = CheckinView()
        vista.request = request
        # Se pasa el cliente y no su numero: aqui ya sabemos quien es, y un
        # socio con el numero vacio se atoraba en 'Numero invalido'.
        request.session['acceso'] = vista._veredicto(
            cliente,
            request.POST.get('tipo', Asistencia.ENTRADA),
            request.POST.get('entrenamiento') or None,
        )
        return redirect('clientes:checkin')


# --- Acceso por rostro ----------------------------------------------------


class ReglamentoFirmarView(GymRequiredMixin, DetailView):
    """
    El socio lee el reglamento y carta responsiva y firma con el dedo.

    Se puede volver a firmar: la nueva firma reemplaza a la anterior, con el
    texto de ese momento.
    """

    model = Cliente
    template_name = 'clientes/reglamento_firmar.html'
    context_object_name = 'cliente'

    def get_queryset(self):
        return Cliente.objects.filter(gym=self.gym, activo=True)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['texto'] = reglamento.texto(self.object)
        ctx['firmado'] = FirmaReglamento.objects.filter(cliente=self.object).first()
        return ctx

    def post(self, request, pk):
        cliente = self.get_object()
        firma = request.POST.get('firma', '')
        try:
            if not firma.startswith('data:image/png;base64,'):
                raise ValueError
            archivo = RostroEnrolarView._firma_a_archivo(firma, cliente)
        except (ValueError, TypeError):
            messages.error(request, 'Falta la firma del socio.')
            return redirect('clientes:reglamento_firmar', pk=pk)

        tutor = ' '.join(request.POST.get('tutor', '').split())[:150]
        if cliente.es_menor and not tutor:
            messages.error(
                request, 'Es menor de edad: escribe el nombre de quien firma por el.'
            )
            return redirect('clientes:reglamento_firmar', pk=pk)

        FirmaReglamento.objects.update_or_create(
            cliente=cliente,
            defaults={
                'gym': self.gym,
                'firma': archivo,
                'texto': reglamento.texto(cliente, tutor),
                'tutor': tutor if cliente.es_menor else '',
                'aceptado_en': timezone.now(),
                'usuario': request.user,
            },
        )
        messages.success(request, f'{cliente.nombre} firmo el reglamento.')
        return redirect('clientes:cliente_detail', pk=pk)


class RostroEnrolarView(GymRequiredMixin, DetailView):
    """
    Enrola el rostro de un socio: primero su firma, despues su cara.

    El orden no es un detalle de la pantalla. El rostro es un dato personal
    sensible y no se puede capturar sin que el socio haya aceptado antes, asi
    que el POST rechaza la captura si no viene firmada.

    De la camara solo llega el descriptor. La foto se queda en el navegador.
    """

    model = Cliente
    template_name = 'clientes/rostro_enrolar.html'
    context_object_name = 'cliente'
    #: Cuantas tomas se piden. Tres angulos reconocen mejor que una de frente.
    TOMAS = 3

    def get_queryset(self):
        return Cliente.objects.filter(gym=self.gym, activo=True)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['aviso'] = rostros.AVISO.format(gym=self.gym.nombre)
        ctx['tomas'] = self.TOMAS
        ctx['ya_enrolado'] = self.object.rostros.filter(activo=True).count()
        return ctx

    def post(self, request, pk):
        cliente = self.get_object()
        firma = request.POST.get('firma', '')
        try:
            descriptores = json.loads(request.POST.get('descriptores', '[]'))
        except json.JSONDecodeError:
            descriptores = []

        if not firma.startswith('data:image/png;base64,'):
            messages.error(request, 'Falta la firma del socio.')
            return redirect('clientes:rostro_enrolar', pk=pk)

        if not descriptores:
            messages.error(request, 'No se capturo ningun rostro.')
            return redirect('clientes:rostro_enrolar', pk=pk)

        try:
            limpios = [rostros.limpiar(d) for d in descriptores]
        except rostros.DescriptorInvalido as error:
            messages.error(request, f'La captura llego mal: {error}')
            return redirect('clientes:rostro_enrolar', pk=pk)

        # Si esa cara ya es de otro socio, enrolarla dejaria entrar al que la
        # comparacion encuentre primero, y los dos con el nombre equivocado.
        for descriptor in limpios:
            ajeno, _ = rostros.buscar(self.gym, descriptor)
            if ajeno and ajeno.pk != cliente.pk:
                messages.error(
                    request,
                    f'Ese rostro ya esta enrolado a nombre de {ajeno.nombre}.',
                )
                return redirect('clientes:rostro_enrolar', pk=pk)

        with transaction.atomic():
            ConsentimientoRostro.objects.update_or_create(
                cliente=cliente,
                defaults={
                    'gym': self.gym,
                    'firma': self._firma_a_archivo(firma, cliente),
                    'texto': rostros.AVISO.format(gym=self.gym.nombre),
                    'usuario': request.user,
                },
            )
            cliente.rostros.all().delete()
            Rostro.objects.bulk_create([
                Rostro(gym=self.gym, cliente=cliente, descriptor=d,
                       usuario=request.user)
                for d in limpios
            ])

        messages.success(
            request,
            f'{cliente.nombre} ya puede entrar con su rostro '
            f'({len(limpios)} toma{"s" if len(limpios) != 1 else ""}).',
        )
        return redirect('clientes:cliente_detail', pk=pk)

    @staticmethod
    def _firma_a_archivo(dato, cliente):
        contenido = base64.b64decode(dato.split(',', 1)[1])
        return ContentFile(contenido, name=f'firma-{cliente.pk}.png')


class RostroBorrarView(GymRequiredMixin, View):
    """
    Borra el rostro de un socio y su consentimiento.

    Existe porque la ley da derecho a arrepentirse, y porque de nada sirve
    pedir permiso si despues no se puede retirar. Borra las dos cosas juntas:
    un consentimiento sin rostros no dice nada, y rostros sin consentimiento no
    se pueden tener.
    """

    def post(self, request, pk):
        cliente = get_object_or_404(Cliente, pk=pk, gym=request.user.gym)
        cliente.rostros.all().delete()
        ConsentimientoRostro.objects.filter(cliente=cliente).delete()
        messages.success(
            request,
            f'Se borro el rostro de {cliente.nombre}. Vuelve a entrar con su '
            'numero.',
        )
        return redirect('clientes:cliente_detail', pk=pk)


class AccesoRostroInterruptorView(AdminRequiredMixin, GymRequiredMixin, View):
    """Prende o apaga la entrada por rostro de todo el gimnasio."""

    def post(self, request):
        gym = self.gym
        gym.acceso_rostro = request.POST.get('encender') == '1'
        gym.save(update_fields=['acceso_rostro'])
        messages.success(
            request,
            'Reconocimiento facial encendido.' if gym.acceso_rostro
            else 'Reconocimiento facial apagado: el acceso es solo con el numero.',
        )
        return redirect('clientes:asistencia_list')


class CheckinRostroView(CheckinView):
    """
    Entrada por rostro: el mismo kiosco, sin teclear el numero.

    Hereda de CheckinView para reusar tal cual el veredicto y el registro de
    asistencia. Lo unico que cambia es como se averigua quien es la persona, y
    eso tiene que dar el mismo resultado que tecleando el numero.
    """

    def post(self, request, *args, **kwargs):
        tipo = request.POST.get('tipo') or None
        request.session['acceso'] = self._resolver_rostro(tipo)
        return redirect('clientes:checkin')

    def _resolver_rostro(self, tipo):
        if not self.gym.acceso_rostro:
            # Una pantalla que se quedo abierta de antes sigue mandando caras.
            return {
                'estado': 'invalido',
                'titulo': 'Reconocimiento facial apagado',
                'mensaje': 'Teclea tu numero para entrar.',
            }
        try:
            descriptor = rostros.limpiar(
                json.loads(self.request.POST.get('descriptor', 'null'))
            )
        except (json.JSONDecodeError, TypeError, rostros.DescriptorInvalido):
            return {
                'estado': 'invalido',
                'titulo': 'No se pudo leer tu cara',
                'mensaje': 'Acercate un poco y que te de la luz de frente.',
                'detalle': 'O teclea tu numero, que siempre funciona.',
            }

        cliente, distancia = rostros.buscar(self.gym, descriptor)
        if not cliente:
            return {
                'estado': 'invalido',
                'titulo': 'No te reconoci',
                'mensaje': (
                    'Puede ser la luz, los lentes o que todavia no hayas '
                    'enrolado tu rostro en recepcion.'
                ),
                'detalle': 'Teclea tu numero para entrar.',
            }

        return self._veredicto(cliente, tipo, None)


# --- Acceso por huella ----------------------------------------------------


class CheckinHuellaView(CheckinView):
    """
    Entrada por huella: el mismo kiosco, sin teclear el numero.

    Hereda de CheckinView para reusar tal cual el veredicto y el registro de
    asistencia. Lo unico que cambia es como se averigua quien es la persona.
    """

    def post(self, request, *args, **kwargs):
        tipo = request.POST.get('tipo') or None
        request.session['acceso'] = self._resolver_huella(tipo)
        return redirect('clientes:checkin')

    def _resolver_huella(self, tipo):
        lector = lectores.obtener_lector()
        try:
            captura = lector.capturar()
        except lectores.ErrorDeLector as error:
            return {
                'estado': 'invalido',
                'titulo': 'El lector no respondio',
                'mensaje': str(error),
                'detalle': 'Teclea tu numero mientras tanto.',
            }

        candidatas = self._plantillas()
        if not candidatas:
            return {
                'estado': 'invalido',
                'titulo': 'Sin huellas registradas',
                'mensaje': 'Todavia nadie enrola su huella en este gimnasio.',
                'detalle': 'Teclea tu numero para entrar.',
            }

        cliente_id, puntaje = lector.identificar(
            captura.plantilla, [(pk, plantilla) for pk, plantilla, _ in candidatas]
        )
        if cliente_id is None:
            return {
                'estado': 'invalido',
                'titulo': 'Huella no reconocida',
                'mensaje': 'No encontramos tu huella. Vuelve a intentar.',
                'detalle': 'Si no funciona, teclea tu numero.',
                'puntaje': puntaje,
            }

        cliente = next(c for pk, _, c in candidatas if pk == cliente_id)
        return self._veredicto(cliente, tipo) | {'puntaje': puntaje}

    def _plantillas(self):
        """
        Todas las huellas del gimnasio, listas para comparar.

        La comparacion 1:N se hace en memoria porque la base no sabe medir
        parecido entre plantillas. Con unos cientos de socios es instantaneo;
        el dia que sean miles, hay que acotar por sucursal.
        """
        huellas = (
            Huella.objects
            .filter(gym=self.gym, activo=True, cliente__activo=True)
            .select_related('cliente')
        )
        # bytes() porque Postgres devuelve memoryview y SQLite bytes.
        return [(h.cliente_id, bytes(h.plantilla), h.cliente) for h in huellas]


class HuellaEnrolarView(GymRequiredMixin, View):
    """Captura la huella de un socio desde su ficha."""

    def post(self, request, pk):
        cliente = get_object_or_404(Cliente, pk=pk, gym=request.user.gym, activo=True)
        dedo = request.POST.get('dedo', '')
        if dedo not in dict(Huella.DEDOS):
            messages.error(request, 'Elige que dedo vas a enrolar.')
            return redirect('clientes:cliente_detail', pk=pk)

        lector = lectores.obtener_lector()
        try:
            captura = lector.capturar()
        except lectores.ErrorDeLector as error:
            messages.error(request, f'No se pudo leer: {error}')
            return redirect('clientes:cliente_detail', pk=pk)

        if not captura.sirve:
            messages.error(
                request,
                f'La lectura salio de calidad {captura.calidad} y se necesita al '
                f'menos {lectores.CALIDAD_MINIMA}. Limpia el sensor y repite.',
            )
            return redirect('clientes:cliente_detail', pk=pk)

        ajeno = self._de_quien_mas_es(lector, captura.plantilla, cliente)
        if ajeno:
            # Sin esto dos socios podrian quedar con la misma huella y el acceso
            # dejaria pasar al que la comparacion encuentre primero.
            messages.error(
                request, f'Ese dedo ya esta enrolado a nombre de {ajeno.nombre}.'
            )
            return redirect('clientes:cliente_detail', pk=pk)

        Huella.objects.update_or_create(
            cliente=cliente,
            dedo=dedo,
            defaults={
                'gym': request.user.gym,
                'plantilla': captura.plantilla,
                'calidad': captura.calidad,
                'lector': lector.nombre,
                'activo': True,
            },
        )
        messages.success(request, f'Huella registrada ({dict(Huella.DEDOS)[dedo]}).')
        return redirect('clientes:cliente_detail', pk=pk)

    def _de_quien_mas_es(self, lector, plantilla, cliente):
        ajenas = (
            Huella.objects
            .filter(gym=cliente.gym, activo=True)
            .exclude(cliente=cliente)
            .select_related('cliente')
        )
        candidatas = [(h.cliente_id, bytes(h.plantilla)) for h in ajenas]
        cliente_id, _ = lector.identificar(plantilla, candidatas)
        if cliente_id is None:
            return None
        return next(h.cliente for h in ajenas if h.cliente_id == cliente_id)


class HuellaBorrarView(GymRequiredMixin, View):
    """
    Quita una huella. Se borra de verdad, no se da de baja: no tiene valor
    historico y el unico por (cliente, dedo) impediria volver a enrolar ese
    mismo dedo si el renglon se quedara ahi apagado.
    """

    def post(self, request, pk):
        huella = get_object_or_404(Huella, pk=pk, gym=request.user.gym)
        cliente_id = huella.cliente_id
        huella.delete()
        messages.success(request, 'Huella eliminada.')
        return redirect('clientes:cliente_detail', pk=cliente_id)
