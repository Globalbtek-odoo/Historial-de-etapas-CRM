/** @odoo-module **/

import { Component } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

/**
 * Lista de folios de venta (ej. S00099) como links: cada uno abre su
 * cotización/pedido sin abrir el renglón de la lista (CRM > lista,
 * columna "Cotizaciones/Pedidos de venta").
 */
export class SaleOrderLinksField extends Component {
    static template = "custom_crm_totvs.SaleOrderLinksField";
    static props = { ...standardFieldProps };

    setup() {
        this.action = useService("action");
    }

    get records() {
        return this.props.record.data[this.props.name].records;
    }

    openOrder(record) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "sale.order",
            res_id: record.resId,
            views: [[false, "form"]],
            target: "current",
        });
    }
}

registry.category("fields").add("sale_order_links", {
    component: SaleOrderLinksField,
    supportedTypes: ["many2many", "one2many"],
    relatedFields: [{ name: "display_name", type: "char" }],
});
