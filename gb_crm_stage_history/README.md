# Historial de etapas CRM | Globalbtek

**Odoo 20.0** · Versión 20.0.1.3.0 · Licencia GPL-3

![Historial de etapas CRM — portada](static/description/portada_crm.png)

## ¿Qué hace este módulo?

Agrega una pestaña **Historial de etapas** dentro del formulario de cada
oportunidad del CRM, para consultar cronológicamente las etapas recorridas
y la fecha y hora de entrada cuando está registrada.

## Beneficios

- Consulta el historial sin buscar manualmente los movimientos en el chatter.
- Identifica las fechas de avance del proceso comercial.
- Conserva los registros de cada transición, incluso cuando la oportunidad
  regresa a una etapa anterior.
- No muestra etapas que la oportunidad no haya visitado.
- Se integra con el seguimiento estándar de Odoo 20. No requiere TOTVS,
  conexiones externas ni configurar un flujo nuevo.
- Respetando los accesos a la oportunidad y a sus mensajes, presenta los datos
  disponibles en una tabla de solo lectura.

## Demostración

Las imágenes siguientes contienen recortes de la prueba real del módulo
efectuada en una instancia local de Odoo 20.

### 1. Abre el flujo del CRM

Entra a **CRM → Ventas → Mi flujo** y crea una oportunidad de demostración.

![Flujo CRM](static/description/flujo_crm.png)

### 2. Mueve la oportunidad

Cambia su etapa de **Nuevo** a **Calificado** y luego a **Ganado**.

### 3. Consulta el historial

Abre la oportunidad y selecciona la pestaña **Historial de etapas**.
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
Los cambios anteriores a la activación de Discuss Tracking pueden no estar
disponibles en el historial.

## Instalación

### Requisitos

- Odoo 20.0 en una instalación local o una plataforma que permita módulos Python.
- Dependencias estándar: CRM (`crm`), Mensajería (`mail`) y Discuss Tracking
  (`mail_tracking`).

### Procedimiento

1. Copia la carpeta `gb_crm_stage_history` directamente en tu ruta de addons
   personalizados, sin carpetas intermedias.
2. Comprueba que la ruta esté en `addons_path` de la configuración de Odoo.
3. Reinicia Odoo.
4. Activa el modo desarrollador y actualiza la lista de aplicaciones.
5. Busca **Historial de etapas CRM** (o `gb_crm_stage_history`) y actívalo.
   Si ya está instalado, selecciona **Actualizar**.
6. Abre una oportunidad de CRM y verifica la pestaña **Historial de etapas**.

No utilices la opción de importar un ZIP desde Aplicaciones, porque este módulo
contiene lógica Python.

## Archivos de publicación

- `static/description/index.html`: ficha comercial en español.
- `static/description/icon.png`: icono de la app.
- `static/description/portada_crm.png`: imagen de portada.
- `static/description/flujo_crm.png`, `historial_real.png`, `pasos_crm.png`:
  imágenes de la demostración.
- `__manifest__.py`: metadatos del módulo y ruta de la portada.
- `PUBLICACION.md`: pasos para registrar el repositorio.

Esta edición entrega la presentación completa en español. La política oficial
de Odoo Apps requiere que la ficha y las capturas para la tienda estén en
inglés; verifica las reglas antes de publicar este material en el Marketplace.

## Compatibilidad y autor

Módulo desarrollado por **Globalbtek**. La lógica fue probada en una instancia
local de Odoo 20.0 en la revisión 20.0.1.1.0; la edición actual incorpora
documentación, traducciones y material comercial, sin modificar la lógica de
consulta. La primera instalación y la actualización de esta revisión deben
probarse en tu ambiente de pruebas antes de distribuirla.
