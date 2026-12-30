"""
Borrado de obras y empresas desde el portal (solo superusuarios; ver views.eliminar_obra
y views.eliminar_constructora).

Reglas:
- Lo que tiene facturación (servicios registrados o facturas) NO se borra: esas relaciones
  son PROTECT y la factura quedaría sin obra. Se avisa antes, en la ventana de confirmación.
- Lo demás se va en cascada: informes (y sus PDF), remisiones, muestras, hojas de trabajo,
  ensayos, informes de ensayo y lista de precios. Con la empresa se borran además las
  cuentas de sus clientes (una cuenta de cliente sin empresa no sirve para nada).
- Cada borrado queda en ObraEliminada / ConstructoraEliminada, y sincronizar_wordpress no
  vuelve a traer los proyectos que estén ahí.
"""
import logging
import threading

from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import ProtectedError

from users.models import ClienteExterno, UsuarioBase

from .models import ConstructoraEliminada, Informe, Obra, ObraEliminada

logger = logging.getLogger(__name__)

# Hasta aquí los archivos se borran antes de responder; con más, en segundo plano
# (una empresa grande tiene miles de PDF en S3 y la petición no puede esperarlos).
ARCHIVOS_EN_LINEA = 50


class NoSePuedeEliminar(Exception):
    """El borrado se rechazó; el mensaje es para mostrar al usuario."""


def _n(n, singular, plural):
    return f'{n:,} {singular if n == 1 else plural}'.replace(',', '.')


def _conteos(obras):
    """Todo lo que cuelga de un conjunto de obras (queryset)."""
    from ensayos.models import InformeEnsayo, ResultadoMuestra
    from facturacion.models import Factura, PrecioServicio, RegistroServicio
    from solicitudes.models import Muestra, RemisionMuestras

    ensayos = ResultadoMuestra.objects.filter(hoja_trabajo__remision__obra__in=obras)
    return {
        'informes': Informe.objects.filter(obra__in=obras).count(),
        'remisiones': RemisionMuestras.objects.filter(obra__in=obras).count(),
        'muestras': Muestra.objects.filter(remision__obra__in=obras).count(),
        'ensayos': ensayos.exclude(estado='pendiente').count(),
        'informes_ensayo': InformeEnsayo.objects.filter(obra__in=obras).count(),
        'precios': PrecioServicio.objects.filter(obra__in=obras).count(),
        'registros': RegistroServicio.objects.filter(obra__in=obras).count(),
        'facturas': Factura.objects.filter(obra__in=obras).count(),
    }


def _lineas(c):
    """Lo que se pierde, en frases para la ventana de confirmación."""
    lineas = []
    if c['remisiones']:
        detalle = _n(c['muestras'], 'muestra', 'muestras')
        if c['ensayos']:
            detalle += ', ' + _n(c['ensayos'], 'ensayo registrado', 'ensayos registrados')
        lineas.append(f"{_n(c['remisiones'], 'remisión', 'remisiones')} ({detalle})")
    if c['informes_ensayo']:
        lineas.append(_n(c['informes_ensayo'], 'informe de ensayo generado', 'informes de ensayo generados'))
    if c['precios']:
        lineas.append(_n(c['precios'], 'precio de su lista', 'precios de su lista'))
    return lineas


def _bloqueo_facturacion(c):
    partes = []
    if c['registros']:
        partes.append(_n(c['registros'], 'servicio registrado', 'servicios registrados'))
    if c['facturas']:
        partes.append(_n(c['facturas'], 'factura', 'facturas'))
    return ' y '.join(partes)


def _aviso_informes(n, de_que):
    """La frase destacada de la ventana: cuántos informes tiene y que se van a eliminar."""
    if not n:
        return ''
    if n == 1:
        return (f'{de_que} tiene 1 informe. Se va a eliminar, con su PDF, '
                'y el cliente dejará de verlo en el portal.')
    return (f'{de_que} tiene {_n(n, "informe", "informes")}. Se van a eliminar todos, con sus PDF, '
            'y el cliente dejará de verlos en el portal.')


def resumen_obra(obra):
    """
    {'aviso': '', 'lineas': [...], 'bloqueo': ''}: los informes que se perderían (frase
    destacada), qué más se borraría con la obra y, si no se puede, por qué.
    """
    c = _conteos(Obra.objects.filter(pk=obra.pk))
    lineas = _lineas(c)
    residentes = obra.residentes_asignados.count()
    if residentes:
        lineas.append('El acceso de ' + _n(residentes, 'usuario asignado', 'usuarios asignados')
                      + ' (las cuentas no se borran)')
    bloqueo = _bloqueo_facturacion(c)
    if bloqueo:
        bloqueo = (f'Esta obra tiene {bloqueo} en Facturación y no se puede eliminar: '
                   'esos registros quedarían sin obra. Si es una obra duplicada, hay que unirla con la correcta.')
    return {'aviso': _aviso_informes(c['informes'], 'Esta obra'), 'lineas': lineas, 'bloqueo': bloqueo}


def _cuentas_cliente(empresa):
    """Cuentas que se borran con la empresa: sus clientes, nunca superusuarios ni personal de Geolab."""
    return UsuarioBase.objects.filter(perfil_cliente__empresa=empresa, is_superuser=False,
                                      is_staff=False, es_geolab=False)


