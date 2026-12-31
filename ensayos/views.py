from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse, HttpResponse, Http404
from django.core.paginator import Paginator
from django.core.files.base import ContentFile
from django.db.models import Q, F, Value, ExpressionWrapper, DateField
from django.db.models.functions import Coalesce
from django.utils import timezone
from datetime import datetime, timedelta

from .models import HojaTrabajo, ResultadoMuestra, InformeEnsayo, ConsecutivoInforme
from .forms import ResultadoMuestraForm
from . import informes
from core.models import Obra


@login_required
def lista_hojas_trabajo(request):
    """
    Lista todas las hojas de trabajo (F-GT-05).
    Solo accesible por staff de Geolab.
    """
    if not request.user.es_geolab:
        messages.error(request, "No tienes permiso para acceder a esta sección.")
        return redirect('home')

    hojas = HojaTrabajo.objects.select_related(
        'remision',
        'remision__obra',
        'remision__obra__constructora',
        'realizado_por'
    ).prefetch_related('resultados')

    # Filtros
    estado = request.GET.get('estado', '')
    busqueda = request.GET.get('q', '')

    if estado:
        hojas = hojas.filter(estado=estado)

    if busqueda:
        hojas = hojas.filter(
            Q(remision__obra__nombre__icontains=busqueda) |
            Q(remision__obra__constructora__nombre__icontains=busqueda) |
            Q(numero_informe__icontains=busqueda)
        )

    # Ordenar por fecha de creación (más recientes primero)
    hojas = hojas.order_by('-fecha_creacion')

    # Paginación
    paginator = Paginator(hojas, 15)
    page = request.GET.get('page', 1)
    hojas_page = paginator.get_page(page)

    context = {
        'hojas': hojas_page,
        'estado_filtro': estado,
        'busqueda': busqueda,
        'estados': HojaTrabajo.ESTADOS,
    }
    return render(request, 'ensayos/lista_hojas_trabajo.html', context)


