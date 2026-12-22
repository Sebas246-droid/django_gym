from django.contrib import admin

from ventas.models import Salida, Venta, VentaDetalle


class VentaDetalleInline(admin.TabularInline):
    model = VentaDetalle
    extra = 0


@admin.register(Venta)
class VentaAdmin(admin.ModelAdmin):
    list_display = ['id', 'gym', 'sucursal', 'cliente', 'fecha',
                    'total', 'metodo_pago', 'estado']
    list_filter = ['gym', 'sucursal', 'estado', 'metodo_pago']
    inlines = [VentaDetalleInline]


@admin.register(Salida)
class SalidaAdmin(admin.ModelAdmin):
    list_display = ['concepto', 'gym', 'sucursal', 'categoria', 'monto',
                    'metodo_pago', 'fecha', 'usuario', 'cancelada_en']
    list_filter = ['gym', 'sucursal', 'categoria', 'metodo_pago']
