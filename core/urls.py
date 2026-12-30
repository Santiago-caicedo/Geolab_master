from django.urls import path
from . import views

urlpatterns = [
    # La raíz apunta al enrutador
    path('', views.dashboard_router, name='home'),

    # URLs para clientes
    path('informes/', views.dashboard_client, name='lista_informes'),
    path('mis-obras/<int:pk>/informes/', views.informes_obra_cliente, name='informes_obra_cliente'),

    # URLs DE GESTIÓN (Staff Geolab)
    path('empresas/', views.lista_constructoras, name='lista_constructoras'),
    path('empresas/nueva/', views.crear_constructora, name='crear_constructora'),
    path('empresas/<int:pk>/', views.detalle_constructora, name='detalle_constructora'),
    path('empresas/<int:pk>/editar/', views.editar_constructora, name='editar_constructora'),
    path('empresas/<int:pk>/acceso/', views.suspender_acceso_constructora, name='suspender_acceso_constructora'),
    path('empresas/<int:pk>/nueva-obra/', views.crear_obra, name='crear_obra'),
    path('empresas/<int:pk>/eliminar/', views.eliminar_constructora, name='eliminar_constructora'),


    path('obras/<int:pk>/', views.detalle_obra, name='detalle_obra'),
    path('obras/<int:pk>/editar/', views.editar_obra, name='editar_obra'),
    path('obras/<int:pk>/eliminar/', views.eliminar_obra, name='eliminar_obra'),
    path('obras/<int:pk>/informes/', views.lista_informes_obra, name='lista_informes_obra'),
    path('obras/<int:pk>/informes/eliminar/', views.eliminar_informes, name='eliminar_informes'),

    # Cargar informes
    path('cargar-informe/', views.cargar_informe, name='cargar_informe'),
    path('obras/<int:pk>/cargar-informe/', views.cargar_informe_obra, name='cargar_informe_obra'),
    path('obras/<int:pk>/informes/titulos/', views.titulos_informes_obra, name='titulos_informes_obra'),
]
