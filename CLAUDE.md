# CLAUDE.md - Guía del Proyecto Geolab Master

## Quick Start

```bash
source venv/bin/activate        # Linux/Mac (o venv\Scripts\activate en Windows)
pip install -r requirements.txt # Solo primera vez
python manage.py migrate
python manage.py runserver      # http://127.0.0.1:8000/
```

## Descripción General

Portal de Gestión de Informes Técnicos para **Geolab S.A.S** (laboratorio de suelos y materiales de construcción).

**Stack:** Django 6.0, PostgreSQL, Bootstrap 5.3, HTMX, AWS S3 (prod)

**Funcionalidades:**
- Gestión de empresas constructoras y obras
- Almacenamiento y distribución de informes técnicos (PDFs)
- Remisiones de muestras digitales (F-GC-05)
- Hojas de trabajo de ensayos (F-GT-05) con macros multi-geometría
- Sistema de calidad (SGC) con explorador de archivos
- Facturación completa con precios por obra
- Control de acceso multi-rol

## Estructura del Proyecto

```
geolab_master/
├── config/             # Settings, URLs raíz
├── core/               # Obras, Informes, Dashboards
├── users/              # UsuarioBase, Constructora, ClienteExterno, FuncionarioGeolab
├── solicitudes/        # RemisionMuestras, Muestra, Notificacion
├── ensayos/            # HojaTrabajo, ResultadoMuestra, geometry.py, macros.py
├── calidad/            # AreaCalidad, Carpeta, Documento, AccesoAreaUsuario
├── facturacion/        # CategoriaServicio, TipoServicio, PrecioServicio, Factura
├── templates/          # Templates organizados por app
│   ├── base.html       # Layout principal (bloques: sidebar, panel_title, content, extra_css/js)
│   ├── base_tecnico.html      # Shell standalone del técnico
│   ├── base_facturacion.html  # Shell del módulo Facturación (extiende base.html)
│   └── includes/       # Sidebars: staff, tecnico, remitente, client, facturacion
├── static/img/         # Logo
├── media/informes/     # PDFs subidos
└── requirements.txt
```

## Modelos de Datos

### users
- **UsuarioBase**: Custom User (AbstractUser) con `es_geolab`, `es_cliente`
- **Constructora**: Empresas clientes (nombre, codigo, nit, ciudad). `ciudad` es texto libre pero `save()` lo normaliza con `users/ciudades.py` (`normalizar_ciudad`: canónicas `Bucaramanga`/`Bogotá`/`Ibagué` sin importar mayúsculas ni tildes; otras quedan con mayúscula inicial). `Constructora.CIUDADES` es la fuente única de ciudad → prefijo de código. Migración `users.0006` unificó los datos viejos. Ojo: `bulk_create`/`update` saltan `save()`.
- **FuncionarioGeolab**: Perfil empleados (area: admin/lab/recepcion/tecnico)
- **ClienteExterno**: Perfil clientes (empresa FK, rol: director/residente/remitente)

### core
- **Obra**: Proyectos (nombre, codigo_obra, constructora FK, residentes_asignados M2M, id_wp_original, direccion/telefono/contacto/celular opcionales). Convención de código: `PREFIJO_CIUDAD + nº empresa - nº obra` (`BUC46-9`, `IBA8-1`); clientes varios `BUC0-12-1`. `Constructora.codigo` = `BUC46` / `IBA8`; clientes varios `BUC0-12` (+ sufijo `B`, `C` si el mismo 0-N tiene otra razón social).
- **Informe**: PDFs técnicos (titulo, obra FK, archivo FileField). Identidad WP = (`id_wp_original`, `id_wp_adjunto`): un post de WordPress con galería trae varios PDF y cada uno es un Informe. Única por ese par (`informe_wp_unico`).
- **InformeEliminado**: bitácora de informes borrados desde `/obras/<pk>/informes/` (solo `is_superuser`, POST a `eliminar_informes`; guarda título, obra, id WP, quién y cuándo, y borra el PDF del storage al confirmar la transacción). `sincronizar_wordpress` NO vuelve a traer un `id_wp_original` que esté aquí. Solo lectura en el admin.
- **ObraEliminada / ConstructoraEliminada**: bitácora del borrado de obras y empresas desde el portal (menú "⋯" del expediente de la obra y del perfil de la empresa; solo `is_superuser`, POST a `eliminar_obra` / `eliminar_constructora` escribiendo el código). Lógica en `core/eliminacion.py`: con facturación (registros o facturas, FKs PROTECT) NO se borra; lo demás va en cascada (informes y PDF, remisiones, ensayos, precios) y con la empresa se borran las cuentas de sus clientes (nunca superusuarios ni personal Geolab). Un PDF que todavía usa otro informe no se borra del storage; más de 50 archivos se borran en segundo plano. `sincronizar_wordpress` NO vuelve a traer un proyecto cuyo id esté en `ObraEliminada` (borrar la fila en el admin lo deja volver). Migración `core.0005`. Pruebas: `core.tests.EliminarObraYEmpresaTests`.
- Directorio (`lista_constructoras.html`, pestañas por sede + punto de actividad), detalle de empresa (`detalle_constructora.html`, obras en orden natural `_orden_natural` + usuarios del portal), expediente (`detalle_obra.html`) y lista de informes comparten el esquema visual "registro" (`includes/_registro_estilos.html`, todo bajo `.inf`: filas compactas, números INF/OT como etiqueta mono). Conteos por empresa con subconsultas (`_con_actividad`; los Count con joins cruzados multiplicaban). Acceso a obra e informes con `_puede_ver_obra` (staff todo; director su empresa; demás clientes solo obras asignadas).
- Portal del cliente (residente/director): `dashboard_client` → `home_client.html` con el mismo esquema "registro" (banda con datos, obras con punto de actividad, informes recientes por mes). La lista de informes del cliente es la MISMA del staff (`lista_informes_obra`, migas y botón de volver según `es_geolab`); `/mis-obras/<pk>/informes/` redirige ahí. Sidebar: `sidebar_client.html` (empresa, Inicio, obras con código).
- Lista de informes de la obra (`lista_informes_obra.html`): 50 por página, agrupada por mes; el filtro `informes_tags.partes_informe` separa el número (`INF 0340-2026`) del tipo de ensayo a partir del título. Búsqueda por palabras sin tildes (`_palabras_busqueda`). Mensajes de Django: `includes/_mensajes.html` (base.html NO los muestra; incluirlo en cada pantalla que reciba un redirect con mensaje). Excepción: en Facturación los muestra `base_facturacion.html` (bloque `avisos` de base.html → `facturacion/_fx.html`, avisos flotantes) en TODAS sus pantallas; ahí no incluir `_mensajes.html`.

