from django.shortcuts import get_object_or_404, render, redirect
from django.urls import reverse
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import models
from django.db.models import Count, Q
from django.contrib import messages
from django.http import JsonResponse
from django.utils import timezone
from .forms import ConstructoraForm, ObraForm
from users.models import Constructora
from .models import Informe, Obra

@login_required
def dashboard_router(request):
    """Redirige al dashboard correcto según el tipo de usuario"""
    if request.user.es_geolab:
        # Verificar si es tecnico de laboratorio
        if request.user.es_tecnico_laboratorio:
            return redirect('dashboard_tecnico')
        # Roles confinados al SGC (coordinador y usuarios de calidad)
        if request.user.es_confinado_a_calidad:
            return redirect('explorador_calidad')
        # Usuario de Facturación: su único módulo
        if request.user.es_usuario_facturacion:
            return redirect('seleccionar_ciudad_facturacion')
        return dashboard_staff(request)
    elif request.user.es_cliente:
        # Verificar si es remitente (nuevo rol)
        if request.user.es_remitente:
            return redirect('dashboard_remitente')
        return dashboard_client(request)
    else:
        return render(request, 'core/pending.html') # Usuario sin rol definido

@login_required
def dashboard_staff(request):
    """Panel principal del staff: el día del laboratorio (agenda de falla) y la actividad reciente."""
    from collections import Counter
    from datetime import datetime, timedelta
    from users.models import Constructora
    from solicitudes.models import RemisionMuestras
    from ensayos.models import ResultadoMuestra

    hoy = timezone.localdate()
    ahora = timezone.localtime()

    # Agenda de falla: muestras pendientes por fecha de ensayo (fecha_toma + edad), vencidas y próximos 7 días
    por_dia, vencidas = Counter(), 0
    pendientes = (ResultadoMuestra.objects.filter(estado='pendiente')
                  .exclude(muestra__fecha_toma__isnull=True).exclude(muestra__edad_ensayo_dias__isnull=True)
                  .values_list('muestra__fecha_toma', 'muestra__edad_ensayo_dias'))
    for fecha_toma, edad in pendientes:
        dia = fecha_toma + timedelta(days=edad)
        if dia < hoy:
            vencidas += 1
        elif (dia - hoy).days < 7:
            por_dia[dia] += 1
    agenda = [{'fecha': hoy + timedelta(days=i), 'n': por_dia[hoy + timedelta(days=i)], 'hoy': i == 0, 'manana': i == 1}
              for i in range(7)]
    pico = max([d['n'] for d in agenda] + [1])
    for d in agenda:
        d['alto'] = round(d['n'] * 100 / pico)

    inicio_mes = timezone.make_aware(datetime(hoy.year, hoy.month, 1))
    hace_30 = ahora - timedelta(days=30)
    obras_activas = (
        Obra.objects.select_related('constructora')
        .annotate(
            informes_recientes=Count('informes', filter=Q(informes__fecha_creacion__gte=hace_30), distinct=True),
            remisiones_recientes=Count('remisiones', filter=Q(remisiones__fecha_creacion__gte=hace_30), distinct=True),
        )
        .filter(Q(informes_recientes__gt=0) | Q(remisiones_recientes__gt=0))
        .order_by('-informes_recientes', '-remisiones_recientes')[:6]
    )

    context = {
        'saludo': 'Buenos días' if ahora.hour < 12 else 'Buenas tardes' if ahora.hour < 19 else 'Buenas noches',
        'total_empresas': Constructora.objects.count(),
        'total_obras': Obra.objects.count(),
        'total_informes': Informe.objects.count(),
        'informes_mes': Informe.objects.filter(fecha_creacion__gte=inicio_mes).count(),
        'remisiones_pendientes': RemisionMuestras.objects.filter(estado='enviada').count(),
        'agenda': agenda,
        'ensayos_hoy': agenda[0]['n'],
        'ensayos_semana': sum(d['n'] for d in agenda),
        'ensayos_vencidos': vencidas,
        'ultimos_informes': Informe.objects.select_related('obra', 'obra__constructora').order_by('-fecha_creacion')[:8],
        'ultimas_remisiones': (RemisionMuestras.objects.select_related('obra', 'obra__constructora')
                               .annotate(num_muestras=Count('muestras')).order_by('-fecha_creacion')[:6]),
        'obras_activas': obras_activas,
    }
    return render(request, 'core/home_staff.html', context)

