from django.contrib import messages
from django.contrib.auth import get_user_model
from django.db.models import Count, Max, Prefetch, Q, Sum
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.functional import cached_property
from django.views.generic import (
    CreateView,
    DetailView,
    ListView,
    TemplateView,
    UpdateView,
    View,
)

from clientes.models import Abono, Asistencia, Cliente, ClienteMembresia, Membresia
from core.forms import PALETAS, GymForm, GymImagenForm, GymSitioForm, PlanForm, SucursalForm
from core.mixins import (
    AdminRequiredMixin,
    GymFormMixin,
    GymRequiredMixin,
    SoftDeleteView,
    SuperUserRequiredMixin,
)
from core.models import Gym, GymImagen, Plan, Sucursal
from core.reportes import Periodo, fin_de_mes, mes_anterior, mes_de, variacion
from core.roles import ADMINISTRADOR
from ventas.models import Venta, VentaDetalle


class LandingView(DetailView):
    """Pagina publica del gimnasio. No requiere iniciar sesion."""

    model = Gym
    template_name = 'core/landing.html'
    context_object_name = 'gym'
    slug_url_kwarg = 'slug'

    def get_queryset(self):
        return Gym.objects.filter(activo=True, sitio_publico=True)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        gym = self.object
        ctx['imagenes'] = gym.imagenes.filter(activo=True)
        ctx['sucursales'] = gym.sucursales.filter(activo=True)
        ctx['membresias'] = Membresia.objects.filter(
            gym=gym, activo=True, visible_en_sitio=True
        ).order_by('precio', 'nombre')
        ctx['clientes_total'] = gym.clientes.filter(activo=True).count()
        ctx['entrenamientos_total'] = gym.entrenamiento_set.filter(activo=True).count()
        ctx['coaches_total'] = gym.users.filter(
            is_active=True, groups__name='Entrenador'
        ).count()
        return ctx


class InicioPublicoView(View):
    """
    Raiz del sitio. Si hay sesion abierta va al tablero; si solo existe un
    gimnasio publicado se muestra su pagina; en otro caso, al login.
    """

    def get(self, request):
        if request.user.is_authenticated:
            return redirect('core:dashboard')
        publicados = Gym.objects.filter(activo=True, sitio_publico=True)
        if publicados.count() == 1:
            return redirect('core:landing', slug=publicados.first().slug)
        return redirect('accounts:login')


