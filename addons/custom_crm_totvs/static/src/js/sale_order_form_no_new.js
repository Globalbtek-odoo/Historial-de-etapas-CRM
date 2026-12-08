/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { FormController } from "@web/views/form/form_controller";

/**
 * Oculta el botón "Nuevo" dentro del formulario de una orden/cotización
 * (las cotizaciones nacen desde la oportunidad). No se usa create="0" en la
 * vista porque en Odoo 19 eso también quita "Duplicar" del engranaje, que se
 * necesita para la cotización hija ("Folio padre"). canCreate solo controla
 * el botón "Nuevo"; "Duplicar" depende de las acciones de la vista.
 */
patch(FormController.prototype, {
    setup() {
        super.setup();
        if (this.props.resModel === "sale.order") {
            this.canCreate = false;
        }
    },
});