### solicitudes
- **RemisionMuestras**: Formato F-GC-05 (obra FK, orden_trabajo, estado, firmante_*, cadena custodia)
- **Muestra**: Detalle de cada muestra en la remisión
  - `dimension_especimen`: **obligatoria para enviar la remisión** (`MuestraForm`: requerida y coherente con el tipo, acero ↔ diámetros de acero; el modelo sigue con `blank=True` por los datos viejos). Sin atributo HTML `required` (en celular la tabla queda oculta tras las tarjetas): la pantalla valida con JS en los 2 forms de remisión. Select predefinido. Concreto: 3_pulg, 4_pulg, 6_pulg, 50_mm, 15x15_cm. Acero (varilla/malla): 1_4_pulg, 3_8_pulg, 1_2_pulg, 5_8_pulg, 3_4_pulg, 7_8_pulg, 1_pulg, 1_1_4_pulg. El front muestra el subconjunto según el tipo (JS en los 2 forms de remisión).
  - `geometria`: Campo auto-calculado (cilindro/cubo/prisma/acero) derivado de dimension_especimen
  - `tipo_muestra`: concreto, grouting, mortero, muretes, bloques, vigas, varilla, malla_elec
  - `TIPOS_SIN_HOJA = ('varilla', 'malla_elec')`: estos tipos (acero) se almacenan en la remisión pero NO generan HojaTrabajo/ResultadoMuestra (ver `crear_hoja_trabajo_y_resultados`). En remisión mixta, solo el concreto va a la hoja.
  - `numero_muestra`, `cantidad`, `localizacion`, `fecha_toma`, `edad_ensayo_dias`, `fc_resistencia`
  - Campos legacy: `diametro_longitud`, `unidad_diametro` (datos antiguos, no se usan en formularios nuevos)
- **Notificacion**: Sistema de alertas (tipo, titulo, mensaje, destinatario, leida)

### ensayos
- **HojaTrabajo**: Formato F-GT-05 (remision 1:1, estado, progreso, realizado_por)
- **ResultadoMuestra**: Mediciones y resultados por muestra
  - Mediciones comunes: `diametro_d1/d2/d3`, `longitud_l1/l2/l3`, `peso_gramos`, `carga_maxima_kn`, `forma_falla`
  - Campos de vigas (solo geometría prisma): `luz_entre_apoyos`, `distancia_falla_apoyo`, `formula_flexion` (A/B), `tipo_especimen_viga` (F/C)
  - Properties calculadas vía macros: `diametro_real`, `area_mm2`, `esfuerzo_mpa`, `porcentaje_desarrollo`

- Lista de hojas de trabajo (`lista_obras_hojas_trabajo` → `ensayos/lista_obras_hojas_trabajo.html`): esquema "registro" (`.inf`), UNA tabla con la constructora como fila de grupo y sus obras en orden natural; columnas Hoy / Vencidas / Pendientes / Próxima falla / Avance. Pestañas `?ver=hoy|vencidas|pendientes|terminadas` y búsqueda `?q=`. Las cifras de todas las obras salen de una sola consulta. Hoja de la obra (`hoja_trabajo_obra.html`): encabezado fijo (la tabla se desplaza dentro de su marco), "Seleccionar HOY" / "HOY + Vencidas" filtran la tabla ("Ver todas" lo quita) y la fecha del informe también filtra y dice cuántas están completadas.

### calidad
- **AreaCalidad**: Las 8 áreas del SGC
- **Carpeta**: Carpetas recursivas dentro de un área
- **Documento**: Archivos subidos a una carpeta
- **AccesoAreaUsuario**: Permisos lectura/edición por área por usuario (staff)
- **AccesoCarpetaUsuario**: Permisos POR CARPETA de los Usuarios de Calidad (`puede_ver/puede_cargar/puede_eliminar`; cargar/eliminar implican ver). Sin fila = carpeta bloqueada. Sin herencia en BD: la matriz marca subcarpetas en cascada vía JS, pero lo que vale es lo guardado. Los ancestros de una carpeta permitida son "de paso" (navegables, sin documentos ni acciones) — lógica en `calidad/permisos.py`

### facturacion
- **CategoriaServicio**: Categorías (ej: CONCRETOS, SUELOS, TRANSPORTE). Tiene `ciudad`: **el catálogo es por sede** (el mismo código es otro servicio en otra ciudad, p. ej. `1-8`). Único por (ciudad, codigo).
- **TipoServicio**: Servicios específicos con norma técnica. `ciudad` se copia de la categoría en `save()`; único por (ciudad, codigo) y (ciudad, nombre). Los formularios reciben `ciudad=` y validan la unicidad por ciudad (las UniqueConstraint no se validan solas en ModelForm porque `ciudad` no está en el form).
- Ambos tienen `clave_orden` (calculada en `save()` desde `codigo` vía `facturacion/orden.py`): orden natural 1, 2, … 8A, 8V, 9, 10, 11A… y `1-2` antes de `1-10`. `Meta.ordering` la usa; en `order_by()` usar `clave_orden`/`categoria__clave_orden`, nunca `codigo`.
- **PrecioServicio**: Precio personalizado por obra
- **Impuesto**: Configuración IVA
- **RegistroServicio**: Servicio realizado con precio congelado (price freezing). Se crean por JSON desde `crear_registro`, **todos o ninguno**, con `envio_id` (UUID de la pantalla): un reintento con el mismo id no duplica. Editar NO re-congela el precio salvo que cambie la obra o el servicio (y sin precio, no guarda).
- **Factura**: Generada por periodo, con PDF vía WeasyPrint. `finalizar_factura` factura **exactamente los `registro_ids` de la vista previa** con `select_for_update`: si cambiaron, avisa y no crea nada; un doble envío redirige a la factura ya creada. Estados PENDIENTE → PAGADA (y `marcar_factura_pendiente` para deshacer) → ANULADA; una PAGADA no se anula. Al cambiar de estado se regenera el PDF. IVA = impuesto `IVA` activo más antiguo (`_porcentaje_iva`); sin IVA la vista previa avisa. Base del IVA: servicios normales siempre, transporte (categoría `7`) solo los marcados; cálculo único en `_montos_factura`. La factura guarda `iva_porcentaje` y cada registro `lleva_iva` (migración `0006`; en facturas viejas quedan en None y `_iva_guardado` deduce % y viajes a partir del monto). **Corregir IVA del transporte** (`editar_iva_factura`, `/facturacion/factura/<pk>/iva/`, sección repositorio, ícono de camión): solo PENDIENTE, mismo número, recalcula con el % de la factura (no el de hoy), guarda `modificada_en/por` y regenera el PDF. **Editar factura completa** (`editar_factura`, `/facturacion/factura/<pk>/editar/`, ícono de lápiz): SOLO `is_superuser` (la vista lo exige aunque esté en `VISTAS`); PENDIENTE o PAGADA (con aviso), nunca ANULADA. Cambia fecha de emisión y periodo; fecha, informe, cantidad y precio de cada servicio; IVA del transporte; quita servicios (vuelven a pendientes, no se borran) y agrega pendientes de la misma obra. Todo o nada (`_leer_edicion_factura` valida antes de escribir), conserva el número y el % de IVA de la factura. El IVA se redondea medio centavo hacia arriba (`ROUND_HALF_UP`), igual que el `Math.round` de las pantallas. **PDF agrupado** (`_agrupar_para_pdf`): una fila por servicio + precio unitario (mismo código con dos precios = dos filas), cantidad y subtotal sumados y la lista de informes por fecha sin repetir; un informe que no es número (REMISION 32, vacío) lleva la fecha. Laboratorio y transporte en secciones aparte; viajes con y sin IVA en filas separadas solo si la factura tiene `lleva_iva` en todos.
- Diseño: `templates/facturacion/_fx.html` es el sistema visual del módulo (clases `.fx-*`: encabezado, paneles, campos, `fx-tabla`, estados `fx-estado pendiente/ok/anulada`, `fx-icono`, `fx-lista`/`fx-fila`, `fx-aviso`) y los avisos flotantes. Dinero con `{% load fx %}{{ valor|pesos }}` → `$ 18.500` / `$ 6.750,50` (`facturacion/formato.py`, la misma lógica que la lista de precios). Lista de precios de la obra: cada fila guarda sola (`guardar_precio_obra`, JSON `{precio, anterior}`; 409 si otra persona lo cambió).
- Integridad: `base.html` bloquea los botones de todo formulario POST tras enviarlo (`data-reenvio` lo exime). `staff_required` responde JSON (401/403, `sesion: true`) a peticiones AJAX. `ConstructoraForm` no deja cambiar la ciudad de una empresa con facturas/registros; el catálogo no deja mover servicios entre transporte (código 7) y otras categorías si ya tienen registros. `seed_facturacion` solo corre con `DEBUG=True`. Fechas por defecto con `timezone.localdate`.

