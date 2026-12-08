/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { KanbanHeader } from "@web/views/kanban/kanban_header";

/**
 * En el flujo de CRM (crm.lead agrupado por etapa) el botón "+" de alta rápida
 * solo se muestra en las etapas iniciales. Nombres exactos de CRM >
 * Configuración > Etapas: si se renombra una, su columna pierde el "+".
 */
const QUICK_CREATE_STAGE_NAMES = ["Prospecto", "Lead", "Oportunidad no validada"];

patch(KanbanHeader.prototype, {
    canQuickCreate() {
        if (!super.canQuickCreate()) {
            return false;
        }
        if (this.props.list.resModel !== "crm.lead" || this.group.groupByField?.name !== "stage_id") {
            return true;
        }
        return QUICK_CREATE_STAGE_NAMES.includes(this.group.displayName);
    },
});
