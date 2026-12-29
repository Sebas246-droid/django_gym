from django.urls import path

from ventas import corte_excel, pos, salidas, views

app_name = 'ventas'

urlpatterns = [
    # Punto de venta: la unica forma de cobrar
    path('pos/', pos.POSView.as_view(), name='pos'),
    path('pos/agregar/<int:pk>/', pos.AgregarView.as_view(), name='pos_agregar'),
    path('pos/linea/<int:pk>/', pos.LineaView.as_view(), name='pos_linea'),
    path('pos/cobrar/', pos.CobrarView.as_view(), name='pos_cobrar'),
    path('pos/cancelar/', pos.CancelarView.as_view(), name='pos_cancelar'),

    # Salidas: gastos y retiros de caja
    path('salidas/', salidas.SalidaListView.as_view(), name='salida_list'),
    path('salidas/nueva/', salidas.SalidaCreateView.as_view(), name='salida_create'),
    path('salidas/<int:pk>/editar/', salidas.SalidaUpdateView.as_view(), name='salida_update'),
    path(
        'salidas/<int:pk>/cancelar/',
        salidas.SalidaCancelarView.as_view(),
        name='salida_cancelar',
    ),

    # Historial, de lectura
    path('', views.VentaListView.as_view(), name='venta_list'),
    path('corte.xlsx', corte_excel.CorteExcelView.as_view(), name='corte_excel'),
    path('<int:pk>/', views.VentaDetailView.as_view(), name='venta_detail'),
    path('<int:pk>/cancelar/', views.VentaCancelarView.as_view(), name='venta_cancelar'),
    path('<int:pk>/corregir/', views.VentaCorregirView.as_view(), name='venta_corregir'),
]