@login_required
def dashboard_client(request):
    """
    Inicio del cliente (residente o director): sus obras y los informes más recientes,
    con el mismo esquema "registro" del staff.
    """
    from django.db.models import Max

    perfil = request.user.perfil_cliente
    hoy = timezone.localdate()
    inicio_mes = hoy.replace(day=1)

    if perfil.rol == 'director':
        obras = Obra.objects.filter(constructora=perfil.empresa)
    else:
        obras = perfil.obras_asignadas.all()
    obras = sorted(
        obras.annotate(
            num_informes=Count('informes', distinct=True),
            informes_mes=Count('informes', distinct=True, filter=Q(informes__fecha_creacion__date__gte=inicio_mes)),
            ultimo_informe=Max('informes__fecha_creacion'),
        ),
        key=lambda o: _orden_natural(o.codigo_obra),
    )
    for o in obras:
        o.actividad = _actividad(o.ultimo_informe)

    informes = Informe.objects.filter(obra__in=[o.pk for o in obras])
    recientes = list(informes.exclude(fecha_creacion__isnull=True).select_related('obra').order_by('-fecha_creacion')[:12])
    ultima = max((o for o in obras if o.ultimo_informe), key=lambda o: o.ultimo_informe, default=None)
    if ultima:
        dias = (hoy - timezone.localtime(ultima.ultimo_informe).date()).days
        ultima.hace = 'hoy' if dias <= 0 else 'ayer' if dias == 1 else f'hace {dias} días'

    return render(request, 'core/home_client.html', {
        'perfil': perfil,
        'obras': obras,
        'una_obra': obras[0] if len(obras) == 1 else None,
        'recientes': recientes,
        'total_informes': sum(o.num_informes for o in obras),
        'informes_mes': sum(o.informes_mes for o in obras),
        'obra_ultimo': ultima,
        'hoy': hoy,
    })


@login_required
def informes_obra_cliente(request, pk):
    """Ruta vieja del portal de clientes: ahora la lista de informes es la misma del staff."""
    return redirect('lista_informes_obra', pk=pk)


@login_required
def lista_constructoras(request):
    """
    NIVEL 1: Directorio de empresas por sede, con búsqueda y actividad.
    """
    # Seguridad: Solo staff de Geolab debe ver esto
    if not request.user.es_geolab:
        return redirect('home')

    todas = Constructora.objects.all()
    # Sedes con su número de empresas (pestañas de filtro)
    sedes = list(
        todas.exclude(ciudad__isnull=True).exclude(ciudad='')
        .values('ciudad').annotate(n=Count('pk')).order_by('-n', 'ciudad')
    )

    q = (request.GET.get('q') or '').strip()
    ciudad_filtro = request.GET.get('ciudad') or ''

    queryset = _con_actividad(todas)
    if q:
        queryset = queryset.filter(Q(nombre__icontains=q) | Q(codigo__icontains=q) | Q(nit__icontains=q))
    if ciudad_filtro:
        queryset = queryset.filter(ciudad=ciudad_filtro)
    # Mismo orden de sedes que las pestañas (la más grande primero); sin ciudad al final
    rango = {s['ciudad']: i for i, s in enumerate(sedes)}
    constructoras = sorted(queryset, key=lambda c: (rango.get(c.ciudad, len(rango)), _orden_natural(c.codigo)))
    for c in constructoras:
        c.actividad = _actividad(c.ultimo_informe)

    context = {
        'constructoras': constructoras,
        'sedes': sedes,
        'total_empresas': todas.count(),
        'total_obras': Obra.objects.count(),
        'total_informes': Informe.objects.count(),
        'q_actual': q,
        'ciudad_actual': ciudad_filtro,
        'hoy': timezone.localdate(),
    }
    return render(request, 'core/lista_constructoras.html', context)