@login_required
def muestras_para_hoy(request):
    """
    Centro de control de ensayos: muestras con resultado pendiente según su fecha de falla
    (toma + edad), en cuatro grupos (vencidas, hoy, mañana, resto de la semana). Cada grupo
    trae su cola de obras; la pantalla muestra un grupo y una obra a la vez.
    """
    if not request.user.es_geolab:
        messages.error(request, "No tienes permiso para acceder a esta sección.")
        return redirect('home')

    hoy = timezone.localdate()
    SEMANA = 7

    pendientes = (ResultadoMuestra.objects.filter(estado='pendiente')
                  .exclude(muestra__fecha_toma__isnull=True).exclude(muestra__edad_ensayo_dias__isnull=True)
                  .select_related('muestra', 'hoja_trabajo__remision__obra__constructora'))

    grupos = {'vencidas': [], 'hoy': [], 'manana': [], 'semana': []}
    por_dia = {i: 0 for i in range(SEMANA + 1)}
    for r in pendientes:
        r.fecha_falla = r.muestra.fecha_toma + timedelta(days=r.muestra.edad_ensayo_dias)
        r.dias = (r.fecha_falla - hoy).days
        r.atraso = -r.dias
        r.obra = r.hoja_trabajo.remision.obra
        r.ot = r.hoja_trabajo.remision.orden_trabajo
        if r.dias < 0:
            grupos['vencidas'].append(r)
        elif r.dias == 0:
            grupos['hoy'].append(r)
        elif r.dias == 1:
            grupos['manana'].append(r)
        elif r.dias <= SEMANA:
            grupos['semana'].append(r)
        if 0 <= r.dias <= SEMANA:
            por_dia[r.dias] += 1

    def cola(lista, clave):
        """Obras del grupo, de la más cargada (o más atrasada) a la menos."""
        obras = {}
        for r in lista:
            g = obras.setdefault(r.obra.pk, {'obra': r.obra, 'muestras': [], 'id': f'{clave}-{r.obra.pk}'})
            g['muestras'].append(r)
        cola = list(obras.values())
        for g in cola:
            g['muestras'].sort(key=lambda r: (r.fecha_falla, r.ot or 0, r.muestra.numero_muestra))
            g['probetas'] = sum(r.muestra.cantidad or 0 for r in g['muestras'])
            g['atraso'] = max((r.atraso for r in g['muestras']), default=0)
            edades = sorted({r.muestra.edad_ensayo_dias for r in g['muestras']})
            g['edades'] = edades
        if clave == 'vencidas':
            cola.sort(key=lambda g: (-g['atraso'], g['obra'].codigo_obra or ''))
        else:
            cola.sort(key=lambda g: (-len(g['muestras']), g['obra'].codigo_obra or ''))
        return cola

    DEF = [
        ('vencidas', 'Vencidas', 'bi-exclamation-triangle-fill', 'sin resultado'),
        ('hoy', 'Hoy', 'bi-bullseye', 'por fallar'),
        ('manana', 'Mañana', 'bi-sunrise', (hoy + timedelta(days=1))),
        ('semana', 'Esta semana', 'bi-calendar-week', f'del {(hoy + timedelta(days=2)).day} al {(hoy + timedelta(days=SEMANA)).day}'),
    ]
    pico = max([len(v) for v in grupos.values()] + [1])
    tableros = []
    for clave, nombre, icono, sub in DEF:
        lista = grupos[clave]
        c = cola(lista, clave)
        tableros.append({
            'clave': clave, 'nombre': nombre, 'icono': icono, 'sub': sub,
            'n': len(lista), 'probetas': sum(r.muestra.cantidad or 0 for r in lista), 'n_obras': len(c),
            'cola': c, 'llenado': round(len(lista) * 100 / pico),
        })

    # Grupo que se abre primero: hoy si hay; si no, vencidas; si no, el primero con algo
    inicial = next((t['clave'] for t in tableros if t['clave'] == 'hoy' and t['n']), None) \
        or next((t['clave'] for t in tableros if t['n']), 'hoy')

    hechas_hoy = ResultadoMuestra.objects.filter(estado='completado', fecha_ensayo=hoy).count()
    n_hoy = len(grupos['hoy'])
    total_dia = hechas_hoy + n_hoy
    pico_dia = max(list(por_dia.values()) + [len(grupos['vencidas']), 1])
    agenda = [{'fecha': hoy + timedelta(days=i), 'n': por_dia[i], 'hoy': i == 0, 'manana': i == 1,
               'alto': round(por_dia[i] * 100 / pico_dia)} for i in range(SEMANA + 1)]

    context = {
        'fecha_hoy': hoy,
        'tableros': tableros,
        'inicial': inicial,
        'hechas_hoy': hechas_hoy,
        'total_dia': total_dia,
        'avance': round(hechas_hoy * 100 / total_dia) if total_dia else 0,
        'agenda': agenda,
        'n_vencidas': len(grupos['vencidas']),
        'alto_vencidas': round(len(grupos['vencidas']) * 100 / pico_dia),
    }
    return render(request, 'ensayos/muestras_para_hoy.html', context)


@login_required
def detalle_hoja_trabajo(request, pk):
    """
    Vista principal de la hoja de trabajo.
    Muestra todos los datos de la remisión y permite editar los resultados.
    """
    if not request.user.es_geolab:
        messages.error(request, "No tienes permiso para acceder a esta sección.")
        return redirect('home')

    hoja = get_object_or_404(
        HojaTrabajo.objects.select_related(
            'remision',
            'remision__obra',
            'remision__obra__constructora',
            'realizado_por'
        ),
        pk=pk
    )

    resultados = hoja.resultados.select_related('muestra').order_by(
        'muestra__numero_muestra',
        'muestra__edad_ensayo_dias'
    )

    # Agrupar resultados por número de muestra para mejor visualización
    resultados_agrupados = {}
    for resultado in resultados:
        num = resultado.muestra.numero_muestra
        if num not in resultados_agrupados:
            resultados_agrupados[num] = []
        resultados_agrupados[num].append(resultado)

    context = {
        'hoja': hoja,
        'resultados': resultados,
        'resultados_agrupados': resultados_agrupados,
        'fecha_hoy': timezone.localdate(),
    }
    return render(request, 'ensayos/detalle_hoja_trabajo.html', context)


