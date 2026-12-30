from django.core.management.base import BaseCommand
from django.db import transaction

from solicitudes.models import RemisionMuestras
from solicitudes.views import crear_hoja_trabajo_y_resultados


class Command(BaseCommand):
    help = ('Crea las hojas de trabajo y resultados que falten en remisiones completadas. '
            'Usa la misma regla que al enviar la remisión: solo las muestras que van a hoja '
            '(hoy cilindros; ver ensayos.geometry.GEOMETRIAS_ACTIVAS).')

    def handle(self, *args, **options):
        self.stdout.write('Buscando remisiones con muestras sin hoja de trabajo...')
        hojas = resultados = 0
        for remision in RemisionMuestras.objects.filter(estado='completada').select_related('obra'):
            if not remision.muestras.exists():
                continue
            tenia_hoja = hasattr(remision, 'hoja_trabajo')
            with transaction.atomic():
                hoja, nuevos = crear_hoja_trabajo_y_resultados(remision)
            if hoja is None or not (nuevos or not tenia_hoja):
                continue
            hojas += 0 if tenia_hoja else 1
            resultados += nuevos
            self.stdout.write(f'  + {remision.obra.codigo_obra} Rem#{remision.orden_trabajo}: '
                              f'{nuevos} muestras{"" if tenia_hoja else " (hoja nueva)"}')
        self.stdout.write(self.style.SUCCESS(f'Listo! {hojas} hojas creadas, {resultados} resultados agregados.'))