**Usuarios de Facturación (permisos por ciudad y sección):** un superusuario los crea en `/facturacion/usuarios/`
(`views_usuarios.py`, solo `is_superuser`; usuario + `FuncionarioGeolab(area='facturacion')` + `AccesoFacturacion`
en una transacción). `AccesoFacturacion` guarda `ciudades` y `secciones` (JSON). Las secciones y qué vistas abre cada
una están en `facturacion/permisos.py`: `SECCIONES` (panel, registrar, generar, historico, repositorio, precios,
catalogo, impuestos) y `VISTAS` (url_name → secciones que la abren; las APIs compartidas las abre cualquiera de sus
pantallas, `descargar_factura_pdf` = repositorio o generar). `staff_required` aplica todo: ciudad suya (si se la
quitan, vuelve al selector; con una sola ciudad se fija sola) y vista permitida (si no, a su `url_inicio` con aviso, o
403 JSON en APIs/AJAX). Una vista que no esté en `VISTAS` queda cerrada para este rol: **al agregar una ruta al módulo,
ponerla en `VISTAS`** (o en `SIN_SECCION`); `tests_permisos.MapaDeVistasTests` falla si falta. Los templates preguntan
`fx_puede.<sección>` (context processor `permisos.contexto`) para ocultar enlaces; `fx_puede.portal` = puede salir del
módulo. `RestriccionFacturacionMiddleware` lo encierra en `/facturacion/` (lista blanca, como el de calidad); no recibe
correos de remisiones ni ve la campana. Sin ciudades o sin secciones ve `sin_acceso.html` (403). Staff admin y
superusuarios siguen con acceso completo. Pruebas: `python manage.py test facturacion.tests_permisos` (matriz sección ×
ruta: lo rechazado no cambia datos).

**Ciudad (sede) activa:** al entrar al módulo (el enlace del sidebar de staff apunta a
`seleccionar_ciudad_facturacion`) se elige una ciudad, guardada en sesión
(`facturacion/sede.py`, clave `facturacion_ciudad`). El decorador `staff_required` de
`facturacion/views.py` exige ciudad (redirige al selector; las APIs `/facturacion/api/*`
devuelven 403 JSON) y la deja en `request.ciudad_facturacion`. Todas las vistas filtran
constructoras/obras/registros/facturas con los helpers `sede.constructoras_de(ciudad)`,
`obras_de`, `registros_de`, `facturas_de` (match por `Constructora.ciudad__iexact`); los
objetos de otra ciudad dan 404. Las ciudades disponibles son los valores distintos de
`Constructora.ciudad` (no hay modelo Sede); constructoras sin ciudad no aparecen en
Facturación. El catálogo también es por ciudad (`sede.categorias_de` / `servicios_de`); solo los impuestos son globales. Al agregar una vista nueva al módulo,
usar `staff_required` y los helpers de `sede`, nunca `Obra.objects`/`Factura.objects` a secas.

**Relaciones clave:**
```
Constructora 1:N Obra 1:N Informe
Obra 1:N RemisionMuestras 1:N Muestra
RemisionMuestras 1:1 HojaTrabajo 1:N ResultadoMuestra
Muestra 1:1 ResultadoMuestra
AreaCalidad 1:N Carpeta (recursiva) 1:N Documento
Obra 1:N RegistroServicio N:1 Factura
```

## Sistema de Roles

| Rol | Condición | Acceso |
|-----|-----------|--------|
| Staff Admin | `es_geolab=True`, area in [admin,lab,recepcion] | Todo |
| Técnico Lab | `es_geolab=True`, `area='tecnico'` | Solo ensayos/dashboard |
| Coord. Calidad | `es_geolab=True`, `area='calidad'` | **Solo** `/calidad/*`, pero manda dentro del SGC |
| Usuario Calidad | `es_geolab=True`, `area='calidad_usuario'` | **Solo** `/calidad/*` y solo carpetas asignadas (ver/cargar/eliminar) |
| Usuario Facturación | `es_geolab=True`, `area='facturacion'` | **Solo** `/facturacion/*`, solo sus ciudades y secciones (`AccesoFacturacion`) |
| Director | `es_cliente=True`, `rol='director'` | Todas obras de su empresa |
| Residente | `es_cliente=True`, `rol='residente'` | Solo obras asignadas |
| Remitente | `es_cliente=True`, `rol='remitente'` | Solo crear remisiones |
| Residente y remitente | `es_cliente=True`, `rol='residente_remitente'` | Informes y remisiones, solo de sus obras asignadas |

**Properties en UsuarioBase:** `es_tecnico_laboratorio`, `es_admin_geolab`, `es_remitente`, `es_coordinador_calidad`, `es_usuario_calidad`, `es_confinado_a_calidad`, `es_admin_sgc`

**Residente y remitente** (`residente_remitente`, migración `users.0009`): agrupa los dos roles. Entra al portal del
cliente (`home_client`, `sidebar_client`) y además tiene en el menú "Enviar remisión" (`dashboard_remitente`) y "Mis
remisiones". `es_remitente` sigue siendo SOLO el remitente puro (decide el panel y sidebar de remitente);
`ClienteExterno.envia_remisiones` = remitente o residente-remitente. Lleva obras asignadas (`roles.CON_OBRAS`), se crea
en `/usuarios/nuevo/` y en el panel. En la suspensión comercial cae con cualquiera de las dos marcas (informes o
remisiones).

### Panel de usuarios (`/usuarios/panel/`, solo superusuarios)

