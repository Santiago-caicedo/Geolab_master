from django.contrib import admin
from .models import ConstructoraEliminada, Informe, InformeEliminado, Obra, ObraEliminada

@admin.register(Obra)
class ObraAdmin(admin.ModelAdmin):
    list_display = ['nombre', 'constructora', 'fecha_creacion']
    search_fields = ['nombre', 'constructora__username']

@admin.register(Informe)
class InformeAdmin(admin.ModelAdmin):
    list_display = ['titulo', 'obra', 'fecha_creacion']
    search_fields = ['titulo']


@admin.register(InformeEliminado)
class InformeEliminadoAdmin(admin.ModelAdmin):
    list_display = ['titulo', 'obra_codigo', 'eliminado_por', 'fecha_eliminacion']
    search_fields = ['titulo', 'obra_codigo', 'obra_nombre']
    list_filter = ['fecha_eliminacion']
    readonly_fields = [f.name for f in InformeEliminado._meta.fields]

    def has_add_permission(self, request):
        return False


@admin.register(ObraEliminada)
class ObraEliminadaAdmin(admin.ModelAdmin):
    """Solo lectura. Borrar una fila deja que sincronizar_wordpress vuelva a traer esa obra."""
    list_display = ['codigo_obra', 'nombre', 'constructora_nombre', 'id_wp_original', 'num_informes',
                    'eliminado_por', 'fecha_eliminacion']
    search_fields = ['codigo_obra', 'nombre', 'constructora_codigo', 'constructora_nombre']
    list_filter = ['ciudad', 'fecha_eliminacion']
    readonly_fields = [f.name for f in ObraEliminada._meta.fields]

    def has_add_permission(self, request):
        return False


@admin.register(ConstructoraEliminada)
class ConstructoraEliminadaAdmin(admin.ModelAdmin):
    list_display = ['codigo', 'nombre', 'ciudad', 'num_obras', 'eliminado_por', 'fecha_eliminacion']
    search_fields = ['codigo', 'nombre', 'nit']
    list_filter = ['ciudad', 'fecha_eliminacion']
    readonly_fields = [f.name for f in ConstructoraEliminada._meta.fields]

    def has_add_permission(self, request):
        return False
