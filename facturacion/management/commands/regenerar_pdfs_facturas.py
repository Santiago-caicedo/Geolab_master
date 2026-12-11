"""
Vuelve a generar el PDF de las facturas ya emitidas con el formato actual (servicios agrupados por código y precio,
con la lista de informes). No cambia montos, estados ni registros: solo reemplaza el archivo PDF.

Las ANULADAS no se tocan: sus servicios ya se desvincularon y el PDF saldría vacío.
El PDF anterior se borra del storage después de guardar el nuevo (con file_overwrite=False el nuevo queda con otro
nombre y el viejo quedaría huérfano).

    python manage.py regenerar_pdfs_facturas                 # ensayo: solo cuenta
    python manage.py regenerar_pdfs_facturas --aplicar
    python manage.py regenerar_pdfs_facturas --aplicar --factura 31 --factura 32
    python manage.py regenerar_pdfs_facturas --aplicar --ciudad Bucaramanga
"""

from django.core.management.base import BaseCommand

from facturacion.models import Factura
from facturacion.views import _generar_pdf_factura


class Command(BaseCommand):
    help = 'Regenera el PDF de las facturas pendientes y pagadas con el formato actual. Sin --aplicar solo cuenta.'

    def add_arguments(self, parser):
        parser.add_argument('--aplicar', action='store_true', help='Regenera de verdad (sin esto es ensayo).')
        parser.add_argument('--factura', type=int, action='append', help='Solo esta factura (se puede repetir).')
        parser.add_argument('--ciudad', help='Solo facturas de constructoras de esta ciudad.')

    def handle(self, *args, **opts):
        qs = Factura.objects.exclude(estado='ANULADA').select_related('obra', 'constructora').order_by('pk')
        if opts['factura']:
            qs = qs.filter(pk__in=opts['factura'])
        if opts['ciudad']:
            qs = qs.filter(constructora__ciudad__iexact=opts['ciudad'])
        total = qs.count()
        if not opts['aplicar']:
            self.stdout.write(f'Ensayo: se regenerarían {total} PDF de facturas (pendientes y pagadas). '
                              'Corra con --aplicar para hacerlo.')
            return

        ok, fallas = 0, []
        for factura in qs.iterator():
            anterior = factura.pdf_archivo.name if factura.pdf_archivo else ''
            try:
                _generar_pdf_factura(factura, None)
            except Exception as e:  # una factura con problema no detiene las demás
                fallas.append((factura.pk, e))
                self.stderr.write(f'  #{factura.pk}: no se pudo generar ({e})')
                continue
            if anterior and anterior != factura.pdf_archivo.name:
                try:
                    factura.pdf_archivo.storage.delete(anterior)
                except Exception as e:
                    self.stderr.write(f'  #{factura.pk}: PDF nuevo guardado, el anterior no se pudo borrar ({e})')
            ok += 1
            self.stdout.write(f'  #{factura.pk} {factura.obra.codigo_obra}: listo')

        self.stdout.write(self.style.SUCCESS(f'Regenerados {ok} de {total} PDF.'))
        if fallas:
            self.stdout.write(self.style.WARNING(f'Fallaron {len(fallas)}: ' + ', '.join(f'#{pk}' for pk, _ in fallas)))