@login_required
def editar_resultado(request, pk):
    """
    Editar un resultado individual.
    Usado con HTMX para actualizacion en tiempo real.
    Soporta actualizaciones parciales (solo los campos enviados).
    """
    if not request.user.es_geolab:
        return JsonResponse({'error': 'No autorizado'}, status=403)

    resultado = get_object_or_404(ResultadoMuestra, pk=pk)

    if request.method == 'POST':
        # Campos permitidos para actualizacion parcial
        campos_permitidos = [
            'diametro_d1', 'diametro_d2', 'diametro_d3',
            'longitud_l1', 'longitud_l2', 'longitud_l3',
            'peso_gramos', 'carga_maxima_kn', 'forma_falla',
            'fecha_ensayo', 'observaciones', 'estado',
            # Campos de vigas (flexión)
            'luz_entre_apoyos', 'distancia_falla_apoyo',
            'formula_flexion', 'tipo_especimen_viga',
        ]

        # Detectar si es actualizacion parcial (AJAX desde hoja de trabajo)
        campos_enviados = [k for k in request.POST.keys() if k in campos_permitidos]

        if campos_enviados:
            # Actualizacion parcial - solo actualizar campos enviados
            from decimal import Decimal, InvalidOperation

            for campo in campos_enviados:
                valor = request.POST.get(campo, '').strip()

                if campo in ['diametro_d1', 'diametro_d2', 'diametro_d3',
                             'longitud_l1', 'longitud_l2', 'longitud_l3',
                             'peso_gramos', 'carga_maxima_kn',
                             'luz_entre_apoyos', 'distancia_falla_apoyo']:
                    # Campos decimales
                    if valor:
                        try:
                            setattr(resultado, campo, Decimal(valor))
                        except (ValueError, InvalidOperation):
                            pass
                    else:
                        setattr(resultado, campo, None)

                elif campo in ['forma_falla', 'formula_flexion', 'tipo_especimen_viga']:
                    # Campos choice
                    setattr(resultado, campo, valor if valor else '')

                elif campo == 'fecha_ensayo':
                    # Campo fecha
                    if valor:
                        from datetime import datetime
                        try:
                            setattr(resultado, campo, datetime.strptime(valor, '%Y-%m-%d').date())
                        except ValueError:
                            pass
                    else:
                        setattr(resultado, campo, None)

                elif campo == 'observaciones':
                    setattr(resultado, campo, valor)

                elif campo == 'estado':
                    if valor in ['pendiente', 'completado', 'fallido']:
                        setattr(resultado, campo, valor)

            # Auto-completar si tiene todas las mediciones
            if resultado.tiene_mediciones_completas and resultado.estado == 'pendiente':
                resultado.estado = 'completado'
                if not resultado.fecha_ensayo:
                    resultado.fecha_ensayo = timezone.localdate()

            resultado.save()

            # Actualizar estado de la hoja
            resultado.hoja_trabajo.actualizar_estado()

            # Respuesta JSON para AJAX
            return JsonResponse({
                'success': True,
                'pk': resultado.pk,
                'estado': resultado.estado,
                'geometria': resultado.muestra.geometria,
                'diametro_real': str(resultado.diametro_real) if resultado.diametro_real else None,
                'longitud_real': str(resultado.longitud_real) if resultado.longitud_real else None,
                'area_mm2': str(resultado.area_mm2) if resultado.area_mm2 else None,
                'esfuerzo_mpa': str(resultado.esfuerzo_mpa) if resultado.esfuerzo_mpa else None,
                'porcentaje_desarrollo': str(resultado.porcentaje_desarrollo) if resultado.porcentaje_desarrollo else None,
                'cumple_resistencia': resultado.cumple_resistencia,
            })

        else:
            # Actualizacion completa via formulario
            form = ResultadoMuestraForm(request.POST, instance=resultado)
            if form.is_valid():
                resultado = form.save(commit=False)

                # Auto-completar si tiene todas las mediciones
                if resultado.tiene_mediciones_completas and resultado.estado == 'pendiente':
                    resultado.estado = 'completado'
                    if not resultado.fecha_ensayo:
                        resultado.fecha_ensayo = timezone.localdate()

                resultado.save()

                # Actualizar estado de la hoja
                resultado.hoja_trabajo.actualizar_estado()

                if request.headers.get('HX-Request'):
                    # Respuesta HTMX: renderizar solo la fila actualizada
                    return render(request, 'ensayos/partials/resultado_row.html', {
                        'resultado': resultado,
                        'fecha_hoy': timezone.localdate(),
                    })
                else:
                    messages.success(request, f"Resultado de muestra #{resultado.muestra.numero_muestra} actualizado.")
                    return redirect('detalle_hoja_trabajo', pk=resultado.hoja_trabajo.pk)
            else:
                if request.headers.get('HX-Request'):
                    return render(request, 'ensayos/partials/resultado_form.html', {
                        'form': form,
                        'resultado': resultado,
                    })
    else:
        form = ResultadoMuestraForm(instance=resultado)

    if request.headers.get('HX-Request'):
        return render(request, 'ensayos/partials/resultado_form.html', {
            'form': form,
            'resultado': resultado,
        })

    context = {
        'form': form,
        'resultado': resultado,
    }
    return render(request, 'ensayos/editar_resultado.html', context)