def resumen_constructora(empresa):
    from facturacion.models import Factura

    obras = Obra.objects.filter(constructora=empresa)
    c = _conteos(obras)
    n_obras = obras.count()
    aviso = ''
    if n_obras:
        aviso = (f'Se {"va a eliminar su obra" if n_obras == 1 else f"van a eliminar sus {n_obras} obras"}. '
                 + _aviso_informes(c['informes'], 'En total')).strip()
    lineas = _lineas(c)
    cuentas = list(_cuentas_cliente(empresa).order_by('username').values_list('username', flat=True))
    if cuentas:
        muestra = ', '.join(cuentas[:6]) + (f' y {len(cuentas) - 6} más' if len(cuentas) > 6 else '')
        lineas.append(f"{_n(len(cuentas), 'cuenta de cliente', 'cuentas de cliente')}: {muestra}")

    c['facturas'] = max(c['facturas'], Factura.objects.filter(constructora=empresa).count())
    bloqueo = _bloqueo_facturacion(c)
    if bloqueo:
        con_fact = sorted(set(
            obras.filter(registros_servicio__isnull=False).values_list('codigo_obra', flat=True)
        ) | set(obras.filter(facturas__isnull=False).values_list('codigo_obra', flat=True)))
        donde = f" (obras {', '.join(con_fact[:8])}{'…' if len(con_fact) > 8 else ''})" if con_fact else ''
        bloqueo = (f'Esta empresa tiene {bloqueo} en Facturación{donde} y no se puede eliminar: '
                   'esos registros quedarían sin empresa.')
    return {'aviso': aviso, 'lineas': lineas, 'bloqueo': bloqueo}


def _archivos_de(obras):
    """Rutas en el storage de los PDF/XLSX que cuelgan de las obras."""
    from ensayos.models import InformeEnsayo

    nombres = set(Informe.objects.filter(obra__in=obras).exclude(archivo='')
                  .exclude(archivo__isnull=True).values_list('archivo', flat=True))
    for xlsx, pdf in InformeEnsayo.objects.filter(obra__in=obras).values_list('archivo_xlsx', 'archivo_pdf'):
        nombres.update(n for n in (xlsx, pdf) if n)
    return nombres


def _programar_borrado_archivos(nombres):
    """
    Borra los archivos al confirmar la transacción. Antes descarta los que todavía usa
    otro informe (hay informes de obras distintas que comparten el mismo PDF).
    """
    en_uso = set(Informe.objects.filter(archivo__in=nombres).values_list('archivo', flat=True))
    nombres = sorted(nombres - en_uso)
    if not nombres:
        return

    def borrar():
        for nombre in nombres:
            try:
                default_storage.delete(nombre)
            except Exception:  # noqa: BLE001 - el registro ya se borró; solo se deja en el log
                logger.exception('No se pudo borrar el archivo %s', nombre)

    def al_confirmar():
        if len(nombres) <= ARCHIVOS_EN_LINEA:
            borrar()
        else:
            threading.Thread(target=borrar, name='borrar-archivos-obra', daemon=True).start()

    transaction.on_commit(al_confirmar)


def _anotar_obras(obras, usuario):
    from django.db.models import Count

    ObraEliminada.objects.bulk_create([
        ObraEliminada(
            codigo_obra=o.codigo_obra, nombre=o.nombre, id_wp_original=o.id_wp_original,
            constructora_codigo=o.constructora.codigo, constructora_nombre=o.constructora.nombre,
            ciudad=o.constructora.ciudad or '', num_informes=o.n_inf, num_remisiones=o.n_rem,
            eliminado_por=usuario,
        )
        for o in obras.select_related('constructora').annotate(
            n_inf=Count('informes', distinct=True), n_rem=Count('remisiones', distinct=True))
    ])


def eliminar_obra(obra, usuario):
    """Borra la obra con todo lo que cuelga de ella. Lanza NoSePuedeEliminar si tiene facturación."""
    with transaction.atomic():
        obras = Obra.objects.filter(pk=obra.pk)
        bloqueo = resumen_obra(obra)['bloqueo']
        if bloqueo:
            raise NoSePuedeEliminar(bloqueo)
        archivos = _archivos_de(obras)
        _anotar_obras(obras, usuario)
        try:
            obra.delete()
        except ProtectedError as e:
            raise NoSePuedeEliminar('La obra tiene registros protegidos y no se puede eliminar.') from e
        _programar_borrado_archivos(archivos)
    logger.info('Obra %s "%s" eliminada por %s', obra.codigo_obra, obra.nombre, usuario)


def eliminar_constructora(empresa, usuario):
    """Borra la empresa, sus obras y las cuentas de sus clientes. Devuelve cuántas cuentas borró."""
    with transaction.atomic():
        bloqueo = resumen_constructora(empresa)['bloqueo']
        if bloqueo:
            raise NoSePuedeEliminar(bloqueo)
        obras = Obra.objects.filter(constructora=empresa)
        archivos = _archivos_de(obras)
        cuentas = _cuentas_cliente(empresa)
        nombres_cuentas = list(cuentas.order_by('username').values_list('username', flat=True))
        ConstructoraEliminada.objects.create(
            codigo=empresa.codigo, nombre=empresa.nombre, nit=empresa.nit or '', ciudad=empresa.ciudad or '',
            num_obras=obras.count(), usuarios=', '.join(nombres_cuentas), eliminado_por=usuario,
        )
        _anotar_obras(obras, usuario)
        try:
            UsuarioBase.objects.filter(pk__in=list(cuentas.values_list('pk', flat=True))).delete()
            # Perfiles de cliente que queden (personal de Geolab con perfil): solo el perfil
            ClienteExterno.objects.filter(empresa=empresa).delete()
            empresa.delete()
        except ProtectedError as e:
            raise NoSePuedeEliminar('La empresa tiene registros protegidos y no se puede eliminar.') from e
        _programar_borrado_archivos(archivos)
    logger.info('Empresa %s "%s" eliminada por %s (%d cuentas)', empresa.codigo, empresa.nombre,
                usuario, len(nombres_cuentas))
    return len(nombres_cuentas)
