from django.contrib import admin

from clientes.models import (
    Abono,
    Asistencia,
    Cliente,
    ClienteMembresia,
    FirmaReglamento,
    Huella,
    Membresia,
)


@admin.register(FirmaReglamento)
class FirmaReglamentoAdmin(admin.ModelAdmin):
    list_display = ['cliente', 'gym', 'aceptado_en', 'usuario']
    list_filter = ['gym']
    search_fields = ['cliente__nombre']
    readonly_fields = ['texto', 'aceptado_en']


@admin.register(Huella)
class HuellaAdmin(admin.ModelAdmin):
    # La plantilla no se muestra ni se edita: es dato personal sensible y en
    # pantalla no dice nada util.
    list_display = ['cliente', 'dedo', 'calidad', 'lector', 'activo']
    list_filter = ['gym', 'dedo', 'activo']
    search_fields = ['cliente__nombre']


@admin.register(Membresia)
class MembresiaAdmin(admin.ModelAdmin):
    list_display = ['nombre', 'gym', 'precio', 'duracion_dias', 'visible_en_sitio', 'activo']
    list_filter = ['gym', 'visible_en_sitio', 'activo']


@admin.register(Cliente)
class ClienteAdmin(admin.ModelAdmin):
    list_display = ['nombre', 'gym', 'sucursal', 'telefono', 'activo']
    list_filter = ['gym', 'sucursal', 'activo']
    search_fields = ['nombre', 'telefono', 'correo']


@admin.register(ClienteMembresia)
class ClienteMembresiaAdmin(admin.ModelAdmin):
    list_display = ['cliente', 'membresia', 'inicio', 'fin', 'estado',
                    'precio', 'metodo_pago', 'usuario']
    list_filter = ['gym', 'estado', 'metodo_pago']


@admin.register(Abono)
class AbonoAdmin(admin.ModelAdmin):
    list_display = ['membresia', 'monto', 'metodo_pago', 'fecha', 'usuario']
    list_filter = ['gym', 'metodo_pago']


@admin.register(Asistencia)
class AsistenciaAdmin(admin.ModelAdmin):
    list_display = ['cliente', 'tipo', 'fecha_hora', 'sucursal', 'entrenamiento']
    list_filter = ['gym', 'sucursal', 'tipo']