@login_required
def completar_resultado(request, pk):
    """
    Marcar un resultado como completado (vía HTMX).
    """
    if not request.user.es_geolab:
        return JsonResponse({'error': 'No autorizado'}, status=403)

    resultado = get_object_or_404(ResultadoMuestra, pk=pk)

    if request.method == 'POST':
        if resultado.tiene_mediciones_completas:
            resultado.marcar_completado()
            messages.success(request, f"Muestra #{resultado.muestra.numero_muestra} marcada como completada.")
        else:
            messages.error(request, "Faltan mediciones para completar esta muestra.")

    if request.headers.get('HX-Request'):
        return render(request, 'ensayos/partials/resultado_row.html', {
            'resultado': resultado,
            'fecha_hoy': timezone.localdate(),
        })

    return redirect('detalle_hoja_trabajo', pk=resultado.hoja_trabajo.pk)


@login_required
def hojas_trabajo_obra(request, obra_pk):
    """
    Lista las hojas de trabajo de una obra específica.
    """
    if not request.user.es_geolab:
        messages.error(request, "No tienes permiso para acceder a esta sección.")
        return redirect('home')

    obra = get_object_or_404(Obra, pk=obra_pk)

    hojas = HojaTrabajo.objects.filter(
        remision__obra=obra
    ).select_related(
        'remision',
        'realizado_por'
    ).prefetch_related('resultados').order_by('-fecha_creacion')

    context = {
        'obra': obra,
        'hojas': hojas,
    }
    return render(request, 'ensayos/hojas_trabajo_obra.html', context)


