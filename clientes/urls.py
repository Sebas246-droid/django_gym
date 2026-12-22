from django.urls import path

from clientes import views

app_name = 'clientes'

urlpatterns = [
    path('', views.ClienteListView.as_view(), name='cliente_list'),
    path('nuevo/', views.ClienteCreateView.as_view(), name='cliente_create'),
    path(
        'por-telefono/',
        views.ClientePorTelefonoView.as_view(),
        name='cliente_por_telefono',
    ),
    path('<int:pk>/', views.ClienteDetailView.as_view(), name='cliente_detail'),
    path('<int:pk>/editar/', views.ClienteUpdateView.as_view(), name='cliente_update'),
    path('<int:pk>/baja/', views.ClienteDeleteView.as_view(), name='cliente_delete'),
    path(
        '<int:pk>/credencial/',
        views.ClienteCredencialView.as_view(),
        name='cliente_credencial',
    ),
    path(
        '<int:pk>/credencial.png',
        views.ClienteCredencialImagenView.as_view(),
        name='cliente_credencial_imagen',
    ),

    path(
        'staff/asistencia/',
        views.StaffAsistenciaView.as_view(),
        name='staff_asistencia',
    ),

    path('membresias/', views.MembresiaListView.as_view(), name='membresia_list'),
    path(
        'membresias/nueva/', views.MembresiaCreateView.as_view(), name='membresia_create'
    ),
    path(
        'membresias/<int:pk>/editar/',
        views.MembresiaUpdateView.as_view(),
        name='membresia_update',
    ),
    path(
        'membresias/<int:pk>/baja/',
        views.MembresiaDeleteView.as_view(),
        name='membresia_delete',
    ),

    path(
        'ventas-membresia/',
        views.ClienteMembresiaListView.as_view(),
        name='clientemembresia_list',
    ),
    path(
        'ventas-membresia/nueva/',
        views.ClienteMembresiaCreateView.as_view(),
        name='clientemembresia_create',
    ),
    path(
        'ventas-membresia/<int:pk>/editar/',
        views.ClienteMembresiaUpdateView.as_view(),
        name='clientemembresia_update',
    ),
    path(
        'ventas-membresia/<int:pk>/abonar/',
        views.AbonoCreateView.as_view(),
        name='abono_create',
    ),
    path(
        'ventas-membresia/<int:pk>/cancelar/',
        views.ClienteMembresiaCancelarView.as_view(),
        name='clientemembresia_cancelar',
    ),

    path(
        '<int:pk>/reglamento/',
        views.ReglamentoFirmarView.as_view(),
        name='reglamento_firmar',
    ),
    path(
        '<int:pk>/rostro/', views.RostroEnrolarView.as_view(), name='rostro_enrolar'
    ),
    path(
        '<int:pk>/rostro/borrar/',
        views.RostroBorrarView.as_view(),
        name='rostro_borrar',
    ),
    path(
        '<int:pk>/huella/', views.HuellaEnrolarView.as_view(), name='huella_enrolar'
    ),
    path(
        'huella/<int:pk>/quitar/',
        views.HuellaBorrarView.as_view(),
        name='huella_borrar',
    ),

    path('asistencias/', views.AsistenciaListView.as_view(), name='asistencia_list'),
    path('acceso/', views.CheckinView.as_view(), name='checkin'),
    path(
        'acceso/rostro/', views.CheckinRostroView.as_view(), name='checkin_rostro'
    ),
    path(
        'acceso/rostro/interruptor/',
        views.AccesoRostroInterruptorView.as_view(),
        name='acceso_rostro_interruptor',
    ),
    path(
        'acceso/huella/', views.CheckinHuellaView.as_view(), name='checkin_huella'
    ),
    path(
        'acceso/<int:pk>/registrar/',
        views.AsistenciaRegistrarView.as_view(),
        name='asistencia_registrar',
    ),
    path(
        'acceso/asistencia/<int:pk>/entrenamiento/',
        views.AsistenciaEntrenamientoView.as_view(),
        name='asistencia_entrenamiento',
    ),
]
