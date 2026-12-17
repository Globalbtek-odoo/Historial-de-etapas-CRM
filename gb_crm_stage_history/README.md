# Historial de etapas CRM | Globalbtek

**Odoo 20.0** | Version 20.0.1.5.0 | Licencia GPL-3

![Historial de etapas CRM - portada](static/description/portada_crm.png)

## Que hace este modulo?

Agrega una pestana **Historial de etapas** dentro del formulario de cada
oportunidad del CRM, para consultar cronologicamente las etapas recorridas
y la fecha y hora de entrada cuando esta registrada.

## Beneficios

- Consulta el historial sin buscar manualmente los movimientos en el chatter.
- Identifica las fechas de avance del proceso comercial.
- Conserva los registros de cada transicion, incluso cuando la oportunidad
  regresa a una etapa anterior.
- No muestra etapas que la oportunidad no haya visitado.
- Se integra con el seguimiento estandar de Odoo 20 sin modificar el flujo
  comercial existente.
- Respetando los accesos a la oportunidad y a sus mensajes, presenta los datos
  disponibles en una tabla de solo lectura.

## Demostracion

Las imagenes siguientes contienen recortes de la prueba real del modulo
efectuada en una instancia local de Odoo 20.

### 1. Abre el flujo del CRM

Entra a **CRM  >  Ventas  >  Mi flujo** y crea una oportunidad de demostracion.

![Flujo CRM](static/description/flujo_crm.png)

### 2. Mueve la oportunidad

Cambia su etapa de **Nuevo** a **Calificado** y luego a **Ganado**.

### 3. Consulta el historial

Abre la oportunidad y selecciona la pestana **Historial de etapas**.
En el ejemplo, los movimientos de la tabla corresponden a los cambios
registrados en el chatter.

![Historial y chatter](static/description/historial_real.png)

### 4. Comprueba el seguimiento

Regresa una oportunidad a una etapa anterior para comprobar que aparece
una nueva entrada, sin borrar las anteriores.

![Pasos para comprobar el seguimiento](static/description/pasos_crm.png)

## Ejemplo de resultado

| Fecha | Etapa |
|---|---|
| Sin fecha registrada | Nuevo |
| 10/12/2026 20:25:16 | Calificado |
| 10/12/2026 20:25:39 | Ganado |

El historial solo incluye datos estructurados disponibles. Si la primera
entrada conocida no tiene fecha registrada, no se inventa una fecha.
Los cambios anteriores a la activacion de Discuss Tracking pueden no estar
disponibles en el historial.

## Instalacion

### Requisitos

- Odoo 20.0 en una instalacion local o una plataforma que permita modulos Python.
- Dependencias estandar: CRM (`crm`), Mensajeria (`mail`) y Discuss Tracking
  (`mail_tracking`).

### Procedimiento

1. Copia la carpeta `gb_crm_stage_history` directamente en tu ruta de addons
   personalizados, sin carpetas intermedias.
2. Comprueba que la ruta este en `addons_path` de la configuracion de Odoo.
3. Reinicia Odoo.
4. Activa el modo desarrollador y actualiza la lista de aplicaciones.
5. Busca **Historial de etapas CRM** (o `gb_crm_stage_history`) y activalo.
   Si ya esta instalado, selecciona **Actualizar**.
6. Abre una oportunidad de CRM y verifica la pestana **Historial de etapas**.

No utilices la opcion de importar un ZIP desde Aplicaciones, porque este modulo
contiene logica Python.

## Archivos de publicacion

- `static/description/index.html`: ficha comercial en espanol.
- `static/description/icon.png`: icono de la app.
- `static/description/portada_crm.png`: imagen de portada.
- `static/description/flujo_crm.png`, `historial_real.png`, `pasos_crm.png`:
  imagenes de la demostracion.
- `__manifest__.py`: metadatos del modulo y ruta de la portada.
- `PUBLICACION.md`: pasos para registrar el repositorio.

Esta edicion entrega la presentacion completa en espanol. La politica oficial
de Odoo Apps requiere que la ficha y las capturas para la tienda esten en
ingles; verifica las reglas antes de publicar este material en el Marketplace.

## Compatibilidad y autor

Modulo desarrollado por **Globalbtek**. La logica fue probada en una instancia
local de Odoo 20.0 en la revision 20.0.1.1.0; la edicion actual incorpora
documentacion, traducciones y material comercial, sin modificar la logica de
consulta. La primera instalacion y la actualizacion de esta revision deben
probarse en tu ambiente de pruebas antes de distribuirla.

## Cambios en 20.0.1.4.0

- Textos personalizados y material comercial sin acentos.
- Se conserva la logica de consulta y los identificadores tecnicos.

## Cambios en 20.0.1.5.0

- Redaccion y documentacion generalizadas para cualquier empresa.
- Sin cambios en la funcionalidad ni en los identificadores tecnicos.