@login_required
def lista_obras_hojas_trabajo(request):
    """
    Lista de OBRAS con hoja de trabajo, agrupadas por constructora: cuántas muestras
    tiene cada una para hoy, vencidas y pendientes, y el avance. Filtros: búsqueda
    (?q=) y vista (?ver=hoy|vencidas|pendientes|terminadas).
    """
    if not request.user.es_geolab:
        messages.error(request, "No tienes permiso para acceder a esta sección.")
        return redirect('home')

    from core.views import _orden_natural, _palabras_busqueda

    hoy = timezone.localdate()
    busqueda = (request.GET.get('q') or '').strip()
    ver = request.GET.get('ver', '')

    obras = Obra.objects.filter(remisiones__hoja_trabajo__isnull=False).distinct().select_related('constructora')
    for palabra in _palabras_busqueda(busqueda):
        obras = obras.filter(Q(nombre__icontains=palabra) | Q(codigo_obra__icontains=palabra)
                             | Q(constructora__nombre__icontains=palabra) | Q(constructora__codigo__icontains=palabra))
    obras = list(obras)

    # Una sola consulta para las cifras de todas las obras (antes eran ~4 por obra)
    cifras = {o.pk: {'total': 0, 'completadas': 0, 'hoy': 0, 'vencidas': 0, 'proxima': None} for o in obras}
    filas = ResultadoMuestra.objects.filter(hoja_trabajo__remision__obra__in=obras).values_list(
        'hoja_trabajo__remision__obra_id', 'estado', 'muestra__fecha_toma', 'muestra__edad_ensayo_dias')
    for obra_id, estado, fecha_toma, edad in filas:
        c = cifras[obra_id]
        c['total'] += 1
        if estado == 'completado':
            c['completadas'] += 1
        elif fecha_toma and edad:
            falla = fecha_toma + timedelta(days=edad)
            if falla == hoy:
                c['hoy'] += 1
            elif falla < hoy:
                c['vencidas'] += 1
            elif c['proxima'] is None or falla < c['proxima']:
                c['proxima'] = falla

    items = []
    for obra in obras:
        c = cifras[obra.pk]
        pendientes = c['total'] - c['completadas']
        items.append({
            'obra': obra, 'total_muestras': c['total'], 'completadas': c['completadas'], 'pendientes': pendientes,
            'muestras_hoy': c['hoy'], 'muestras_vencidas': c['vencidas'], 'proxima': c['proxima'],
            'progreso': int(c['completadas'] / c['total'] * 100) if c['total'] else 0,
        })

    vistas = [
        ('', 'Todas', lambda i: True),
        ('hoy', 'Fallan hoy', lambda i: i['muestras_hoy']),
        ('vencidas', 'Con vencidas', lambda i: i['muestras_vencidas']),
        ('pendientes', 'Con pendientes', lambda i: i['pendientes']),
        ('terminadas', 'Terminadas', lambda i: i['total_muestras'] and not i['pendientes']),
    ]
    if ver not in {clave for clave, _, _ in vistas}:
        ver = ''
    pestanas = [{'clave': clave, 'nombre': nombre, 'n': sum(1 for i in items if cumple(i))}
                for clave, nombre, cumple in vistas]
    total_hoy = sum(i['muestras_hoy'] for i in items)
    total_vencidas = sum(i['muestras_vencidas'] for i in items)
    total_obras = len(items)

    cumple = next(c for clave, _, c in vistas if clave == ver)
    items = [i for i in items if cumple(i)]
    # Agrupadas por constructora; dentro, por código en orden natural (BUC53-2 antes que BUC53-10)
    items.sort(key=lambda i: ((i['obra'].constructora.nombre or '').lower(), i['obra'].constructora_id,
                              _orden_natural(i['obra'].codigo_obra)))

    obras_page = Paginator(items, 50).get_page(request.GET.get('page', 1))

    context = {
        'obras': obras_page,
        'fecha_hoy': hoy,
        'busqueda': busqueda,
        'ver': ver,
        'pestanas': pestanas,
        'total_hoy': total_hoy,
        'total_vencidas': total_vencidas,
        'total_obras': total_obras,
    }
    return render(request, 'ensayos/lista_obras_hojas_trabajo.html', context)