def _actividad(fecha):
    """Color del punto de actividad según el último informe: reciente (30 días), media (6 meses), quieta, nunca."""
    if not fecha:
        return 'nunca'
    dias = (timezone.now() - fecha).days
    if dias <= 30:
        return 'reciente'
    return 'media' if dias <= 180 else 'quieta'


def _orden_natural(codigo):
    """'BUC53-10' -> ('buc', 53, '-', 10): así BUC53-2 va antes que BUC53-10."""
    import re
    return tuple(int(t) if t.isdigit() else t.lower() for t in re.split(r'(\d+)', codigo or '') if t)


def _con_actividad(constructoras):
    """Anota obras, usuarios, informes y fecha del último informe con subconsultas
    (contar con joins cruzados multiplica los números)."""
    from django.db.models import F, Func, IntegerField, OuterRef, Subquery
    from django.db.models.functions import Coalesce
    from users.models import ClienteExterno

    def contar(qs):
        # SELECT COUNT(id) FROM ... WHERE fk = externo  (Func no agrega GROUP BY)
        return Coalesce(Subquery(
            qs.order_by().annotate(c=Func(F('pk'), function='COUNT')).values('c'),
            output_field=IntegerField()), 0)

    obras = Obra.objects.filter(constructora=OuterRef('pk'))
    usuarios = ClienteExterno.objects.filter(empresa=OuterRef('pk'))
    informes = Informe.objects.filter(obra__constructora=OuterRef('pk'))
    ultimo = Informe.objects.filter(obra__constructora=OuterRef('pk'), fecha_creacion__isnull=False) \
        .order_by('-fecha_creacion').values('fecha_creacion')[:1]
    return constructoras.annotate(
        num_obras=contar(obras), num_usuarios=contar(usuarios), num_informes=contar(informes),
        ultimo_informe=Subquery(ultimo),
    )


@login_required
def detalle_constructora(request, pk):
    """NIVEL 2: Expediente de la empresa (obras, usuarios del portal y actividad)."""
    from django.db.models import Max
    from users.models import ClienteExterno

    empresa = get_object_or_404(Constructora, pk=pk)

    # Solo staff o el director de esa empresa
    perfil = getattr(request.user, 'perfil_cliente', None)
    es_director_propio = (request.user.es_cliente and perfil is not None
                          and perfil.empresa_id == empresa.pk and perfil.rol == 'director')
    if not (request.user.es_geolab or es_director_propio):
        return render(request, 'core/pending.html')  # O un 403 Forbidden

    obras = sorted(
        empresa.obras.annotate(
            num_informes=Count('informes', distinct=True),
            num_remisiones=Count('remisiones', distinct=True),
            ultimo_informe=Max('informes__fecha_creacion'),
        ),
        key=lambda o: _orden_natural(o.codigo_obra),
    )
    for o in obras:
        o.actividad = _actividad(o.ultimo_informe)
    usuarios = ClienteExterno.objects.filter(empresa=empresa).select_related('user').order_by('rol', 'user__first_name')
    empresa_act = _con_actividad(Constructora.objects.filter(pk=empresa.pk)).get()

    return render(request, 'core/detalle_constructora.html', {
        'empresa': empresa,
        'obras': obras,
        'usuarios': usuarios,
        'total_informes': empresa_act.num_informes,
        'ultimo_informe': empresa_act.ultimo_informe,
        'total_remisiones': sum(o.num_remisiones for o in obras),
        'obras_activas': sum(1 for o in obras if o.actividad in ('reciente', 'media')),
        'hoy': timezone.localdate(),
        'puede_suspender': request.user.is_superuser or request.user.es_admin_geolab,
        'suspendida': empresa.informes_suspendidos or empresa.remisiones_suspendidas,
        'borrado': _resumen_borrado(request.user, empresa=empresa),
    })