Un solo lugar para TODAS las cuentas (Geolab y clientes): lista con riel por rol, búsqueda y "Necesitan
atención"; un formulario para todos los roles (`users/forms_panel.py`) que en una transacción crea/actualiza
usuario + perfil + lo que pide el rol: área y código (Geolab), ciudades y secciones (Facturación,
`AccesoFacturacion`), áreas de Calidad lectura/edición (técnico, `AccesoAreaUsuario`), empresa/cargo/teléfono y
obras de esa empresa (cliente). Las carpetas del Usuario de Calidad van en `/usuarios/panel/<pk>/carpetas/`
(misma lógica que la pantalla del coordinador: `calidad.permisos.arbol_permisos`/`guardar_permisos` y el include
`calidad/_matriz_carpetas.html`). Catálogo de roles y diagnóstico de cuentas en `users/roles.py`
(`ROLES`, `rol_de`, `problemas_de`: Geolab sin área = admin total por la nota 22, cliente sin empresa, sin rol,
sin permisos/obras/carpetas). Reglas: una cuenta no cambia de familia Geolab ↔ cliente (solo una sin familia
recibe cualquier rol); nadie se quita su propio superusuario ni su acceso al admin, ni se desactiva. Superusuario (`is_superuser`:
manda en el portal) y acceso al admin de Django (`is_staff`: `/admin/` lo exige) son interruptores separados; un
superusuario sin `is_staff` tiene todo el portal pero no el admin. El enlace "Configuración Avanzada" del sidebar
solo se muestra con `is_staff`. Un superusuario sin rol (creado con `createsuperuser` o en `/admin/`: sin `es_geolab` ni perfil) ve la
página de espera en el portal; el panel lo marca y le propone el rol Administrativo al editarlo. Al editar, el nombre y la contraseña son opcionales. `/usuarios/` (clientes) sigue para el
staff administrativo, ahora con `es_admin_geolab` o superusuario (antes bastaba `es_geolab` y un técnico podía
crear o desactivar clientes). Pruebas: `python manage.py test users.tests_panel`.

### Suspensión comercial del acceso de clientes

Se marca por EMPRESA en su perfil (`detalle_constructora`, botón "Acceso al portal", solo `es_admin_geolab` o superusuario;
POST a `suspender_acceso_constructora`): `Constructora.informes_suspendidos` (residentes y directores) y
`remisiones_suspendidas` (remitentes), con `suspension_actualizada`/`suspension_por`. Las credenciales siguen válidas:
`users.middleware.SuspensionClienteMiddleware` (último del MIDDLEWARE) muestra en CADA petición `core/suspendido.html` (403,
mensaje neutro "comuníquese con la oficina de Geolab", sin motivo), también para `/media/` y AJAX (403 JSON); solo deja
`/accounts/` y `/static/`. Así las sesiones abiertas se cortan al siguiente clic y al reactivar no hay que tocar usuarios.
Migración `users.0008`. Pruebas: `core.tests.SuspensionAccesoTests`.

### Roles confinados al SGC (coordinador y usuarios de calidad)

Ambos necesitan `es_geolab=True` porque el módulo de calidad lo exige, pero ese
mismo flag es la puerta de ~43 vistas de core/users/solicitudes/ensayos. Por eso el
confinamiento NO vive en las vistas sino en `users/middleware.py` (aplica a
`es_confinado_a_calidad` = coordinador + usuarios de calidad):

**Usuario de Calidad** (`area='calidad_usuario'`): lo crea el coordinador desde
`/calidad/usuarios/` (lista, crear, matriz de carpetas, activar/desactivar). Solo ve
las carpetas con fila en `AccesoCarpetaUsuario` y sus ancestros "de paso"; el resto
queda bloqueado (GET y POST). Si crea una subcarpeta (permiso cargar), hereda
automáticamente su fila de permisos sobre ella. La matriz de accesos por área
(`gestionar_accesos`) lo excluye: sus permisos van por carpeta, no por área.

- **`RestriccionCalidadMiddleware`** (último en `MIDDLEWARE`, necesita `request.user` y
  `messages`): lista blanca de `/calidad/`, `/accounts/`, `/static/`, `/media/` y `/`.
  Todo lo demás redirige a `explorador_calidad`. Al ser deny-by-default, cualquier módulo
  o URL nuevo nace cerrado para este rol. Los superusuarios quedan exentos para no
  bloquearse del admin.
- **`es_admin_sgc`** = `es_admin_geolab or es_coordinador_calidad`. Es la property que
  decide quién manda *dentro* del SGC: ve las 8 áreas sin pasar por `AccesoAreaUsuario`,
  sube, crea, elimina y gestiona accesos. Usarla en calidad (views y templates) en vez
  de `es_admin_geolab`.
- **Se crea con `python manage.py crear_coordinador_calidad`** (ver Comandos Útiles):
  hace usuario + perfil dentro de una `transaction.atomic()`, valida la contraseña con
  los validadores de Django y verifica el rol resultante antes de terminar.
  A mano desde el admin también se puede, pero es un flujo de 2 pasos (la casilla
  `es_geolab` solo aparece al editar) y hay que asignar el **área antes** de marcar
  `es_geolab`, o el usuario queda como admin total mientras tanto (ver nota 22).

## URLs Principales

| App | Rutas clave |
|-----|-------------|
| core | `/`, `/empresas/`, `/obras/<pk>/`, `/cargar-informe/` |
| users | `/usuarios/panel/` (superusuario: todas las cuentas), `/usuarios/` (clientes), `/usuarios/nuevo/`, `/usuarios/<pk>/editar/` |
| solicitudes | `/remisiones/`, `/obras/<pk>/nueva-remision/`, `/remitente/`, `/notificaciones/` |
| ensayos | `/ensayos/hojas-trabajo/`, `/ensayos/dashboard-tecnico/`, `/ensayos/hojas-trabajo/obra/<pk>/` |
| calidad | `/calidad/`, `/calidad/area/<pk>/`, `/calidad/carpeta/<pk>/` |
| facturacion | `/facturacion/ciudad/` (puerta de entrada), `/facturacion/`, `/facturacion/catalogo/`, `/facturacion/generar/`, `/facturacion/repositorio/` |

## Sistema de Macros de Cálculo por Geometría

El sistema rutea automáticamente a diferentes macros de cálculo según la geometría del espécimen. La geometría se deriva del campo `dimension_especimen` seleccionado en la remisión.