@login_required
def hoja_trabajo_obra(request, obra_pk):
    """
    Hoja de trabajo de UNA OBRA especifica.
    Muestra TODAS las muestras de TODAS las remisiones de esa obra.
    """
    if not request.user.es_geolab:
        messages.error(request, "No tienes permiso para acceder a esta sección.")
        return redirect('home')

    obra = get_object_or_404(Obra.objects.select_related('constructora'), pk=obra_pk)
    hoy = timezone.localdate()

    # Obtener TODOS los resultados de esta obra
    resultados = ResultadoMuestra.objects.filter(
        hoja_trabajo__remision__obra=obra
    ).select_related(
        'hoja_trabajo',
        'hoja_trabajo__remision',
        'muestra'
    ).order_by(
        'muestra__numero_muestra',
        'muestra__edad_ensayo_dias'
    )

    # Preparar datos con informacion de fecha de falla
    resultados_con_info = []
    conteo_hoy = 0
    conteo_vencidas = 0
    conteo_completadas = 0

    for resultado in resultados:
        fecha_falla = resultado.fecha_falla_programada
        es_hoy = False
        esta_vencida = False
        dias_restantes = None

        if resultado.estado == 'completado':
            conteo_completadas += 1
        elif fecha_falla:
            dias_restantes = (fecha_falla - hoy).days
            if dias_restantes == 0:
                es_hoy = True
                conteo_hoy += 1
            elif dias_restantes < 0:
                esta_vencida = True
                conteo_vencidas += 1

        resultados_con_info.append({
            'resultado': resultado,
            'muestra': resultado.muestra,  # Pasar muestra explicitamente
            'geometria': resultado.muestra.geometria,
            'dimension': resultado.muestra.dimension_especimen,
            'fecha_falla': fecha_falla,
            'es_hoy': es_hoy,
            'esta_vencida': esta_vencida,
            'dias_restantes': dias_restantes,
        })

    # Estadisticas
    total_muestras = len(resultados_con_info)
    progreso = int((conteo_completadas / total_muestras) * 100) if total_muestras > 0 else 0

    # Detectar si hay vigas en esta obra
    tiene_vigas = any(r['geometria'] == 'prisma' for r in resultados_con_info)

    context = {
        'obra': obra,
        'resultados': resultados_con_info,
        'tiene_vigas': tiene_vigas,
        'fecha_hoy': hoy,
        'conteo_hoy': conteo_hoy,
        'conteo_vencidas': conteo_vencidas,
        'conteo_completadas': conteo_completadas,
        'total_muestras': total_muestras,
        'progreso': progreso,
    }
    return render(request, 'ensayos/hoja_trabajo_obra.html', context)


@login_required
def toggle_seleccion(request, pk):
    """
    Alternar selección de una muestra (vía HTMX).
    """
    if not request.user.es_geolab:
        return JsonResponse({'error': 'No autorizado'}, status=403)

    resultado = get_object_or_404(ResultadoMuestra, pk=pk)

    if request.method == 'POST':
        resultado.seleccionado = not resultado.seleccionado
        resultado.save(update_fields=['seleccionado'])

        if request.headers.get('HX-Request'):
            return JsonResponse({
                'seleccionado': resultado.seleccionado,
                'pk': resultado.pk
            })

    return JsonResponse({'seleccionado': resultado.seleccionado})


@login_required
def seleccionar_muestras_hoy(request):
    """
    Seleccionar automáticamente todas las muestras que deben fallarse hoy.
    """
    if not request.user.es_geolab:
        return JsonResponse({'error': 'No autorizado'}, status=403)

    if request.method == 'POST':
        hoy = timezone.localdate()

        # Obtener todas las muestras pendientes
        resultados = ResultadoMuestra.objects.filter(
            estado='pendiente'
        ).select_related('muestra')

        seleccionados = 0
        for resultado in resultados:
            fecha_falla = resultado.fecha_falla_programada
            if fecha_falla and (fecha_falla == hoy or fecha_falla < hoy):
                resultado.seleccionado = True
                resultado.save(update_fields=['seleccionado'])
                seleccionados += 1

        return JsonResponse({
            'success': True,
            'seleccionados': seleccionados,
            'mensaje': f'{seleccionados} muestras seleccionadas para hoy'
        })

    return JsonResponse({'error': 'Método no permitido'}, status=405)


@login_required
def deseleccionar_todas(request):
    """
    Deseleccionar todas las muestras.
    """
    if not request.user.es_geolab:
        return JsonResponse({'error': 'No autorizado'}, status=403)

    if request.method == 'POST':
        ResultadoMuestra.objects.filter(seleccionado=True).update(seleccionado=False)
        return JsonResponse({
            'success': True,
            'mensaje': 'Todas las muestras deseleccionadas'
        })

    return JsonResponse({'error': 'Método no permitido'}, status=405)