@login_required
def suspender_acceso_constructora(request, pk):
    """
    Suspende o reactiva el acceso al portal de los clientes de una empresa (POST, staff
    administrativo). Dos interruptores: informes (residentes y directores) y remisiones
    (remitentes). El corte lo aplica users.middleware.SuspensionClienteMiddleware.
    """
    empresa = get_object_or_404(Constructora, pk=pk)
    if request.method != 'POST':
        return redirect('detalle_constructora', pk=pk)
    if not (request.user.is_superuser or request.user.es_admin_geolab):
        messages.error(request, 'Solo el personal administrativo de Geolab puede cambiar el acceso de una empresa.')
        return redirect('detalle_constructora', pk=pk)

    antes = (empresa.informes_suspendidos, empresa.remisiones_suspendidas)
    empresa.informes_suspendidos = request.POST.get('informes') == '1'
    empresa.remisiones_suspendidas = request.POST.get('remisiones') == '1'
    if (empresa.informes_suspendidos, empresa.remisiones_suspendidas) == antes:
        messages.info(request, 'El acceso de la empresa quedó igual que estaba.')
        return redirect('detalle_constructora', pk=pk)
    empresa.suspension_actualizada = timezone.now()
    empresa.suspension_por = request.user
    empresa.save(update_fields=['informes_suspendidos', 'remisiones_suspendidas',
                                'suspension_actualizada', 'suspension_por'])

    suspendido = [n for n, v in (('informes', empresa.informes_suspendidos), ('remisiones', empresa.remisiones_suspendidas)) if v]
    if suspendido:
        messages.warning(request, f'Acceso suspendido para {empresa.nombre}: ' + ' y '.join(suspendido) + '. '
                         'Sus usuarios verán el aviso de suspensión al entrar.')
    else:
        messages.success(request, f'Acceso reactivado para {empresa.nombre}: sus usuarios ya pueden entrar al portal.')
    return redirect('detalle_constructora', pk=pk)


def _puede_ver_obra(user, obra):
    """Staff Geolab ve todo; el director, las obras de su empresa; los demás clientes, sus obras asignadas."""
    if user.es_geolab:
        return True
    perfil = getattr(user, 'perfil_cliente', None)
    if perfil is None:
        return False
    if perfil.rol == 'director':
        return obra.constructora_id == perfil.empresa_id
    return perfil.obras_asignadas.filter(pk=obra.pk).exists()


@login_required
def detalle_obra(request, pk):
    """NIVEL 3: Expediente de la obra (ficha, informes y remisiones recientes)."""
    obra = get_object_or_404(Obra.objects.select_related('constructora'), pk=pk)
    if not _puede_ver_obra(request.user, obra):
        return redirect('home')

    informes = obra.informes.order_by('-fecha_creacion')
    remisiones = (
        obra.remisiones.order_by('-fecha_creacion')
        .annotate(
            n_muestras=Count('muestras', distinct=True),
            ensayos_total=Count('hoja_trabajo__resultados', distinct=True),
            ensayos_hechos=Count('hoja_trabajo__resultados', distinct=True,
                                 filter=Q(hoja_trabajo__resultados__estado='completado')),
        )
    )
    ensayos = remisiones.aggregate(
        total=Count('hoja_trabajo__resultados', distinct=True),
        hechos=Count('hoja_trabajo__resultados', distinct=True,
                     filter=Q(hoja_trabajo__resultados__estado='completado')),
    )

    return render(request, 'core/detalle_obra.html', {
        'obra': obra,
        'informes_recientes': informes[:8],
        'total_informes': informes.count(),
        'ultimo_informe': informes.exclude(fecha_creacion__isnull=True)
                                  .values_list('fecha_creacion', flat=True).first(),
        'remisiones_recientes': remisiones[:6],
        'total_remisiones': obra.remisiones.count(),
        'ultima_remision': remisiones.values_list('fecha_creacion', flat=True).first(),
        'ensayos_total': ensayos['total'],
        'ensayos_hechos': ensayos['hechos'],
        'ensayos_pendientes': ensayos['total'] - ensayos['hechos'],
        'borrado': _resumen_borrado(request.user, obra=obra),
    })