> **Solo cilindros activos (2026-12-30):** el sistema se está probando solo con cilindros.
> Dos interruptores: `ensayos.geometry.GEOMETRIAS_ACTIVAS = ('cilindro',)` y
> `Muestra.TIPOS_CON_HOJA = ('concreto', 'grouting', 'mortero')`. `Muestra.va_a_hoja_trabajo` (tipo en
> esa lista Y dimensión elegida de una geometría activa: 3", 4" o 6") decide qué muestras generan
> HojaTrabajo/ResultadoMuestra en `crear_hoja_trabajo_y_resultados` y en `sincronizar_hojas`. Todo lo
> demás (muretes, bloques, vigas, cubos de 50 mm, prismas 15×15, acero, muestras sin dimensión) se
> guarda en la remisión y no pasa nada más con ello. Sus macros, columnas y JS siguen en el
> código, sin tocar. Para reactivar: agregar la geometría a `GEOMETRIAS_ACTIVAS` y correr
> `sincronizar_hojas`. Los resultados de cubos/vigas creados antes siguen en sus hojas (`estado_sistema`
> los cuenta). Pruebas: `ensayos.tests.SoloCilindrosVanAHojaTests`.

### Clasificación (ensayos/geometry.py)

| Dimensión (select) | Geometría | Macro |
|---------------------|-----------|-------|
| 3", 4", 6" (pulg) | `cilindro` | MacroCilindro |
| 50mm | `cubo` | MacroCubo |
| 15x15cm | `prisma` | MacroPrisma |
| 1/4"…1 1/4" (acero) | `acero` | (sin macro — no genera hoja de trabajo) |

`Muestra.save()` auto-calcula `geometria` via `clasificar_geometria()`. El campo `dimension_especimen` es un select predefinido (sin ambigüedad). Existe fallback legacy para datos antiguos con `diametro_longitud` + `unidad_diametro`. La geometría `acero` (varilla/malla) no tiene macro ni flujo de ensayo: solo se almacena.

### Strategy Pattern (ensayos/macros.py)

```
MacroBase (ABC)
├── MacroCilindro  → compresión estándar
├── MacroCubo      → compresión cubos NTC 220
└── MacroPrisma    → flexión vigas NTC 2871

get_macro(geometria) → MacroBase  (registry con fallback a cilindro)
```

`ResultadoMuestra._macro` delega todos los cálculos a la macro correcta según `muestra.geometria`.

### Fórmulas por Geometría

**Cilindro (compresión estándar) — réplica EXACTA de la macro Excel original (PLANTILLA MACRO.xlsx, F-GT-05):**
```
D.P = promedio(D1,D2,D3) + corrección_diámetro[3"|4"|6"]   (tabla CORRECCION_DIAMETRO_MM)
L.P = promedio(L1,L2,L3) + corrección_longitud[3"|4"|6"]   (tabla CORRECCION_LONGITUD_MM)
area = π × D.P² / 4 / 100                                   (cm²)
carga_corr = A0 + A1·R + A2·R² + A3·R³                      (polinomio calibración prensa; R = kN tal cual)
esfuerzo_mpa = (carga_corr × 101.9716 / area) / 10
% desarrollo = esfuerzo_mpa / fc_mpa × 100
```
- **Corrección de instrumento**: tablas y polinomio en `ensayos/macros.py` (vienen del certificado de calibración — actualizar ahí al recalibrar). Se elige según `dimension_especimen`; muestras legacy sin dimensión NO se corrigen.
- **SIN redondeos intermedios**: la cadena se calcula en precisión completa (como Excel) vía `MacroCilindro.calcular_valores_exactos()`; el redondeo es solo de presentación con `redondear_half_up()` (half-away-from-zero, como muestra Excel — `round()` de Python usa banker's). La carga en kN se registra/muestra tal cual; el polinomio se aplica en las columnas de resistencia.
- Paridad verificada contra el Excel original con `ensayos/tests.py` (`python manage.py test ensayos`) — no modificar fórmulas sin correr esos tests.

**Cubo (compresión NTC 220):**
```
ancho = promedio(A1, A2, A3) mm
largo = promedio(L1, L2, L3) mm
area_cm2 = (ancho/10) × (largo/10)
esfuerzo_kgcm2 = (carga_kn × 101.96) / area_cm2
esfuerzo_mpa = esfuerzo_kgcm2 × 0.09807
% desarrollo = esfuerzo_mpa / fc_mpa × 100
```

**Viga/Prisma (flexión NTC 2871):**
```
b = promedio(b1, b2, b3) mm  (ancho)
d = promedio(d1, d2, d3) mm  (altura)
P_kgf = carga_kn × 101.96

Fórmula A (falla en tercio medio):  R_mpa = (P_kgf × L) / (b × d²) × 10
Fórmula B (falla fuera del tercio):  R_mpa = (3 × P_kgf × a) / (b × d²) × 10

% desarrollo = R_mpa / MR_kgcm2 × 1000
(MR/fc para vigas se ingresa en kg/cm²)
```

### Campos específicos de vigas en ResultadoMuestra
- `luz_entre_apoyos`: L, distancia entre apoyos (mm)
- `distancia_falla_apoyo`: a, distancia falla al apoyo más próximo (mm)
- `formula_flexion`: 'A' (tercio medio) o 'B' (fuera del tercio)
- `tipo_especimen_viga`: 'F' (fundido) o 'C' (cortado)

### JavaScript (client-side)
`hoja_trabajo_obra.html` tiene `calcularAreaPorGeometria()` y `calcularEsfuerzoPorGeometria()` que replican las fórmulas del backend para cálculo en tiempo real. Cada `<tr>` tiene `data-geometria` para el dispatch JS.

## Flujo Principal Completo

### 1. Remisión (Remitente)
1. Login → `/remitente/` → Seleccionar obra → Crear remisión con muestras
2. Por cada muestra: selecciona `dimension_especimen` (ej: "6 pulg") → `Muestra.save()` auto-clasifica `geometria='cilindro'`
3. Sistema: Guarda con `transaction.atomic()`, crea HojaTrabajo + ResultadoMuestra, notifica Staff (email + campana)

### 2. Recepción Lab (Staff)
1. Staff ve campana → detalle remisión → completa cadena custodia lab (`lab_fecha`, `lab_cantidad`, etc.)

### 3. Ensayos (Técnico)
1. `/ensayos/dashboard-tecnico/` → Muestras HOY + vencidas por obra
2. El sistema detecta `geometria` de cada muestra y muestra campos según tipo:
   - **Cilindro/Cubo**: D1-D3, L1-L3, Peso, Carga, Forma Falla
   - **Viga**: b1-b3, d1-d3, Carga, Luz L, Distancia a, Fórmula A/B, Tipo F/C
3. Al guardar mediciones vía HTMX → `_macro` calcula automáticamente → JSON response con valores calculados
4. Auto-completa estado='completado' cuando todas las mediciones están llenas
5. `HojaTrabajo.actualizar_estado()` actualiza progreso

### 4. Informe (GAP)
- No hay generación automática de PDF de resultados
- Staff sube PDFs manualmente como `Informe` asociado a una `Obra`
- `HojaTrabajo.estado='informe_generado'` y `numero_informe` existen en el modelo pero no se usan aún

## Comandos Útiles

```bash
python manage.py makemigrations [app]
python manage.py migrate
python manage.py createsuperuser
python manage.py sincronizar_hojas  # Crea hojas faltantes
python manage.py sincronizar_wordpress --dry-run   # Trae y NORMALIZA constructoras/obras/informes desde el WordPress vivo (WP_DB_* del .env). Idempotente. Reemplaza a migrar_geolab.
python manage.py sincronizar_wordpress             # Flags: --dump portal.sql (volcado en vez de la base viva), --sin-informes, --omitir ID_WP, --detalle
python manage.py migrar_geolab      # DEPRECADO (mutila códigos, pone el código como nombre): usar sincronizar_wordpress
python manage.py descargar_archivos # Descarga PDFs pendientes. Enlaza por año/mes/nombre (WP repite nombres INF entre sedes); lo que está en media/ del servidor pero no en S3 lo SUBE. --revisar (solo lectura) / --reparar: informes que comparten PDF con otro de URL distinta o cuyo archivo no existe en el storage
python manage.py foto_obras         # SOLO LECTURA: constructoras + obras como están hoy, con marcas [código] [código-wp] [sin nombre] [duplicada]… Flags: --ciudad, --problemas, --csv archivo.csv
python manage.py estado_sistema     # SOLO LECTURA: diagnóstico completo de la base (ver "Script maestro" abajo)
python manage.py unir_obras --origen 171 --destino 164 [--aplicar]  # Une obras duplicadas: mueve remisiones/informes/precios/facturas/residentes al destino y borra el origen. Sin --aplicar es ensayo. Aborta si chocaría (misma OT, mismo precio...) o si son de constructoras distintas (--forzar)
python manage.py importar_calidad   # Areas y carpetas SGC
python manage.py cargar_usuarios_excel "USUARIOS Y CONTRASEÑAS (4).xlsx" [--aplicar]  # Residentes/remitentes/directores del Excel del lab (hojas BOG/BUC/IBA). Contraseñas TAL CUAL (excepción acordada nov-2026, sin validadores; nunca se imprimen). No toca usuarios existentes. Códigos repetidos: DESEMPATE en el comando; --obra USUARIO=CODIGO[@EMPRESA]; PENDIENTES no se cargan. El .xlsx está en .gitignore: NUNCA se versiona
python manage.py limpiar_remisiones # Borra TODAS las remisiones (cascada). Flags: --noinput, --informes
python manage.py marcar_notificaciones_leidas  # Marca leídas todas las notificaciones pendientes. Flags: --usuario <login>, --dry-run
python manage.py regenerar_pdfs_facturas [--aplicar] [--factura N] [--ciudad X]  # Rehace el PDF de las facturas pendientes/pagadas con el formato actual (no toca montos ni estados; las ANULADAS no, saldrían vacías). Borra el PDF anterior del storage. Sin --aplicar solo cuenta
python manage.py cargar_catalogo_bucaramanga  # Categorías + servicios de facturación (sede Bucaramanga, sin precios). Idempotente. Flag: --dry-run
# Importa catálogo + precios por obra de CUALQUIER sede leyendo el Excel directamente
# (hoja "LISTA DE PRECIO"; columnas F+ = una obra por columna, encabezado = código de obra
# del Excel "8-1" = empresa 8, obra 1). Resuelve cada columna a una Obra de la constructora
# IBA8 / 8 (o razón social del Excel) por: codigo_obra IBA8-1, NOMBRE de obra "IBA 8-1" (así
# se llaman las migradas de WordPress; codigo_obra es IBA8-<id_wp>), nombre de proyecto de la
# hoja LISTA EMPRESAS REGULARES, o única obra si el Excel también tiene una sola columna
# Nombres: hojas LISTA EMPRESAS REGULARES, LISTA EMPRESAS VARIOS OBRAS y, de respaldo, CLIENTES y
# OBRAS (F-GC-01). El CÓDIGO manda sobre la razón social (en WP hay razones mal capturadas: IBA14 dice
# ASFALTEMOS pero es ARENAS Y GRAVAS → se asigna con ⚠), SALVO que la razón social del Excel sea
# claramente (≥2 palabras significativas) la de OTRA empresa de la sede (Bogotá 3 = 3C KENNEDY, no
# BOG3 PROAR) o que la obra con ese código cuelgue de la hermana (IBA10-1 en IBA10B y el Excel dice
# ASFALTEMOS): ahí queda SIN asignar con sugerencia --obra (candidatas `SinCrear`: --crear-obras no
# inventa nada). IBA10 e IBA10B (código reutilizado) se buscan juntos y la razón social decide entre
# ellos; dos obras con el mismo código y sin razón social que decida (BUC11-1) no se asignan.
# --crear-obras también crea la EMPRESA si CLIENTES trae su razón social y el código está libre.
# ("supuesto"). Una obra recibe UNA sola columna. Lo no resuelto se lista con sugerencias.
# --crear-obras crea las que falten (nombre "IBA 1-2", codigo IBA1-2) bajo su constructora.
# Las columnas de obra se detectan por encabezado desde la columna E (Bogotá no tiene DESCUENTO).
# Clientes varios "0-N": cada N es una empresa; se resuelven por el código BOG0-N (constructora con
# sufijo o la obra con ese codigo_obra aunque cuelgue de otra), desempatando por la razón social de la
# hoja LISTA EMPRESAS VARIOS OBRAS; --crear-obras crea empresa+obra BOG0-N solo si el libro trae nombre.
# Avisa ⚠ si la razón social del Excel no se parece a la del portal, y si el código BOG0-N ya existe
# en OTRA ciudad (WordPress trae clientes de Bogotá con municipio Bucaramanga: corregir la ciudad).
# Idempotente, transaccional. Lógica en facturacion/importar_excel.py.
python manage.py importar_catalogo_excel "BASE DATOS IBAGUE.xlsm" --ciudad Ibagué --dry-run
python manage.py importar_catalogo_excel "BASE DATOS IBAGUE.xlsm" --ciudad Ibagué --crear-obras --obra 2-2=IBA2-42065
#   Flags: --sin-precios, --no-sobrescribir (conserva precios ya cargados), --detalle, --hoja
# --activos facturacion/clientes_activos/<sede>.csv: SOLO esas columnas reciben precios (clientes que el
# laboratorio confirmó activos, nov-2026; el catálogo se carga completo igual). CSV con ";":
# codigo;empresa;proyecto;empresa_portal;obra_portal;precios_de. empresa_portal+obra_portal fijan la obra
# exacta (hay códigos de obra repetidos entre hermanas: BUC27-1 en BUC27 y BUC27B, donde --obra no
# desempata) y con --crear-obras la crean (y la empresa: BUC0-6B, número reutilizado). precios_de copia
# otra columna (BOG 11-2 = precios de 11-1). Columna de obra REPETIDA en el Excel (BUC 11-1 en U y BG, BUC 0-11,
# BOG 0-10): sin --activos se toma el primer precio no vacío; con --activos precios_de debe traer la LETRA de la
# vigente (11-1;...;BG) o la importación aborta (mezclar dos listas da precios equivocados). Lo que no está en la lista (21-3, 50-4, 1-4, 15-1 de BUC)
# va comentado en el CSV con el motivo. Scripts: -Activos / --activos (el CSV viaja con git: push antes).
# Catálogo: el NOMBRE manda sobre el código; si el servicio ya existe con otro código (BUC 1-3-9/1-3-10/
# 828-B, cargados en sept-2026 con otra limpieza) se conserva el del portal. Cliente varios con varias
# obras de la misma empresa: gana la de código exacto (BOG0-12, no la vieja BOG012-602); si hay duda,
# --crear-obras NO crea otra (SinCrear).
# Razones sociales: sincronizar_wordpress las reescribe desde WP en cada corrida, así que se corrigen en
# WordPress (BOG11 = TINGUAS DE CANTOVAL, IBA14 = ARENAS Y GRAVAS), no en el portal.

# Crea el rol Coordinador de Calidad (usuario + perfil en una transacción,
# evitando la ventana en que es_admin_geolab lo dejaría como admin total).
python manage.py crear_coordinador_calidad <usuario> \
    --nombre "Maria" --apellido "Gomez" --email maria@geolab.com --codigo-empleado GC-01
# Sin --password la pide oculta por consola. Otros flags: --actualizar (convierte
# un usuario existente, conserva su clave si no se pasa --password), --noinput.
```

### Sincronización desde WordPress (`core/management/commands/sincronizar_wordpress.py`)

WordPress sigue vivo y recibe obras nuevas, así que el comando se corre cuantas veces haga falta.
Lectura en `core/wp_fuente.py` (`FuenteMySQL` base viva / `FuenteDump` volcado .sql); reglas en
`core/wp_normalizar.py`. Campos de WP: `codigo-cliente_743` (empresa, a veces con guion = obra),
`codigo-proyecto`/`post_title` (código de obra), `nombre-proyecto` (nombre real), `razon-social`,
`municipio`, `direccion`, `telefono`, `persona-de-contacto-1`, `celular-1`.
- Obra: identidad `id_wp_original`, se actualiza en sitio, NUNCA se borra (FKs PROTECT desde
  facturación). Excepción: obras de proyectos basura (código irreconocible) sin nada colgado.
- WordPress REUTILIZA códigos de cliente para empresas distintas (BOG3 = PROAR y 4GA; IBA10 =
  ASFALTEMOS y AP COELLO). `agrupar_por_empresa` separa por empresa real con `misma_empresa`
  (palabra significativa común o parecido > 0.8: "MARVAL SAS" ~ "MARVAL S.A.S"); la primera
  conserva el código y las demás reciben sufijo B, C (`BOG3B`). Se avisa para corregir en WP.
  Si el registro que YA existe en el portal con ese código es de la otra empresa (su nombre actual
  coincide con la del sufijo), se renombra al código con sufijo y conserva usuarios/facturas
  (`_reubicar_codigos_reutilizados`); la empresa dueña del código recibe un registro nuevo.
  Al revés (`_devolver_codigos`): si la dueña del código en el portal ya NO está en WordPress (BUC11 =
  GRUPO MIC, su único proyecto fue a la papelera) y la empresa que lo usa en WP está con sufijo (BUC11B =
  CAG, con usuario), se intercambian los códigos: CAG pasa a BUC11 con sus obras y usuarios, GRUPO MIC a BUC11B.
- Obras creadas a mano en el portal (sin `id_wp_original`): si WP trae luego un proyecto con el
  mismo código (comparado sin prefijo: `56-9` = `BUC56-9`), misma ciudad y candidata única, se
  ADOPTA esa obra (le pone el id de WP) en vez de crear una copia. Al final se avisan los códigos
  de obra repetidos en el portal y las obras que siguen sin WordPress.
- Constructora: si el código correcto no existe y una constructora vieja tiene todas sus obras
  en ese grupo, se RENOMBRA (conserva `ClienteExterno.empresa` y `Factura.constructora`); las
  que quedan sin obras, usuarios ni facturas se eliminan. Razón social = variante más frecuente.
- Informes: identidad (`id_wp_original`, `id_wp_adjunto`), título = nombre del PDF; los PDF nuevos se
  bajan con `descargar_archivos`. El meta `galeria-pdf` trae IDs separados por coma cuando el mismo
  día se subieron varios PDF (3.476 posts / 13.575 PDF en el dump de 2026-10-16): cada PDF es un
  Informe. Las filas viejas sin `id_wp_adjunto` las adopta el primer PDF del post (conservan pk).
  Un `InformeEliminado` sin adjunto bloquea el post completo; con adjunto, solo ese PDF.
- Todo lo dudoso sale en "Avisos" (códigos de obra repetidos en WP, obras sin nombre, etc.).
- Informes subidos a mano en el portal (sin `id_wp_original`): el laboratorio los sube también a WordPress, así
  que el sync NO crea la copia si la obra (o una obra de la misma empresa con el mismo código) ya tiene uno con la
  misma `clave_titulo` (`core/informes_duplicados.py`: sin tildes, extensiones ni signos; 'INF 0340-2026 VIGAS' =
  'INF-0340-2026-VIGAS.pdf'). La carga de PDF avisa repetidos con la misma clave. Las copias que ya entraron se
  limpian con `python manage.py informes_duplicados` (solo muestra) / `--aplicar` (borra la copia de WP, deja
  InformeEliminado; conserva la subida a mano; compara tamaño del PDF, `--incluir-distintos`, `--sin-comparar`).

### Script maestro de sincronización (`scripts/`)

- `scripts/sincronizar_produccion.ps1` (Windows, desde la carpeta del proyecto): sube por `scp` el
  respaldo de WordPress y el Excel de la sede, y lanza por SSH el script del servidor. Host y llave
  en `scripts/produccion.env` (ignorado; ver `produccion.env.ejemplo`) o `-Servidor`/`-Llave`.
  `-Ensayo` = todo en `--dry-run`; `-Push` hace `git push` antes.
  `.\scripts\sincronizar_produccion.ps1 -Dump portal.sql -Excel "BASE DATOS IBAGUE.xlsm" -Ciudad Ibagué -Ensayo`
- `scripts/estado_produccion.ps1` (Windows) → `scripts/servidor_estado.sh` (servidor) →
  `python manage.py estado_sistema`: diagnóstico de SOLO LECTURA (transacción `READ ONLY` + rollback)
  de servidor, código desplegado, servicios, logs/respaldos, `check --deploy` y la base (usuarios,
  constructoras, obras, informes, remisiones, ensayos, calidad, facturación) con hallazgos
  [OK]/[AVISO]/[RIESGO]. Guarda el informe en `logs/estado_produccion_<fecha>.txt`. Flags: `-Detalle`,
  `-Seccion facturacion,obras`, `-VerificarS3` (¿PDF descargables sin credenciales?), `-VerificarArchivos N`,
  `-Actualizar` (git pull antes; la primera vez hace falta para que exista el comando allá).
- `scripts/servidor_sincronizar.sh` (servidor): git pull → migrate → `pg_dump` a `respaldos/` →
  `sincronizar_wordpress --dump` → `descargar_archivos` → `importar_catalogo_excel --crear-obras` →
  borra el .sql. Log en `logs/sincronizacion_<fecha>.log`. Flags: `--ensayo`, `--sin-wordpress`,
  `--sin-informes`, `--conservar`, `--sin-respaldo`. Se puede correr a mano en el servidor.

## Variables de Entorno (.env)

```env
DEBUG=True
SECRET_KEY=...
DB_NAME=geolabmaster_db
DB_USER=postgres
DB_PASSWORD=...
DB_HOST=localhost
DB_PORT=5432
# Opcional: ruta a LibreOffice para convertir informes XLSX→PDF
# Windows: LIBREOFFICE_PATH=C:\Program Files\LibreOffice\program\soffice.exe
# Linux:   LIBREOFFICE_PATH=/usr/bin/soffice
LIBREOFFICE_PATH=
# Producción: AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, EMAIL_HOST_*
# WordPress viejo (para sincronizar_wordpress): WP_DB_HOST, WP_DB_NAME, WP_DB_USER, WP_DB_PASSWORD
# Producción (opcional): BEHIND_PROXY=True, SECURE_HSTS_SECONDS=3600
```

## Identidad Visual

```css
--brand-blue: #008ed6;
--sidebar-bg: #1c2e4a;
--bg-body: #f8fafc;
--text-main: #334155;
```

## Notas Técnicas Importantes

1. **Custom User Model:** `users.UsuarioBase` como AUTH_USER_MODEL
2. **Transacción atómica:** `responder_remision` y `crear_remision_cliente` usan `transaction.atomic()`
3. **Auto-creación:** Al completar remisión se crea HojaTrabajo + ResultadoMuestra automáticamente (función helper `crear_hoja_trabajo_y_resultados`, no signal)
4. **Muestras múltiples edades:** Una muestra puede tener varias filas con diferentes `edad_ensayo_dias`
5. **Detección automática HOY:** `fecha_falla = fecha_toma + edad_dias`, marca en ROJO si == hoy. "Hoy" es SIEMPRE `timezone.localdate()` (hora Colombia); `timezone.now().date()` es la fecha UTC y desde las 7 p. m. ya es mañana. El panel del staff (`home_staff.html`) muestra la agenda de falla: vencidas + 7 días de `ResultadoMuestra` pendientes.
6. **Firma automática remitente:** Datos del firmante se toman del usuario logueado
7. **Notificación dual:** Email + campana al crear remisión
8. **Sidebar condicional:** 5 sidebars según rol (staff, tecnico, calidad, remitente, client)
9. **Carga de informes (PDF):** `cargar_informe` y `cargar_informe_obra` aceptan VARIOS PDF a la vez (hasta 100 = `DATA_UPLOAD_MAX_NUMBER_FILES`), una sola obra y una sola fecha editable (default hoy, no futura). Cada archivo es un `Informe` con título = nombre del archivo sin `.pdf` (`forms.titulo_desde_archivo`). `InformeForm.clean_archivos` valida extensión, content-type y que el contenido sea PDF (`%PDF`); si uno falla no se carga ninguno (`_guardar_informes` en `transaction.atomic`). Avisa (sin bloquear) títulos ya existentes en la obra. Las dos vistas usan UNA plantilla, `core/cargar_informe.html` (con `obra` = obra fija; sin ella, buscador empresa → obra y `obra_inicial` para `?obra=` o formulario devuelto con errores), con el esquema "registro": pasos numerados, resumen fijo y botón "Cargar N informes". El selector `templates/core/includes/_carga_pdfs.html` muestra la vista previa tal como quedará en el registro (port JS de `partes_informe`: mantener ambos iguales) y marca los títulos que la obra ya tiene (`titulos_informes_obra`, JSON solo staff); emite `pdfs:cambio` y escucha `obra:titulos`.
10. **HTMX:** Usado para edición inline en hojas de trabajo y toggles
11. **Campos DEPRECADOS:** `token_acceso` y `email_destinatario` en RemisionMuestras (sistema de tokens eliminado)
12. **Campos LEGACY:** `diametro_longitud` y `unidad_diametro` en Muestra (reemplazados por `dimension_especimen`)
13. **Macro dispatch:** `ResultadoMuestra._macro` → `get_macro(muestra.geometria)` → Strategy Pattern
14. **Price freezing:** `RegistroServicio.precio_unitario_congelado` captura precio al momento del registro
15. **Producción:** dominio `portalgeolab.com`, S3 bucket `vadomdata/geolab/`. Media con objetos privados (`AWS_DEFAULT_ACL=None`) y **URL firmadas** (4 h): el storage `default` lleva `custom_domain: None`; con `AWS_S3_CUSTOM_DOMAIN` django-storages genera URL sin firma y los PDF nuevos dan `AccessDenied` (los viejos de 2025 se subieron públicos). Static sí usa el dominio directo.
16. **URLs montadas en RAÍZ:** TODAS las apps se incluyen con `path('', include(...))` en `config/urls.py` (sin prefijo de app). Las rutas reales son p.ej. `/resultado/<pk>/editar/`, NO `/ensayos/resultado/...`. En `fetch()` usar la ruta sin prefijo de app.
17. **Acero sin hoja de trabajo:** tipos `varilla`/`malla_elec` (`Muestra.TIPOS_SIN_HOJA`) → geometría `acero`, se almacenan pero no generan HojaTrabajo/ResultadoMuestra.
18. **`forma_falla` canónico:** valores `tipo_1`..`tipo_6` (NO `1`..`6`). `informes._tipo_falla_num()` exige el prefijo `tipo_`.
19. **PDF de informes de ensayo:** XLSX siempre (inyección XML sobre plantilla); el PDF requiere LibreOffice headless. Ruta vía `settings.LIBREOFFICE_PATH` (config desde `.env`, default None) → fallback a `soffice`/`libreoffice` en PATH. Sin LibreOffice, solo se genera el XLSX.
20. **Páginas de error:** `templates/400.html`, `403.html`, `403_csrf.html`, `404.html`, `500.html` extienden `templates/errores/base.html` (standalone, sin `request` ni context processors: el handler 500 renderiza sin contexto). Ficha "F-ERR-NNN" con un espécimen SVG por código (forma de falla del cilindro). Solo se ven con `DEBUG=False`; con `DEBUG=True` Django muestra sus páginas de depuración. Pruebas en `core/tests.py::PaginasErrorTests`.
21. **Layouts / sub-apps:** `base.html` expone `{% block sidebar %}` y `{% block panel_title %}` (defaults por rol). Facturación es un "sub-aplicativo": sus templates extienden `base_facturacion.html` (que sobreescribe esos bloques con `sidebar_facturacion.html`), y el sidebar de staff entra con un solo enlace "Facturación". `factura_pdf.html` NO extiende base (es standalone para WeasyPrint). El técnico usa `base_tecnico.html` (standalone).
22. **`es_admin_geolab` tiene un fallback peligroso:** si un usuario tiene `es_geolab=True` pero le falta el perfil `FuncionarioGeolab`, la property devuelve `es_geolab` → queda como **admin total**. Por eso todo usuario Geolab (y en especial el Coordinador de Calidad) debe crearse siempre con su perfil. Corregirlo a `return False` es lo correcto, pero antes hay que revisar en producción qué usuarios quedarían sin acceso.

## Seguridad

- CSRF habilitado globalmente
- Validadores de contraseña activos
- Logging con `logging.getLogger(__name__)`
- IP y User-Agent registrados en firma de remisiones
- FBV exclusivamente con `@login_required`, permisos manuales por vista

**Producción (bloque `if not DEBUG` al final de `settings.py`):**
- Rechaza arrancar si `SECRET_KEY` empieza por `django-insecure-` o tiene menos de 50 caracteres (`ImproperlyConfigured`).
- `SECURE_SSL_REDIRECT`, cookies `Secure`/`HttpOnly`/`SameSite=Lax`, `SECURE_CONTENT_TYPE_NOSNIFF`, `X_FRAME_OPTIONS=DENY`, `SECURE_REFERRER_POLICY`.
- `SECURE_PROXY_SSL_HEADER` activo por defecto (`BEHIND_PROXY=True` en `.env`); ponerlo en `False` solo si Django sirve TLS directamente. El proxy debe sobrescribir `X-Forwarded-Proto`.
- HSTS arranca en 1 hora (`SECURE_HSTS_SECONDS=3600`); subir a `31536000` en el `.env` cuando se confirme que todo el sitio va por HTTPS.
- Verificar con `DEBUG=False python manage.py check --deploy` (solo queda W021 sobre preload, deliberado).