@login_required
def dashboard_tecnico(request):
    """
    Dashboard para Técnicos de Laboratorio.
    Muestra las muestras del día y vencidas, agrupadas por obra.
    Vista simplificada con solo los campos que el técnico necesita llenar.
    """
    # Verificar que sea técnico de laboratorio o staff
    if not request.user.es_geolab:
        messages.error(request, "No tienes permiso para acceder a esta sección.")
        return redirect('home')

    hoy = timezone.localdate()

    # Obtener todos los resultados pendientes
    resultados_pendientes = ResultadoMuestra.objects.filter(
        estado='pendiente'
    ).select_related(
        'hoja_trabajo',
        'hoja_trabajo__remision',
        'hoja_trabajo__remision__obra',
        'hoja_trabajo__remision__obra__constructora',
        'muestra'
    )

    # Agrupar por obra, filtrando solo muestras de hoy y vencidas
    obras_con_muestras = {}
    total_hoy = 0
    total_vencidas = 0

    for resultado in resultados_pendientes:
        fecha_falla = resultado.fecha_falla_programada
        if fecha_falla:
            es_hoy = fecha_falla == hoy
            esta_vencida = fecha_falla < hoy

            if es_hoy or esta_vencida:
                obra = resultado.hoja_trabajo.remision.obra

                if obra.pk not in obras_con_muestras:
                    obras_con_muestras[obra.pk] = {
                        'obra': obra,
                        'muestras_hoy': [],
                        'muestras_vencidas': [],
                    }

                muestra_info = {
                    'resultado': resultado,
                    'muestra': resultado.muestra,
                    'geometria': resultado.muestra.geometria,
                    'fecha_falla': fecha_falla,
                    'dias_vencida': (hoy - fecha_falla).days if esta_vencida else 0,
                }

                if es_hoy:
                    obras_con_muestras[obra.pk]['muestras_hoy'].append(muestra_info)
                    total_hoy += 1
                else:
                    obras_con_muestras[obra.pk]['muestras_vencidas'].append(muestra_info)
                    total_vencidas += 1

    # Convertir a lista y ordenar por cantidad de muestras urgentes
    obras_lista = sorted(
        obras_con_muestras.values(),
        key=lambda x: len(x['muestras_vencidas']) + len(x['muestras_hoy']),
        reverse=True
    )

    context = {
        'obras': obras_lista,
        'fecha_hoy': hoy,
        'total_hoy': total_hoy,
        'total_vencidas': total_vencidas,
        'total_pendientes': total_hoy + total_vencidas,
    }
    return render(request, 'ensayos/dashboard_tecnico.html', context)


# ══════════════════════════════════════════════════════════════════════════════
# GENERACIÓN DE INFORMES (F-AI-1-01 — Compresión de cilindros de concreto)
# ══════════════════════════════════════════════════════════════════════════════

