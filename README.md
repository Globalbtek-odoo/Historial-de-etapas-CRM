## Documentación

### Local
Para generar y hostear la documentación, se usa ApiDocs by Redocly.
```bash
# Con NPX
npx serve api-docs/

# Con Python
python3 -m http.server 8080 --directory api-docs/
PR
```

Para únicamente generar el archivo HTML:
```bash
npx @redocly/cli build-docs api-docs/openapi.yaml -o api-docs/index.html
```

## Hooks
#H

`build-hooks/post-install.sh` — Instala el idioma Español Mexicano (es_MX) al crear o reconstruir una instancia.

## AVDO-120: historial de etapas

En CRM > oportunidad > TOTVS, **LOGS DE ETAPAS** muestra Fecha y Etapa a partir
del tracking nativo de `stage_id`. Es de solo lectura; no duplica registros ni
requiere una lista fija de etapas. Conserva los nombres históricos y los regresos
a etapas anteriores. Las fechas se muestran en la zona horaria del usuario.
La etapa anterior al primer cambio aparece sin fecha registrada, ya que el
tracking no demuestra cuándo se entró a ella. Sin tracking se muestra un mensaje
vacío, sin inventar movimientos. Las validaciones existentes sobre qué etapas
puede usar cada cliente siguen vigentes.

Al desplegar, actualizar el módulo `custom_crm_totvs` para cargar el nuevo campo
y la vista.

## Cron jobs

### CRM: cierre de oportunidades por revisión de crédito vencida

Módulo `custom_crm_totvs`, definido en `addons/custom_crm_totvs/data/ir_cron_credit_review_timeout.xml`
(id técnico `custom_crm_totvs.ir_cron_credit_review_timeout`).

Mueve automáticamente a la etapa **"Perdido"** las oportunidades que llevan más de 2 meses (contados
desde su `create_date`) atoradas en la etapa **"En revisión de crédito"**, asignando el motivo de
pérdida (`crm.lost.reason`) **"Línea de crédito insuficiente +2 meses"**. Corre sobre
`crm.lead.cron_close_stale_credit_review_opportunities()`.

**Se instala inactivo a propósito.** La primera corrida puede cerrar de golpe oportunidades viejas
que ya llevaban tiempo en esa etapa desde antes de que existiera esta regla. Antes de activarlo:

1. Revisar cuántas oportunidades caerían en el primer corte: Odoo > CRM, filtrar por etapa
   "En revisión de crédito" y fecha de creación anterior a hoy − 2 meses.
2. Confirmar con el equipo de negocio/Dirección que esas oportunidades sí deben marcarse como
   perdidas (o depurarlas/mover manualmente las que no correspondan antes de activar el cron).
3. Activar el cron: **Ajustes > Técnico > Automatización > Acciones programadas** (con el modo
   desarrollador activo), buscar "CRM: Cierra oportunidades +2 meses en 'En revisión de crédito'"
   y marcar el campo **Activo**.
4. Opcional: usar el botón **Ejecutar manualmente** desde esa misma vista para probar una corrida
   puntual antes de dejarlo en automático (por defecto corre cada 1 día).