class DashboardView(GymRequiredMixin, TemplateView):
    """
    Es la primera pantalla que ve el dueno del gimnasio cada manana.

    Va ordenada como se cobra, no como se ve bonito: primero a quien hay que
    renovarle en los proximos dias (que es lo unico de aqui que todavia se
    puede salvar con una llamada), luego a quien ya se le vencio, despues las
    cifras del dia y al final la actividad.
    """

    template_name = 'core/dashboard.html'
    extra_context = {'menu': 'dashboard'}

    #: Cuantos renglones se ensenan de cada lista antes de mandar a la
    #: pantalla completa. Mas de esto y el tablero deja de ser un resumen.
    FILAS = 8

    @cached_property
    def sucursal_vista(self):
        """
        De que sede son las cifras. None es el gimnasio completo.

        Abre en "todas" a proposito: el tablero lo mira sobre todo el dueno, y
        cambiarle el default a la sede del usuario le escondería la mitad del
        negocio sin avisar. Quien lleva una sola sucursal la elige y el sistema
        no vuelve a preguntar mientras no cambie la url.
        """
        pedida = self.request.GET.get('sucursal', '')
        if pedida.isdigit():
            return self.sucursales.filter(pk=pedida).first()
        return None

    def _de_la_sede(self, qs, campo='sucursal'):
        """Acota una consulta a la sede elegida. Sin sede, la deja como esta."""
        if self.sucursal_vista is None:
            return qs
        return qs.filter(**{campo: self.sucursal_vista})

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        gym = self.request.user.gym
        hoy = timezone.localdate()
        sede = self.sucursal_vista
        dias = [hoy - timezone.timedelta(days=atras) for atras in range(6, -1, -1)]

        ctx['sucursales'] = self.sucursales
        ctx['sucursal_vista'] = sede
        # Con una sola sucursal el selector no aporta nada y estorba.
        ctx['varias_sucursales'] = self.sucursales.count() > 1
        ctx['dias_aviso'] = ClienteMembresia.DIAS_AVISO

        # --- La cartera, de donde salen las dos listas ----------------------
        # Se corta por la sede del socio, no por donde compro: es "cuanta de MI
        # gente esta al corriente", y alguien de Centro que renovo de paso en
        # Norte sigue siendo cartera de Centro.
        # El staff no es cartera: no paga y no tiene que renovar.
        clientes = self._de_la_sede(
            Cliente.objects.filter(gym=gym, activo=True, es_staff=False)
        )
        total = clientes.count()

        # Una cancelada conserva fechas que abarcan hoy: sin excluirla, la
        # cartera se veria mas sana de lo que esta.
        vigentes_qs = self._de_la_sede(
            ClienteMembresia.vigentes_en(hoy).filter(gym=gym, cliente__es_staff=False),
            'cliente__sucursal',
        )
        vigentes = vigentes_qs.values('cliente_id').distinct().count()

        # --- 1) Por vencer --------------------------------------------------
        por_vencer_qs = vigentes_qs.filter(
            fin__lte=hoy + timezone.timedelta(days=ClienteMembresia.DIAS_AVISO)
        )
        ctx['por_vencer_total'] = por_vencer_qs.values('cliente_id').distinct().count()
        ctx['por_vencer'] = list(
            por_vencer_qs.select_related('cliente', 'membresia').order_by('fin')[
                : self.FILAS
            ]
        )
        for cm in ctx['por_vencer']:
            cm.dias = (cm.fin - hoy).days

        # --- 2) Vencidas ----------------------------------------------------
        # La ultima membresia de quien hoy no tiene ninguna que le alcance.
        # Estar cubierto NO se corta por sede: si renovo de paso en otra
        # sucursal sigue al corriente, y sacarlo aqui seria hablarle para
        # cobrarle algo que ya pago.
        cubiertos = (
            ClienteMembresia.objects.filter(gym=gym, activo=True, fin__gte=hoy)
            .exclude(estado=ClienteMembresia.CANCELADA)
            .values('cliente_id')
        )
        vencidos_qs = (
            clientes.exclude(pk__in=cubiertos)
            .annotate(
                vencio=Max(
                    'membresias__fin',
                    filter=Q(membresias__activo=True)
                    & ~Q(membresias__estado=ClienteMembresia.CANCELADA),
                )
            )
            # Sin fecha es que nunca compro: ese no esta vencido, esta sin
            # estrenar, y sale en su propio KPI.
            .filter(vencio__isnull=False)
            .order_by('-vencio')
        )
        ctx['vencidos_total'] = vencidos_qs.count()
        ctx['vencidos'] = list(vencidos_qs[: self.FILAS])
        for cliente in ctx['vencidos']:
            cliente.dias_vencida = (hoy - cliente.vencio).days

        # --- 3) Los KPIs ----------------------------------------------------
        # El desglose del dinero es por donde se cobro, no por que se vendio:
        # una membresia cobrada en caja ya viene dentro del total de esa venta.
        ventas_hoy = self._de_la_sede(
            Venta.objects.filter(gym=gym, fecha__date=hoy, estado=Venta.CONFIRMADA)
        )
        ingreso_mostrador = ventas_hoy.aggregate(t=Sum('total'))['t'] or 0
        # De una membresia que quedo a deber solo cuenta lo que entrego; el
        # resto entra el dia de cada abono.
        ingreso_membresias = sum(
            cm.cobrado_al_vender
            for cm in ClienteMembresia.cobradas_aparte(gym, hoy, sede)
        )
        ingreso_abonos = (
            Abono.cobrados_en(gym, hoy, sede).aggregate(t=Sum('monto'))['t'] or 0
        )
        ctx['ingresos_hoy'] = ingreso_mostrador + ingreso_membresias + ingreso_abonos
        ctx['ventas_hoy'] = ventas_hoy.count()
        # Aqui si cuentan todas: es cuantas se vendieron, no cuanto entro.
        ctx['membresias_vendidas_hoy'] = self._de_la_sede(
            ClienteMembresia.objects.filter(
                gym=gym, activo=True, fecha_pago__date=hoy
            ).exclude(estado='cancelada')
        ).count()

        ctx['clientes_total'] = total
        ctx['membresias_vigentes'] = vigentes
        ctx['sin_membresia'] = total - vigentes

        # --- 4) Entradas ----------------------------------------------------
        # Las checadas del staff son horas de trabajo, no visitas de socios.
        entradas = self._de_la_sede(
            Asistencia.objects.filter(
                gym=gym, tipo=Asistencia.ENTRADA, cliente__es_staff=False
            )
        )
        conteos = [entradas.filter(fecha_hora__date=dia).count() for dia in dias]
        techo = max(conteos + [1])
        ctx['entradas_semana'] = [
            {
                'dia': dia,
                'valor': valor,
                # Un dia en cero tambien se dibuja: la barra minima se lee como
                # "no vino nadie", no como "falta el dato".
                'alto': max(round(valor * 100 / techo), 4),
                'hoy': dia == hoy,
            }
            for dia, valor in zip(dias, conteos)
        ]
        ctx['asistencias_hoy'] = conteos[-1]
        ctx['variacion_entradas'] = conteos[-1] - conteos[-2]

        # Quien sigue dentro: su ultimo movimiento de hoy fue una entrada
        movimientos = self._de_la_sede(
            Asistencia.objects.filter(
                gym=gym, fecha_hora__date=hoy, cliente__es_staff=False
            )
        ).order_by('fecha_hora')
        ultimo_por_cliente = {}
        for mov in movimientos:
            ultimo_por_cliente[mov.cliente_id] = mov.tipo
        ctx['dentro_ahora'] = sum(
            1 for tipo in ultimo_por_cliente.values() if tipo == Asistencia.ENTRADA
        )

        # --- Lo mas vendido del mes -----------------------------------------
        inicio_mes = hoy.replace(day=1)
        ctx['top_productos'] = (
            self._de_la_sede(
                VentaDetalle.objects.filter(
                    venta__gym=gym,
                    venta__estado=Venta.CONFIRMADA,
                    venta__fecha__date__gte=inicio_mes,
                    # Las lineas de membresia no son producto: agruparlas por
                    # nombre las juntaria todas bajo una fila vacia.
                    producto__isnull=False,
                ),
                'venta__sucursal',
            )
            .values('producto__nombre')
            .annotate(piezas=Sum('cantidad'))
            .order_by('-piezas')[:5]
        )
        tope_top = max([fila['piezas'] for fila in ctx['top_productos']] + [1])
        for fila in ctx['top_productos']:
            fila['ancho'] = round(fila['piezas'] * 100 / tope_top)

        ctx.update(self._el_mes(gym, hoy, sede))
        ctx.update(self._recepcion(gym, hoy, sede))
        return ctx

    def _recepcion(self, gym, hoy, sede):
        """
        La columna de la derecha: lo que paso hoy en el piso, en orden, y el
        corte parcial por forma de pago. Es lo que recepcion mira entre socio
        y socio, sin abrir el historial ni el corte.
        """
        dia = Periodo(gym, hoy, hoy, sede)
        eventos = []
        for f in dia.ingresos:
            eventos.append({
                'momento': f['fecha'],
                'titulo': f"{f['cliente']} · {f['concepto']}",
                'meta': f"${f['importe']:,.0f}".replace(',', ' '),
                'tipo': 'cobro',
            })
        movimientos = self._de_la_sede(
            Asistencia.objects.filter(gym=gym, fecha_hora__date=hoy)
        ).select_related('cliente').order_by('-fecha_hora')[:40]
        for a in movimientos:
            if a.cliente.es_staff:
                meta = 'Staff entra' if a.tipo == Asistencia.ENTRADA else 'Staff sale'
            else:
                meta = 'Entro' if a.tipo == Asistencia.ENTRADA else 'Salio'
            eventos.append({
                'momento': timezone.localtime(a.fecha_hora),
                'titulo': a.cliente.nombre,
                'meta': meta,
                'tipo': 'entrada' if a.tipo == Asistencia.ENTRADA else 'salida',
            })
        eventos.sort(key=lambda e: e['momento'], reverse=True)
        metodos = dict(dia.ingresos_por_metodo)
        return {
            'actividad': eventos[:14],
            'actividad_total': len(eventos),
            'corte_hoy': [
                (nombre, metodos.get(nombre, 0))
                for nombre in ('Efectivo', 'Tarjeta', 'Transferencia')
            ],
        }

    # --- El mes: ventas, salidas y asistencia -------------------------------

    @staticmethod
    def _escala(techo):
        """Un tope redondo para el eje, cerca del dia mas alto."""
        if techo <= 0:
            return 1
        potencia = 10 ** (len(str(int(techo))) - 1)
        for paso in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
            if techo <= paso * potencia:
                return paso * potencia
        return 10 * potencia

    @staticmethod
    def _ranking(pares):
        tope = max([monto for _, monto in pares] + [1])
        total = sum(monto for _, monto in pares) or 1
        return [
            {
                'nombre': nombre,
                'monto': monto,
                'ancho': max(round(monto * 100 / tope), 2),
                'parte': round(monto * 100 / total),
            }
            for nombre, monto in pares
        ]

    def _el_mes(self, gym, hoy, sede):
        """
        El mes elegido (el que corre si no se pide otro), comparado contra el
        mismo tramo del mes anterior: del 1 al 22 contra del 1 al 22, no
        contra el mes completo, o todo mes en curso se veria en caida.
        """
        inicio = min(mes_de(self.request.GET.get('mes'), hoy), hoy.replace(day=1))
        fin = fin_de_mes(inicio)
        hasta = min(fin, hoy)
        periodo = Periodo(gym, inicio, hasta, sede)

        antes_inicio = mes_anterior(inicio)
        antes = Periodo(
            gym,
            antes_inicio,
            min(antes_inicio + (hasta - inicio), fin_de_mes(antes_inicio)),
            sede,
        )

        # Todo el mes en el eje; los dias que no han llegado quedan vacios.
        por_dia = {d['dia']: d for d in periodo.por_dia}
        techo = self._escala(
            max([max(d['ingresos'], d['salidas']) for d in periodo.por_dia] + [0])
        )
        techo_entradas = self._escala(max([d['entradas'] for d in periodo.por_dia] + [0]))
        dias = []
        dia = inicio
        while dia <= fin:
            d = por_dia.get(dia)
            dias.append({
                'dia': dia,
                'futuro': d is None,
                'hoy': dia == hoy,
                'ingresos': d['ingresos'] if d else 0,
                'salidas': d['salidas'] if d else 0,
                'utilidad': d['utilidad'] if d else 0,
                'entradas': d['entradas'] if d else 0,
                'alto_ingresos': round((d['ingresos'] if d else 0) * 100 / techo, 1),
                'alto_salidas': round((d['salidas'] if d else 0) * 100 / techo, 1),
                'alto_entradas': round((d['entradas'] if d else 0) * 100 / techo_entradas, 1),
            })
            dia += timezone.timedelta(days=1)

        # Horas pico: de la primera a la ultima hora con entradas (6 a 22 si
        # todavia no hay datos), para no dibujar la madrugada vacia.
        horas = periodo.entradas_por_hora
        primera = min(list(horas) + [6])
        ultima = max(list(horas) + [22])
        tope_hora = max(list(horas.values()) + [1])
        pico = max(horas, key=horas.get) if horas else None
        franjas = [
            {
                'hora': h,
                'valor': horas.get(h, 0),
                'alto': max(round(horas.get(h, 0) * 100 / tope_hora), 2),
                'pico': h == pico,
            }
            for h in range(primera, ultima + 1)
        ]

        siguiente = (fin + timezone.timedelta(days=1))
        return {
            'mes_inicio': inicio,
            'mes_hasta': hasta,
            'mes_anterior': antes_inicio,
            'mes_siguiente': siguiente if siguiente <= hoy else None,
            'mes_en_curso': inicio == hoy.replace(day=1),
            'mes': periodo,
            'mes_utilidad': periodo.utilidad,
            'margen': (
                round(periodo.utilidad * 100 / periodo.total_ingresos)
                if periodo.total_ingresos else None
            ),
            'var_ingresos': variacion(periodo.total_ingresos, antes.total_ingresos),
            'var_salidas': variacion(periodo.total_salidas, antes.total_salidas),
            'var_entradas': variacion(periodo.total_entradas, antes.total_entradas),
            'mes_dias': dias,
            'eje_dinero': [techo, techo / 2, 0],
            'eje_entradas': [techo_entradas, techo_entradas // 2 if techo_entradas > 1 else '', 0],
            'mes_horas': franjas,
            'hora_pico': pico,
            'mes_por_tipo': self._ranking(periodo.ingresos_por_tipo),
            'mes_por_metodo': self._ranking(periodo.ingresos_por_metodo),
            'mes_salidas_cat': self._ranking(periodo.salidas_por_categoria),
            'promedio_entradas': (
                round(periodo.total_entradas / len(periodo.dias), 1)
                if periodo.dias else 0
            ),
            'hoy_iso': hoy.isoformat(),
        }


# --- Panel SaaS (super administrador) ------------------------------------


class PlanListView(SuperUserRequiredMixin, ListView):
    model = Plan
    template_name = 'core/plan_list.html'
    context_object_name = 'planes'


class PlanCreateView(SuperUserRequiredMixin, CreateView):
    model = Plan
    form_class = PlanForm
    template_name = 'core/form.html'
    success_url = reverse_lazy('core:plan_list')
    extra_context = {'titulo': 'Nuevo plan'}


class PlanUpdateView(SuperUserRequiredMixin, UpdateView):
    model = Plan
    form_class = PlanForm
    template_name = 'core/form.html'
    success_url = reverse_lazy('core:plan_list')
    extra_context = {'titulo': 'Editar plan'}


class GymListView(SuperUserRequiredMixin, ListView):
    """
    Los gimnasios dados de alta, con sus datos de acceso a la mano.

    El usuario administrador de cada uno se trae en una sola consulta y no al
    pintar cada renglon: con quince gimnasios en pantalla, preguntarlo fila por
    fila son quince viajes a la base para ensenar un dato.
    """

    model = Gym
    template_name = 'core/gym_list.html'
    context_object_name = 'gyms'

    def get_queryset(self):
        return (
            Gym.objects.select_related('plan')
            .prefetch_related(
                Prefetch(
                    'users',
                    queryset=get_user_model()
                    .objects.filter(is_active=True, groups__name=ADMINISTRADOR)
                    .order_by('username'),
                    to_attr='administradores',
                )
            )
            # Contados aqui y no en la plantilla: un .count por renglon son dos
            # consultas mas por cada gimnasio de la lista.
            .annotate(
                total_sucursales=Count('sucursales', distinct=True),
                total_usuarios=Count('users', distinct=True),
            )
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        # La direccion del panel es la misma para todos: va una vez arriba y no
        # repetida en cada renglon.
        ctx['url_panel'] = self.request.build_absolute_uri(
            reverse('accounts:login')
        )
        return ctx


class GymCreateView(SuperUserRequiredMixin, CreateView):
    model = Gym
    form_class = GymForm
    template_name = 'core/form.html'
    success_url = reverse_lazy('core:gym_list')
    extra_context = {'titulo': 'Alta de gimnasio'}

    def form_valid(self, form):
        respuesta = super().form_valid(form)
        messages.success(
            self.request,
            f'Gimnasio "{self.object.nombre}" creado con su sucursal Principal. '
            'Ahora crea su usuario administrador.',
        )
        return respuesta


class GymUpdateView(SuperUserRequiredMixin, UpdateView):
    """
    Ademas de editarlo, entrega los datos de acceso listos para copiar.

    Es lo que se le manda a un prospecto o a un cliente nuevo: donde entra y
    con que usuario. Estaban en la cabeza de quien dio de alta el gimnasio, o
    en un papel, y se pedian por mensaje cada vez.

    La contrasena no esta ni puede estar: el sistema solo guarda su huella. Si
    se perdio, se le pone una nueva desde Staff, dentro de ese gimnasio.
    """

    model = Gym
    form_class = GymForm
    template_name = 'core/gym_form.html'
    success_url = reverse_lazy('core:gym_list')
    extra_context = {'titulo': 'Editar gimnasio'}

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        gym = self.object
        # Absolutas y sacadas de la peticion, no escritas a mano: asi salen
        # bien en produccion, en local y el dia que cambie el dominio.
        ctx['url_panel'] = self.request.build_absolute_uri(
            reverse('accounts:login')
        )
        ctx['url_sitio'] = self.request.build_absolute_uri(
            reverse('core:landing', args=[gym.slug])
        )
        ctx['administradores'] = (
            get_user_model()
            .objects.filter(
                gym=gym, is_active=True, groups__name=ADMINISTRADOR
            )
            .order_by('username')
        )
        return ctx


# --- Sucursales del gym ---------------------------------------------------


class SucursalListView(GymRequiredMixin, ListView):
    model = Sucursal
    template_name = 'core/sucursal_list.html'
    context_object_name = 'sucursales'

    def get_queryset(self):
        return Sucursal.objects.filter(gym=self.gym).order_by('-activo', 'nombre')


class SucursalCreateView(AdminRequiredMixin, GymFormMixin, CreateView):
    model = Sucursal
    form_class = SucursalForm
    template_name = 'core/form.html'
    success_url = reverse_lazy('core:sucursal_list')
    extra_context = {'titulo': 'Nueva sucursal'}

    def form_valid(self, form):
        if not self.gym.puede_crear_sucursal():
            messages.error(
                self.request,
                f'Tu plan {self.gym.plan.nombre} permite '
                f'{self.gym.plan.sucursales_max} sucursal(es).',
            )
            return redirect('core:sucursal_list')
        return super().form_valid(form)


class SucursalUpdateView(AdminRequiredMixin, GymFormMixin, UpdateView):
    model = Sucursal
    form_class = SucursalForm
    template_name = 'core/form.html'
    success_url = reverse_lazy('core:sucursal_list')
    extra_context = {'titulo': 'Editar sucursal'}


class SucursalDeleteView(AdminRequiredMixin, SoftDeleteView):
    """
    Baja de una sede. No se permite si queda gente asignada a ella.

    Antes se daba de baja sin mirar: quien seguia asignado se quedaba cobrando
    en una sucursal que el resto del sistema ya daba por cerrada, y el
    inventario le ofrecia otra distinta. Es mas barato obligar a mover a la
    gente primero que perseguir despues las ventas que quedaron en el limbo.
    """

    model = Sucursal
    success_url = reverse_lazy('core:sucursal_list')

    def form_valid(self, form):
        sucursal = self.get_object()

        if self.gym.sucursales.filter(activo=True).count() < 2:
            messages.error(
                self.request,
                'Es la unica sucursal activa: el gimnasio no puede quedarse sin ninguna.',
            )
            return redirect(self.success_url)

        asignados = sucursal.users.filter(is_active=True)
        if asignados.exists():
            nombres = ', '.join(str(u) for u in asignados[:3])
            resto = asignados.count() - 3
            if resto > 0:
                nombres += f' y {resto} mas'
            messages.error(
                self.request,
                f'No se puede dar de baja {sucursal}: siguen asignados {nombres}. '
                'Muevelos a otra sucursal primero.',
            )
            return redirect(self.success_url)

        return super().form_valid(form)


# --- Configuracion del sitio publico --------------------------------------


class SitioUpdateView(AdminRequiredMixin, GymRequiredMixin, UpdateView):
    """Colores, frase, descripcion, portada y contacto de la pagina publica."""

    model = Gym
    form_class = GymSitioForm
    template_name = 'core/sitio.html'
    success_url = reverse_lazy('core:sitio')

    def get_object(self, queryset=None):
        return self.request.user.gym

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['paletas'] = PALETAS
        ctx['imagenes'] = self.gym.imagenes.filter(activo=True)
        ctx['imagen_form'] = GymImagenForm(gym=self.gym)
        ctx['membresias'] = Membresia.objects.filter(
            gym=self.gym, activo=True
        ).order_by('precio', 'nombre')
        ctx['menu'] = 'sitio'
        return ctx

    def form_valid(self, form):
        messages.success(self.request, 'Sitio actualizado.')
        return super().form_valid(form)


class SitioImagenCreateView(AdminRequiredMixin, GymRequiredMixin, View):
    """Subida de fotos a la galeria del sitio."""

    def post(self, request):
        form = GymImagenForm(request.POST, request.FILES, gym=request.user.gym)
        if form.is_valid():
            imagen = form.save(commit=False)
            imagen.gym = request.user.gym
            imagen.save()
            messages.success(request, 'Imagen agregada al sitio.')
        else:
            messages.error(request, f'No se pudo subir: {form.errors.as_text()}')
        return redirect('core:sitio')


class SitioImagenDeleteView(AdminRequiredMixin, GymRequiredMixin, View):
    def post(self, request, pk):
        imagen = get_object_or_404(GymImagen, pk=pk, gym=request.user.gym)
        imagen.soft_delete()
        messages.success(request, 'Imagen quitada del sitio.')
        return redirect('core:sitio')


class SitioMembresiasView(AdminRequiredMixin, GymRequiredMixin, View):
    """
    Elige que membresias del catalogo se publican como precios en la pagina.

    Llega la lista completa de marcadas: lo que no viene en el POST se apaga.
    Asi una casilla que se desmarca se guarda igual que una que se marca, sin
    tener que mandar el estado anterior.
    """

    def post(self, request):
        del_gym = Membresia.objects.filter(gym=request.user.gym, activo=True)
        marcadas = {int(pk) for pk in request.POST.getlist('visibles') if pk.isdigit()}

        del_gym.filter(pk__in=marcadas).update(visible_en_sitio=True)
        del_gym.exclude(pk__in=marcadas).update(visible_en_sitio=False)

        messages.success(request, 'Membresias del sitio actualizadas.')
        return redirect('core:sitio')