@login_required
def generar_informe_compresion(request, obra_pk):
    """
    Genera el informe de compresión de cilindros de una obra, agrupando por
    fecha de falla. Rellena la plantilla Excel de la ciudad y, si hay LibreOffice,
    también el PDF. Reutiliza el mismo N° de informe al re-generar la misma fecha.
    """
    if not request.user.es_geolab:
        messages.error(request, "No tienes permiso para acceder a esta sección.")
        return redirect('home')

    obra = get_object_or_404(Obra, pk=obra_pk)

    # Fecha de falla objetivo (default: hoy, hora Colombia)
    fecha_str = request.POST.get('fecha_falla') or request.GET.get('fecha_falla')
    fecha = timezone.localdate()
    if fecha_str:
        try:
            fecha = datetime.strptime(fecha_str, '%Y-%m-%d').date()
        except ValueError:
            pass

    # Cilindros completados de la obra cuya fecha de falla coincide
    qs = ResultadoMuestra.objects.select_related('muestra', 'hoja_trabajo').filter(
        hoja_trabajo__remision__obra=obra,
        estado='completado',
        muestra__geometria='cilindro',
    )
    especimenes = [r for r in qs if r.fecha_falla_programada == fecha]
    especimenes.sort(key=lambda r: (r.muestra.numero_muestra, r.muestra.edad_ensayo_dias))

    if not especimenes:
        messages.warning(
            request,
            f"No hay cilindros completados con fecha de falla {fecha:%Y-%m-%d} en esta obra."
        )
        return redirect('hoja_trabajo_obra', obra_pk=obra.pk)

    # Reusar/crear el informe (consecutivo estable por obra+tipo+fecha de falla)
    informe, _creado = InformeEnsayo.objects.get_or_create(
        obra=obra, tipo='compresion_cilindros', fecha_falla=fecha,
        defaults={
            'numero_informe': ConsecutivoInforme.siguiente(fecha.year),
            'ciudad': obra.constructora.ciudad or '',
            'generado_por': request.user,
        },
    )

    cabecera = {
        'cliente': obra.constructora.nombre,
        'obra': f"{obra.codigo_obra} — {obra.nombre}",
        'fecha_informe': timezone.localdate(),
        'numero_informe': informe.numero_informe,
    }
    salida = informes.generar_archivos(
        informe.ciudad or obra.constructora.ciudad, especimenes, cabecera
    )

    base = informe.numero_informe.replace('/', '-')
    ext = 'zip' if salida['xlsx_es_zip'] else 'xlsx'
    informe.archivo_xlsx.save(f"{base}.{ext}", ContentFile(salida['xlsx']), save=False)
    if salida['pdf']:
        informe.archivo_pdf.save(f"{base}.pdf", ContentFile(salida['pdf']), save=False)
    informe.save()

    # Marcar los resultados incluidos en este informe
    ResultadoMuestra.objects.filter(pk__in=[r.pk for r in especimenes]).update(
        informe_ensayo=informe
    )

    if salida['pdf'] is None:
        messages.warning(
            request,
            "Informe generado en Excel. El PDF no se pudo crear "
            "(LibreOffice no disponible en el servidor)."
        )
    else:
        messages.success(
            request,
            f"Informe {informe.numero_informe} generado con {len(especimenes)} especímenes."
        )
    return redirect('detalle_informe_ensayo', pk=informe.pk)


@login_required
def detalle_informe_ensayo(request, pk):
    """Página del informe generado, con descargas y lista de especímenes."""
    if not request.user.es_geolab:
        return redirect('home')
    informe = get_object_or_404(InformeEnsayo, pk=pk)
    return render(request, 'ensayos/detalle_informe_ensayo.html', {
        'informe': informe,
        'resultados': informe.resultados.select_related('muestra').all(),
    })


def _descargar_archivo(filefield, content_type, inline=False):
    if not filefield:
        raise Http404("Archivo no disponible.")
    nombre = filefield.name.split('/')[-1]
    with filefield.open('rb') as f:
        datos = f.read()
    disp = 'inline' if inline else 'attachment'
    resp = HttpResponse(datos, content_type=content_type)
    resp['Content-Disposition'] = f'{disp}; filename="{nombre}"'
    return resp


@login_required
def descargar_informe_xlsx(request, pk):
    if not request.user.es_geolab:
        return redirect('home')
    informe = get_object_or_404(InformeEnsayo, pk=pk)
    es_zip = informe.archivo_xlsx and informe.archivo_xlsx.name.endswith('.zip')
    ctype = 'application/zip' if es_zip else (
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    return _descargar_archivo(informe.archivo_xlsx, ctype)


@login_required
def descargar_informe_pdf(request, pk):
    if not request.user.es_geolab:
        return redirect('home')
    informe = get_object_or_404(InformeEnsayo, pk=pk)
    return _descargar_archivo(informe.archivo_pdf, 'application/pdf', inline=True)