def _resumen_borrado(user, obra=None, empresa=None):
    """Datos de la ventana "Eliminar" (solo superusuarios; None para los demás)."""
    if not user.is_superuser:
        return None
    from . import eliminacion
    return eliminacion.resumen_obra(obra) if obra is not None else eliminacion.resumen_constructora(empresa)



@login_required
def crear_constructora(request):
    """Creación de Empresa (Solo Staff Geolab)"""
    if not request.user.es_geolab:
        return redirect('home')

    if request.method == 'POST':
        form = ConstructoraForm(request.POST)
        if form.is_valid():
            empresa = form.save()
            messages.success(request, f'Empresa "{empresa.nombre}" creada correctamente.')
            return redirect('detalle_constructora', pk=empresa.pk)
    else:
        form = ConstructoraForm()

    return render(request, 'core/constructora_form.html', {
        'form': form,
        'titulo': 'Nueva Empresa',
        'btn_texto': 'Crear Empresa'
    })


@login_required
def editar_constructora(request, pk):
    """Edición de Empresa (Solo Staff Geolab)"""
    empresa = get_object_or_404(Constructora, pk=pk)
    
    if not request.user.es_geolab:
        return redirect('home') # Seguridad

    if request.method == 'POST':
        form = ConstructoraForm(request.POST, instance=empresa)
        if form.is_valid():
            form.save()
            messages.success(request, 'Datos de la empresa actualizados correctamente.')
            return redirect('detalle_constructora', pk=pk)
    else:
        form = ConstructoraForm(instance=empresa)

    return render(request, 'core/constructora_form.html', {
        'form': form,
        'titulo': f'Editar Empresa: {empresa.nombre}',
        'btn_texto': 'Guardar Cambios'
    })

@login_required
def crear_obra(request, pk):
    """Crear una obra dentro de una empresa (Solo Staff Geolab)."""
    empresa = get_object_or_404(Constructora, pk=pk)

    if not request.user.es_geolab:
        return redirect('home')

    if request.method == 'POST':
        form = ObraForm(request.POST, constructora=empresa)
        if form.is_valid():
            obra = form.save(commit=False)
            obra.constructora = empresa
            obra.fecha_creacion = timezone.now()
            obra.save()
            messages.success(request, f'Obra "{obra.nombre}" creada correctamente.')
            return redirect('detalle_constructora', pk=empresa.pk)
    else:
        form = ObraForm(constructora=empresa)

    return render(request, 'core/obra_form.html', {
        'form': form,
        'titulo': f'Nueva Obra · {empresa.nombre}',
        'btn_texto': 'Crear Obra'
    })


@login_required
def editar_obra(request, pk):
    """Edición de Obra (Solo Staff Geolab)"""
    obra = get_object_or_404(Obra, pk=pk)
    
    if not request.user.es_geolab:
        return redirect('home')

    if request.method == 'POST':
        form = ObraForm(request.POST, instance=obra)
        if form.is_valid():
            form.save()
            messages.success(request, 'Obra actualizada correctamente.')
            return redirect('detalle_obra', pk=pk)
    else:
        form = ObraForm(instance=obra)

    return render(request, 'core/obra_form.html', {
        'form': form,
        'titulo': f'Editar Obra: {obra.nombre}',
        'btn_texto': 'Actualizar Obra'
    })


