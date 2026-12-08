/** @odoo-module **/

import { registry } from "@web/core/registry";
import { RadioField, radioField } from "@web/views/fields/radio/radio_field";

/**
 * Oculta la opción "Create a new customer" del selector de acción en el
 * wizard "Convertir a oportunidad" (crm.lead2opportunity.partner).
 *
 * No se puede quitar 'create' a nivel de campo (selection_add=[('create',
 * False)]) porque esa mecánica solo remueve valores agregados por otros
 * módulos vía selection_add, no los de la definición base en el propio
 * módulo crm — y tampoco se puede redefinir el campo como método, porque
 * crm.lead2opportunity.partner.mass también lo extiende con selection_add,
 * lo que exige que la selección base siga siendo una lista estática. Por
 * eso el filtrado es puramente visual, aquí en el widget.
 */
class CrmLeadConvertActionRadioField extends RadioField {
    get items() {
        return super.items.filter(([value]) => value !== "create");
    }
}

registry.category("fields").add("crm_lead_convert_action_radio", {
    ...radioField,
    component: CrmLeadConvertActionRadioField,
});