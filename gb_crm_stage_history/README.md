# CRM Stage History | Globalbtek
Odoo 20.0 · GPL-3 · Fila 1 del inventario de funcionalidades.

## Instalación
1. Descomprimir el módulo en una ruta de addons personalizada.
2. Reiniciar Odoo, activar modo desarrollador en Aplicaciones y actualizar la lista.
3. Instalar **CRM Stage History** (requiere CRM, Mail y el módulo estándar Discuss Tracking (mail_tracking)).

## Funcionamiento
En CRM, abre una oportunidad o lead y selecciona la pestaña **Historial de etapas**.
Se muestran la fecha de entrada y el nombre histórico de cada etapa a partir del
seguimiento nativo de Odoo (mail.tracking.value). Conserva las transiciones
repetidas y orden cronológico. Si la primera etapa conocida no tiene fecha de
entrada registrada, se presenta como “Sin fecha registrada”. No inventa eventos,
no rellena etapas no visitadas y no modifica datos; también lee cambios previos
a la instalación si existen registros estructurados en mail.tracking.value. No incluye TOTVS, roles ni APIs.

Extraído de custom_crm_totvs/models/crm_stage_history.py y
utils/crm_stage_history.py del ZIP original. El campo nuevo es gb_stage_history.
La vista estándar de CRM recibe su propia pestaña.

## Prueba de aceptación
Crear una oportunidad, cambiar A → B → A y reabrir la pestaña. Verificar orden,
dos cambios registrados, primera etapa sin fecha si no hubo registro inicial,
y permisos normales de acceso al lead. Cambiar zona horaria para comprobar
la presentación de fechas. Los datos sin tracking no son recuperables.

Validado mediante análisis estático y pruebas unitarias de la función de historial.
La instalación y la UI todavía requieren prueba en una base Odoo 20.
No se recomienda instalar con custom_crm_totvs si se quiere evitar vistas redundantes.

Versión objetivo 20.0: se revisaron el formulario CRM, el modelo de ventas y
los campos estándar accesibles en la rama pública 20.0. El código del proyecto
original era de la versión 19; no implica compatibilidad certificada con 20.0.
Antes de marketplace, ejecutar las pruebas de instalación en Odoo 20.0.

## Cambio 20.0.1.1.0
Odoo 20 movió el modelo mail.tracking.value y el campo
mail.message.tracking_value_ids al módulo estándar mail_tracking.
Se agregó la dependencia explícita para que el instalador cargue dichos campos
antes de registrar la vista y sus campos computados. No se requiere un módulo
de terceros. No se analizan mensajes HTML anteriores a la activación de
mail_tracking: solo se muestran las transiciones estructuradas que existan.
No se eliminan mensajes ni datos existentes.

Instalar colocando gb_crm_stage_history directamente en la carpeta configurada
en addons_path, no mediante "Importar módulo" (la app requiere Python).
Reemplazar los archivos del módulo anterior, reiniciar Odoo, actualizar la lista
de aplicaciones y activar; si ya está instalado, actualizar.