@login_required
def lista_informes_obra(request, pk):
    """
    Lista completa de informes de una obra con paginación.
    Página separada para ver todos los documentos técnicos.
    """
    obra = get_object_or_404(Obra, pk=pk)
    if not _puede_ver_obra(request.user, obra):
        return redirect('home')

    # Obtener informes
    informes = Informe.objects.filter(obra=obra).order_by('-fecha_creacion')

    # Búsqueda por palabras, sin importar tildes ni separadores:
    # "INF 0340" encuentra "INF-0340-2026...", "compresión" encuentra "COMPRESION"
    query = (request.GET.get('q') or '').strip()
    for palabra in _palabras_busqueda(query):
        informes = informes.filter(titulo__icontains=palabra)

    # Filtro de fecha
    fecha_desde = request.GET.get('fecha_desde')
    fecha_hasta = request.GET.get('fecha_hasta')
    if fecha_desde:
        informes = informes.filter(fecha_creacion__date__gte=fecha_desde)
    if fecha_hasta:
        informes = informes.filter(fecha_creacion__date__lte=fecha_hasta)

    # Paginación (50 por página: las filas son compactas)
    paginator = Paginator(informes, 50)
    page_obj = paginator.get_page(request.GET.get('page'))
    paginas = paginator.get_elided_page_range(page_obj.number, on_each_side=1, on_ends=1)

    context = {
        'obra': obra,
        'page_obj': page_obj,
        'paginas': paginas,
        'query': query,
        'fecha_desde': fecha_desde,
        'fecha_hasta': fecha_hasta,
        'hay_filtros': bool(query or fecha_desde or fecha_hasta),
        'total_informes': obra.informes.count(),
        'ultimo_informe': obra.informes.exclude(fecha_creacion__isnull=True)
                              .order_by('-fecha_creacion').values_list('fecha_creacion', flat=True).first(),
        'puede_eliminar': request.user.is_superuser,
    }
    return render(request, 'core/lista_informes_obra.html', context)


def _palabras_busqueda(texto):
    """'INF 0340 compresión' -> ['INF', '0340', 'compresion'] (sin tildes; separadores fuera)."""
    import re
    import unicodedata
    plano = ''.join(c for c in unicodedata.normalize('NFKD', texto or '') if not unicodedata.combining(c))
    return [p for p in re.split(r'[\s_\-.]+', plano) if p]


@login_required
def eliminar_informes(request, pk):
    """
    Borra uno o varios informes de una obra (solo superusuarios, por POST).
    Deja cada borrado en InformeEliminado (bitácora) para que la sincronización
    con WordPress no los vuelva a traer, y borra el PDF del almacenamiento.
    """
    from django.db import transaction
    from django.utils.http import url_has_allowed_host_and_scheme
    from .models import InformeEliminado

    obra = get_object_or_404(Obra, pk=pk)
    volver = request.POST.get('next', '')
    if not url_has_allowed_host_and_scheme(volver, allowed_hosts={request.get_host()},
                                           require_https=request.is_secure()):
        volver = reverse('lista_informes_obra', args=[obra.pk])

    if request.method != 'POST':
        return redirect(volver)
    if not request.user.is_superuser:
        messages.error(request, 'Solo un superadministrador puede eliminar informes.')
        return redirect(volver)

    ids = [int(i) for i in request.POST.getlist('informes') if str(i).isdigit()]
    informes = list(obra.informes.filter(pk__in=ids))
    if not informes:
        messages.warning(request, 'No se eliminó nada: no se eligió ningún informe de esta obra.')
        return redirect(volver)

    archivos = [i.archivo.name for i in informes if i.archivo]
    with transaction.atomic():
        InformeEliminado.objects.bulk_create([
            InformeEliminado(
                titulo=i.titulo, obra_codigo=obra.codigo_obra, obra_nombre=obra.nombre,
                id_wp_original=i.id_wp_original, id_wp_adjunto=i.id_wp_adjunto,
                archivo=i.archivo.name if i.archivo else '',
                fecha_informe=i.fecha_creacion, eliminado_por=request.user,
            )
            for i in informes
        ])
        Informe.objects.filter(pk__in=[i.pk for i in informes]).delete()
        transaction.on_commit(lambda: _borrar_archivos(archivos))

    if len(informes) == 1:
        messages.success(request, f'Informe "{informes[0].titulo}" eliminado.')
    else:
        messages.success(request, f'{len(informes)} informes eliminados.')
    return redirect(volver)


