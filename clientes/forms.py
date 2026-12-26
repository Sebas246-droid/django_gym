import re
from datetime import timedelta

from django import forms
from django.urls import reverse
from django.utils import timezone

from clientes.models import (
    Abono,
    Asistencia,
    Cliente,
    ClienteMembresia,
    Membresia,
)
from core.forms import FechaInput, GymModelForm
from core.models import Sucursal


#: Lo que la gente escribe entre los digitos de un telefono y no es un error.
SEPARADORES_TELEFONO = re.compile(r'[\s\-().+]')


def solo_digitos(valor):
    """
    El telefono limpio, solo con numeros. Los espacios y guiones se quitan sin
    quejarse; una letra si es un error, porque ese numero no se puede marcar.
    """
    valor = SEPARADORES_TELEFONO.sub('', valor or '')
    if valor and not valor.isdigit():
        raise forms.ValidationError('Escribe solo numeros.')
    return valor


def teclado_numerico(campo):
    """En el celular o el iPad abre el teclado de numeros, no el de letras."""
    campo.widget.attrs.update(
        {'inputmode': 'numeric', 'pattern': '[0-9]*', 'data-solo-numeros': ''}
    )


class ClienteForm(GymModelForm):
    """
    Solo lo que recepcion necesita para inscribir y ubicar al socio. La
    estatura, el nacimiento y la actividad los pregunta el bot cuando el socio
    pide su calculo de calorias, asi que ya no se capturan aqui.
    """

    class Meta:
        model = Cliente
        fields = [
            'nombre',
            'numero_usuario',
            'sucursal',
            'telefono',
            'correo',
            'sexo',
            'es_menor',
            'foto',
            'nombre_contacto_emergencia',
            'telefono_contacto_emergencia',
            'es_staff',
        ]
        labels = {'numero_usuario': 'Numero de socio'}
        help_texts = {
            'numero_usuario': (
                'Se asigna solo al dar de alta y no se puede cambiar: es el que '
                'trae su credencial y el que teclea en el acceso.'
            ),
        }

    #: Solo aparece cuando el telefono ya es de otro socio: un papa inscribe a
    #: sus hijos con su numero, y eso no es un error.
    otra_persona = forms.BooleanField(
        required=False,
        label='Es otra persona con el mismo telefono (por ejemplo, un familiar)',
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        teclado_numerico(self.fields['telefono'])
        teclado_numerico(self.fields['telefono_contacto_emergencia'])
        # Al teclear el telefono se avisa al momento si ya es de alguien, con
        # botones para ir a su ficha en vez de inscribirlo dos veces.
        self.fields['telefono'].widget.attrs['data-telefono-registrado'] = reverse(
            'clientes:cliente_por_telefono'
        )
        if self.instance.pk:
            self.fields['telefono'].widget.attrs['data-excluir'] = self.instance.pk
        #: Socios que ya tienen el telefono capturado. Solo en altas: editar la
        #: ficha de quien ya esta no tiene por que preguntar.
        self.telefono_repetido = []
        if self.is_bound and not self.instance.pk and self.gym is not None:
            self.telefono_repetido = Cliente.con_telefono(
                self.gym, self.data.get('telefono')
            )
        if not self.telefono_repetido:
            del self.fields['otra_persona']
        # Bloqueado: se ve, pero no se edita. Un campo deshabilitado ademas
        # ignora lo que llegue en el POST, asi que tampoco se cambia a mano
        # armando la peticion. Cambiarlo tumbaria la credencial ya entregada.
        numero = self.fields['numero_usuario']
        numero.disabled = True
        if not self.instance.pk:
            numero.widget.attrs['placeholder'] = 'Se asigna al guardar'

    def clean_telefono(self):
        return solo_digitos(self.cleaned_data.get('telefono'))

    def clean_telefono_contacto_emergencia(self):
        return solo_digitos(self.cleaned_data.get('telefono_contacto_emergencia'))

    def clean(self):
        datos = super().clean()
        self._no_duplicar(datos)
        if self.telefono_repetido and not datos.get('otra_persona'):
            raise forms.ValidationError(
                'Ese telefono ya esta registrado. Si es la misma persona, '
                'edita sus datos o vendele la membresia desde su ficha; si es '
                'otra, marca la casilla de abajo.'
            )
        return datos

    def _no_duplicar(self, datos):
        """
        No deja dar de alta otra vez a quien ya esta: mismo nombre y mismo
        telefono. Solo el telefono no basta, porque un papa inscribe a sus
        hijos con su numero; y solo el nombre tampoco, hay homonimos.
        """
        nombre = ' '.join((datos.get('nombre') or '').split())
        telefono = datos.get('telefono')
        if not nombre or not telefono or self.gym is None:
            return
        repetido = (
            Cliente.objects.filter(
                gym=self.gym, activo=True, nombre__iexact=nombre, telefono=telefono
            )
            .exclude(pk=self.instance.pk)
            .first()
        )
        if repetido:
            raise forms.ValidationError(
                f'{repetido.nombre} ya esta registrado con ese telefono '
                f'(numero {repetido.numero_usuario}). Busca su ficha en vez de '
                f'darlo de alta otra vez.'
            )


class MembresiaForm(GymModelForm):
    class Meta:
        model = Membresia
        fields = ['nombre', 'precio', 'duracion_dias', 'descripcion', 'foto']


def dinero(monto):
    """$ como en el resto del sistema: 6 000, o 450,50 si trae centavos."""
    entero = f'{int(monto):,}'.replace(',', ' ')
    centavos = round((monto - int(monto)) * 100)
    return f'{entero},{centavos:02d}' if centavos else entero


class ClienteMembresiaForm(GymModelForm):
    """
    Venta de membresia: el cobro queda registrado aqui, sin tabla Pago.

    Quien llega a comprar suele ser cliente nuevo, asi que el desplegable trae
    al lado un boton que abre un modal para darlo de alta sin abandonar la
    venta. El cliente se crea al guardar, no antes.
    """

    #: Valor del desplegable cuando el cliente se acaba de capturar en el modal.
    NUEVO = '__nuevo__'

    cliente = forms.CharField(label='Cliente', widget=forms.Select)
    cliente_nuevo_nombre = forms.CharField(
        max_length=150, required=False, widget=forms.HiddenInput
    )
    cliente_nuevo_telefono = forms.CharField(
        max_length=30, required=False, widget=forms.HiddenInput
    )
    cliente_nuevo_sucursal = forms.CharField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = ClienteMembresia
        fields = [
            'cliente',
            'membresia',
            'inicio',
            'precio',
            'descuento',
            'anticipo',
            'metodo_pago',
            'comprobante',
            'observaciones',
        ]
        widgets = {'inicio': FechaInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Cada membresia dice cuanto cuesta: es lo que se cobra al vender.
        self.fields['membresia'].label_from_instance = (
            lambda m: f'{m.nombre} - ${dinero(m.precio)} ({m.duracion_dias} dias)'
        )
        self.fields['membresia'].empty_label = 'Elige una membresia'
        if self.instance.pk:
            # Al corregir una venta si se puede ajustar lo cobrado. Los dos se
            # pueden dejar en blanco, asi que se ven en blanco.
            self._volver_opcional(
                'precio',
                'Precio (opcional)',
                'Vacio toma el precio de la membresia.',
            )
            self._volver_opcional(
                'descuento',
                'Descuento (opcional)',
                'Vacio es sin descuento.',
            )
        else:
            # Al vender se cobra el precio de la membresia, sin capturarlo:
            # dos campos menos y ningun precio tecleado a mano por error.
            del self.fields['precio']
            del self.fields['descuento']
        self._volver_opcional(
            'anticipo',
            'Paga ahora (opcional)',
            'Vacio es que paga completo. Si deja a deber, escribe lo que '
            'entrega hoy: el resto queda como saldo y se abona despues.',
        )
        self.fields['anticipo'].widget.attrs['placeholder'] = 'Completo'
        self.fields['comprobante'].label = 'Comprobante (opcional)'
        self.fields['comprobante'].help_text = (
            'Foto del ticket o PDF de la transferencia. Hasta 10 MB.'
        )
        self.fields['cliente'].widget.choices = self._opciones()
        if self.instance.pk and self.instance.cliente_id:
            self.initial['cliente'] = str(self.instance.cliente_id)

    def _volver_opcional(self, nombre, etiqueta, ayuda):
        campo = self.fields[nombre]
        campo.required = False
        campo.label = etiqueta
        campo.help_text = ayuda
        # El 0 viene del valor por omision del modelo; se quita para que el
        # campo aparezca vacio y se vea que no hace falta llenarlo.
        campo.initial = None
        campo.widget.attrs['placeholder'] = '0'

    @property
    def precios(self):
        """Precio y dias de cada membresia, para el recuadro de lo que se cobra."""
        return {
            str(m.pk): {'precio': dinero(m.precio), 'dias': m.duracion_dias}
            for m in self.fields['membresia'].queryset
        }

    @property
    def sucursales(self):
        return Sucursal.objects.filter(gym=self.gym, activo=True).order_by('nombre')

    def _opciones(self):
        opciones = [('', 'Elige un cliente')]
        if self.gym is None:
            return opciones
        opciones += [
            (str(pk), nombre)
            for pk, nombre in Cliente.objects.filter(gym=self.gym, activo=True)
            .order_by('nombre')
            .values_list('pk', 'nombre')
        ]
        # Si el formulario se remuestra por un error, el capturado sigue en la lista.
        pendiente = (self.data.get('cliente_nuevo_nombre') or '').strip()
        if pendiente:
            opciones.append((self.NUEVO, pendiente))
        return opciones

    def clean(self):
        datos = super().clean()
        membresia = datos.get('membresia')
        if 'precio' not in self.fields:
            # Venta nueva: el precio es el de la membresia, sin descuento. Va
            # directo a la venta (no en los datos) porque el campo no existe.
            if membresia:
                self.instance.precio = membresia.precio
            self.instance.descuento = 0
            datos.pop('precio', None)
            datos.pop('descuento', None)
        else:
            if membresia and datos.get('precio') is None:
                datos['precio'] = membresia.precio
            # El modelo no admite nulo en estos dos: en blanco significa cero.
            if datos.get('descuento') is None:
                datos['descuento'] = 0
        self._revisar_anticipo(datos)

        valor = datos.get('cliente')
        if not valor:
            datos.pop('cliente', None)
            return datos

        if valor == self.NUEVO:
            if not (datos.get('cliente_nuevo_nombre') or '').strip():
                self.add_error('cliente', 'Escribe el nombre del cliente.')
                datos.pop('cliente', None)
                return datos
            nombre = ' '.join(datos['cliente_nuevo_nombre'].split())
            telefono = re.sub(r'\D', '', datos.get('cliente_nuevo_telefono') or '')
            repetido = telefono and Cliente.objects.filter(
                gym=self.gym, activo=True, nombre__iexact=nombre, telefono=telefono
            ).first()
            if repetido:
                self.add_error(
                    'cliente',
                    f'{repetido.nombre} ya esta registrado con ese telefono '
                    f'(numero {repetido.numero_usuario}): eligelo de la lista.',
                )
                datos.pop('cliente', None)
                return datos
            sucursal = self._sucursal(datos.get('cliente_nuevo_sucursal'))
            if sucursal is None:
                self.add_error('cliente', 'Elige la sucursal del cliente.')
                datos.pop('cliente', None)
                return datos
        else:
            sucursal = None

        # Con errores en otros campos no se crea a nadie: el formulario se
        # remuestra y el cliente se creara en el siguiente intento.
        if self.errors:
            datos.pop('cliente', None)
            return datos

        if sucursal is not None:
            datos['cliente'] = self.cliente_creado = Cliente.objects.create(
                gym=self.gym,
                sucursal=sucursal,
                nombre=datos['cliente_nuevo_nombre'].strip(),
                # El modal ya solo deja teclear numeros; esto cubre lo pegado.
                telefono=re.sub(r'\D', '', datos.get('cliente_nuevo_telefono') or ''),
            )
        else:
            elegido = Cliente.objects.filter(
                pk=valor, gym=self.gym, activo=True
            ).first()
            if elegido is None:
                self.add_error('cliente', 'Elige un cliente de la lista.')
                datos.pop('cliente', None)
            else:
                datos['cliente'] = elegido

        self._encadenar(datos)
        return datos

    def _revisar_anticipo(self, datos):
        anticipo = datos.get('anticipo')
        if 'precio' in self.fields:
            precio, descuento = datos.get('precio'), datos.get('descuento') or 0
        else:
            precio = self.instance.precio if datos.get('membresia') else None
            descuento = 0
        if anticipo is None or precio is None:
            return
        total = precio - descuento
        if anticipo < 0:
            self.add_error('anticipo', 'No puede ser negativo.')
        elif anticipo > total:
            self.add_error('anticipo', f'Es mas que el total ({total}).')
        elif anticipo == total:
            # Pagar todo por este campo es lo mismo que dejarlo vacio, y asi
            # no aparece una deuda en cero.
            datos['anticipo'] = None

    def _encadenar(self, datos):
        """
        Si la nueva membresia arrancaria encima de una que sigue corriendo, se
        recorre al dia siguiente de aquella.

        Renovar antes de que se acabe la anterior es lo normal, y empezar hoy
        le borraria al socio los dias que ya tenia pagados.
        """
        cliente, inicio = datos.get('cliente'), datos.get('inicio')
        if not isinstance(cliente, Cliente) or not inicio:
            return

        anterior = (
            cliente.membresias.filter(
                activo=True, inicio__lte=inicio, fin__gte=inicio
            )
            .exclude(pk=self.instance.pk)
            .exclude(estado='cancelada')
            .order_by('-fin')
            .first()
        )
        if anterior is None:
            return

        datos['inicio'] = anterior.fin + timedelta(days=1)
        #: Lo lee la vista para avisarselo a quien esta cobrando.
        self.encadenada_tras = anterior

    def _sucursal(self, valor):
        """Con una sola sucursal no se pregunta: se toma esa."""
        sucursales = self.sucursales
        if valor:
            return sucursales.filter(pk=valor).first()
        return sucursales.first() if sucursales.count() == 1 else None

    def _get_validation_exclusions(self):
        exclusiones = super()._get_validation_exclusions()
        if not isinstance(self.cleaned_data.get('cliente'), Cliente):
            exclusiones.add('cliente')
        return exclusiones


class AsistenciaForm(GymModelForm):
    class Meta:
        model = Asistencia
        fields = ['cliente', 'sucursal', 'entrenamiento', 'tipo']


class AbonoForm(GymModelForm):
    """Un pago a cuenta del saldo de una membresia."""

    class Meta:
        model = Abono
        fields = ['monto', 'metodo_pago']
        labels = {'monto': 'Abona'}

    def __init__(self, *args, saldo=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.saldo = saldo
        self.fields['monto'].widget.attrs['inputmode'] = 'decimal'
        if saldo is not None:
            self.fields['monto'].initial = saldo
            self.fields['monto'].help_text = f'Debe {saldo}.'

    def clean_monto(self):
        monto = self.cleaned_data['monto']
        if monto <= 0:
            raise forms.ValidationError('Tiene que ser mayor a cero.')
        if self.saldo is not None and monto > self.saldo:
            raise forms.ValidationError(f'Es mas de lo que debe ({self.saldo}).')
        return monto
