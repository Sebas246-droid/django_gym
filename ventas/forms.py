from django import forms

from core.forms import GymModelForm
from ventas.models import Salida


class SalidaForm(GymModelForm):
    class Meta:
        model = Salida
        fields = ['categoria', 'concepto', 'monto', 'metodo_pago', 'comprobante', 'nota']
        labels = {'categoria': 'Tipo de gasto', 'nota': 'Nota (opcional)'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['monto'].widget.attrs.update({'inputmode': 'decimal', 'placeholder': '0'})
        self.fields['concepto'].widget.attrs['placeholder'] = 'Ej. Recibo de luz de diciembre'
        self.fields['comprobante'].label = 'Comprobante (opcional)'
        # Se pregunta por el origen del dinero, que es lo que se cuadra:
        # el efectivo contra el cajon y lo demas contra el estado del banco.
        self.fields['metodo_pago'].label = 'De donde salio el dinero'
        self.fields['metodo_pago'].choices = Salida.ORIGENES

    def clean_monto(self):
        monto = self.cleaned_data['monto']
        if monto <= 0:
            raise forms.ValidationError('Tiene que ser mayor a cero.')
        return monto


class SalidaEditarForm(SalidaForm):
    """
    Corregir una salida ya registrada. Ademas de lo de siempre deja mover la
    fecha: una salida capturada en el dia equivocado descuadra dos cortes.
    """

    class Meta(SalidaForm.Meta):
        fields = ['fecha', *SalidaForm.Meta.fields]
        labels = {**SalidaForm.Meta.labels, 'fecha': 'Fecha y hora'}
        widgets = {
            'fecha': forms.DateTimeInput(
                attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M'
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['fecha'].input_formats = ['%Y-%m-%dT%H:%M']