def _confirmacion_coincide(request, codigo):
    """El borrado exige escribir el código de lo que se borra (sin importar mayúsculas ni espacios)."""
    limpio = lambda t: ''.join((t or '').split()).upper()
    return limpio(request.POST.get('confirmacion')) == limpio(codigo)


@login_required
def eliminar_obra(request, pk):
    """
    Borra una obra con todo lo suyo (solo superusuarios, por POST y escribiendo su código).
    No borra obras con facturación. Reglas y bitácora en core/eliminacion.py.
    """
    from . import eliminacion

    obra = get_object_or_404(Obra.objects.select_related('constructora'), pk=pk)
    if request.method != 'POST':
        return redirect('detalle_obra', pk=pk)
    if not request.user.is_superuser:
        messages.error(request, 'Solo un superadministrador puede eliminar obras.')
        return redirect('detalle_obra', pk=pk)
    if not _confirmacion_coincide(request, obra.codigo_obra):
        messages.error(request, f'No se eliminó nada: el código escrito no coincide con {obra.codigo_obra}.')
        return redirect('detalle_obra', pk=pk)

    empresa_pk, etiqueta = obra.constructora_id, f'{obra.codigo_obra} {obra.nombre}'
    try:
        eliminacion.eliminar_obra(obra, request.user)
    except eliminacion.NoSePuedeEliminar as e:
        messages.error(request, str(e))
        return redirect('detalle_obra', pk=pk)
    messages.success(request, f'Obra "{etiqueta}" eliminada.')
    return redirect('detalle_constructora', pk=empresa_pk)


@login_required
def eliminar_constructora(request, pk):
    """
    Borra una empresa con sus obras y las cuentas de sus clientes (solo superusuarios, por
    POST y escribiendo su código). No borra empresas con facturación.
    """
    from . import eliminacion

    empresa = get_object_or_404(Constructora, pk=pk)
    if request.method != 'POST':
        return redirect('detalle_constructora', pk=pk)
    if not request.user.is_superuser:
        messages.error(request, 'Solo un superadministrador puede eliminar empresas.')
        return redirect('detalle_constructora', pk=pk)
    if not _confirmacion_coincide(request, empresa.codigo):
        messages.error(request, f'No se eliminó nada: el código escrito no coincide con {empresa.codigo}.')
        return redirect('detalle_constructora', pk=pk)

    etiqueta = f'{empresa.codigo} {empresa.nombre}'
    try:
        cuentas = eliminacion.eliminar_constructora(empresa, request.user)
    except eliminacion.NoSePuedeEliminar as e:
        messages.error(request, str(e))
        return redirect('detalle_constructora', pk=pk)
    extra = f' También se borraron {cuentas} cuenta{"s" if cuentas != 1 else ""} de cliente.' if cuentas else ''
    messages.success(request, f'Empresa "{etiqueta}" eliminada.{extra}')
    return redirect('lista_constructoras')


def _borrar_archivos(nombres):
    """Borra los PDF del almacenamiento (S3 en producción). Un fallo no deshace el borrado."""
    import logging
    from django.core.files.storage import default_storage

    for nombre in nombres:
        try:
            default_storage.delete(nombre)
        except Exception:  # noqa: BLE001 - el registro ya quedó; solo se avisa en el log
            logging.getLogger(__name__).exception('No se pudo borrar el archivo %s', nombre)


