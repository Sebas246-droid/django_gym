"""
Salidas: el dinero que sale del gimnasio.

Se registran desde la caja porque casi siempre salen de ahi (el garrafon, el
de la limpieza, un adelanto de sueldo), y las de efectivo se restan en el
corte del dia para que el arqueo cuadre con lo que de verdad queda en el cajon.
"""

from datetime import datetime

from django.contrib import messages
from django.db.models import Count, Sum
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.generic import CreateView, TemplateView, UpdateView, View

from core.mixins import AdminRequiredMixin, GymFormMixin, GymRequiredMixin
from ventas.forms import SalidaEditarForm, SalidaForm
from ventas.models import Salida


class SalidaListView(GymRequiredMixin, TemplateView):
    """Gastos de un periodo, sumados por tipo. Abre en el mes que corre."""

    template_name = 'ventas/salida_list.html'
    extra_context = {'menu': 'pos'}

    def _fecha(self, nombre):
        try:
            return datetime.strptime(self.request.GET[nombre], '%Y-%m-%d').date()
        except (KeyError, ValueError):
            return None

    @cached_property
    def hoy(self):
        return timezone.localdate()

    @cached_property
    def desde(self):
        return min(self._fecha('desde') or self.hoy.replace(day=1), self.hoy)

    @cached_property
    def hasta(self):
        return max(min(self._fecha('hasta') or self.hoy, self.hoy), self.desde)

    @cached_property
    def sucursal_vista(self):
        pedida = self.request.GET.get('sucursal', '')
        if pedida == 'todas':
            return None
        if pedida.isdigit():
            elegida = self.sucursales.filter(pk=pedida).first()
            if elegida:
                return elegida
        return self.sucursal_de_trabajo

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        vigentes = Salida.del_periodo(
            self.gym, self.desde, self.hasta, self.sucursal_vista
        )
        # Las canceladas se ven en la lista, tachadas, pero no suman.
        todas = Salida.objects.filter(
            gym=self.gym,
            activo=True,
            fecha__date__gte=self.desde,
            fecha__date__lte=self.hasta,
        ).select_related('usuario', 'sucursal', 'cancelada_por')
        if self.sucursal_vista is not None:
            todas = todas.filter(sucursal=self.sucursal_vista)

        etiquetas = dict(Salida.CATEGORIAS)
        por_categoria = [
            (etiquetas.get(fila['categoria'], fila['categoria']), fila['suma'], fila['n'])
            for fila in vigentes.order_by()
            .values('categoria')
            .annotate(suma=Sum('monto'), n=Count('pk'))
            .order_by('-suma')
        ]
        ctx.update({
            'salidas': todas,
            'total': vigentes.aggregate(t=Sum('monto'))['t'] or 0,
            'en_efectivo': vigentes.filter(metodo_pago='efectivo')
            .aggregate(t=Sum('monto'))['t'] or 0,
            'del_banco': vigentes.exclude(metodo_pago='efectivo')
            .aggregate(t=Sum('monto'))['t'] or 0,
            'por_categoria': por_categoria,
            'desde': self.desde,
            'hasta': self.hasta,
            'hoy': self.hoy,
            'sucursales': self.sucursales,
            'sucursal_vista': self.sucursal_vista,
            'varias_sucursales': self.sucursales.count() > 1,
        })
        return ctx


def volver_seguro(request, defecto):
    """La pantalla de origen, si es de este sitio; si no, `defecto`."""
    destino = request.POST.get('volver') or request.GET.get('volver')
    if destino and url_has_allowed_host_and_scheme(
        destino, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return destino
    return defecto


class SalidaCreateView(GymFormMixin, CreateView):
    model = Salida
    form_class = SalidaForm
    template_name = 'ventas/salida_form.html'
    success_url = reverse_lazy('ventas:salida_list')
    mensaje_exito = None

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['volver'] = volver_seguro(self.request, '')
        ctx['menu'] = 'pos'
        return ctx

    def form_valid(self, form):
        form.instance.usuario = self.request.user
        # La sede es la de quien la registra: de ese cajon salio el dinero.
        form.instance.sucursal = self.sucursal_de_trabajo
        respuesta = super().form_valid(form)
        messages.success(
            self.request,
            f'Salida de {self.object.monto} registrada: {self.object.concepto}.',
        )
        return respuesta

    def get_success_url(self):
        return volver_seguro(self.request, str(self.success_url))


class SalidaUpdateView(AdminRequiredMixin, GymFormMixin, UpdateView):
    """
    Corregir una salida mal capturada (monto, concepto, dia...). Solo el
    administrador, como cancelar: cambia lo que debe haber en caja. Quien la
    registro y la sede no cambian; una cancelada ya no se edita.
    """

    model = Salida
    form_class = SalidaEditarForm
    template_name = 'ventas/salida_form.html'
    success_url = reverse_lazy('ventas:salida_list')
    mensaje_exito = None

    def get_queryset(self):
        return super().get_queryset().filter(cancelada_en__isnull=True)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['volver'] = volver_seguro(self.request, '')
        ctx['menu'] = 'pos'
        ctx['editando'] = True
        return ctx

    def form_valid(self, form):
        respuesta = super().form_valid(form)
        messages.success(self.request, f'Salida actualizada: {self.object.concepto}.')
        return respuesta

    def get_success_url(self):
        return volver_seguro(self.request, str(self.success_url))


class SalidaCancelarView(AdminRequiredMixin, GymRequiredMixin, View):
    """Solo el administrador: cancelar una salida cambia lo que debe haber en caja."""

    def post(self, request, pk):
        salida = get_object_or_404(Salida, pk=pk, gym=self.gym, activo=True)
        if salida.cancelada:
            messages.info(request, 'Esa salida ya estaba cancelada.')
        else:
            salida.cancelada_en = timezone.now()
            salida.cancelada_por = request.user
            salida.save(update_fields=['cancelada_en', 'cancelada_por', 'updated_at'])
            messages.success(request, f'Se cancelo la salida "{salida.concepto}".')
        return redirect(volver_seguro(request, 'ventas:salida_list'))