def _guardar_informes(request, form, obra):
    """Crea un Informe por cada PDF del formulario (todos o ninguno) y deja el mensaje."""
    from django.db import transaction
    from .forms import titulo_desde_archivo

    repetidos = form.informes_repetidos(obra)
    fecha = form.fecha_creacion()
    with transaction.atomic():
        informes = [
            Informe.objects.create(
                titulo=titulo_desde_archivo(archivo.name), obra=obra,
                archivo=archivo, fecha_creacion=fecha,
            )
            for archivo in form.cleaned_data['archivos']
        ]
    if len(informes) == 1:
        messages.success(request, f'Informe "{informes[0].titulo}" cargado exitosamente en {obra.nombre}.')
    else:
        messages.success(request, f'{len(informes)} informes cargados exitosamente en {obra.nombre}.')
    if repetidos:
        messages.warning(
            request,
            f'Ya había informes con el mismo nombre en esta obra: {", ".join(repetidos)}. '
            'Se cargaron igual; revisa si alguno sobra.'
        )
    return informes


@login_required
def cargar_informe(request):
    """
    Vista para cargar nuevos informes técnicos.
    Solo accesible para Staff Geolab.
    """
    from .forms import InformeForm

    if not request.user.es_geolab:
        return redirect('home')

    if request.method == 'POST':
        form = InformeForm(request.POST, request.FILES)
        if form.is_valid():
            obra = form.cleaned_data['obra']
            _guardar_informes(request, form, obra)
            # Redirigir al detalle de la obra
            return redirect('detalle_obra', pk=obra.pk)
        obra_id = request.POST.get('obra')
    else:
        # Si viene de una obra específica, pre-seleccionar
        obra_id = request.GET.get('obra')
        form = InformeForm(initial={'obra': obra_id} if obra_id else {})

    # Obra ya elegida (enlace ?obra= o formulario devuelto con errores): la pantalla arranca con ella
    obra_inicial = None
    if obra_id and str(obra_id).isdigit():
        obra_inicial = Obra.objects.select_related('constructora').filter(pk=obra_id).first()

    # Empresas para el buscador: por sede y en orden natural de código, como el directorio
    constructoras = [
        {'id': c.pk, 'nombre': c.nombre, 'codigo': c.codigo or '', 'ciudad': c.ciudad or ''}
        for c in sorted(Constructora.objects.all(), key=lambda c: _orden_natural(c.codigo))
    ]

    context = {
        'form': form,
        'total_informes': Informe.objects.count(),
        'constructoras': constructoras,
        'obra_inicial': obra_inicial,
    }
    return render(request, 'core/cargar_informe.html', context)


@login_required
def cargar_informe_obra(request, pk):
    """
    Vista para cargar informe directamente a una obra específica.
    """
    from .forms import InformeForm

    if not request.user.es_geolab:
        return redirect('home')

    obra = get_object_or_404(Obra, pk=pk)

    if request.method == 'POST':
        form = InformeForm(request.POST, request.FILES, constructora=obra.constructora)
        if form.is_valid():
            _guardar_informes(request, form, obra)  # la obra de la URL manda
            return redirect('detalle_obra', pk=obra.pk)
    else:
        form = InformeForm(initial={'obra': obra.pk}, constructora=obra.constructora)

    informes = obra.informes.all()
    context = {
        'form': form,
        'obra': obra,
        'obra_inicial': obra,
        'total_informes_obra': informes.count(),
        'ultimo_informe': informes.exclude(fecha_creacion__isnull=True).order_by('-fecha_creacion')
                                  .values_list('fecha_creacion', flat=True).first(),
    }
    return render(request, 'core/cargar_informe.html', context)


@login_required
def titulos_informes_obra(request, pk):
    """Títulos de los informes que ya tiene la obra: la pantalla de carga marca los repetidos antes de subir."""
    if not request.user.es_geolab:
        return JsonResponse({'error': 'Sin permisos'}, status=403)
    obra = get_object_or_404(Obra, pk=pk)
    return JsonResponse({'titulos': list(obra.informes.values_list('titulo', flat=True))})
