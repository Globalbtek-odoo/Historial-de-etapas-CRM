/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { KanbanHeader } from "@web/views/kanban/kanban_header";

/**
 * El "+" de cada columna del kanban de CRM abre el formulario completo de la
 * oportunidad en vez del mini-formulario de creación rápida (ahí el campo
 * Contacto no muestra las empresas y se creaban duplicados). El contexto del
 * grupo ya trae default_stage_id (o el campo por el que se agrupe), así que
 * la oportunidad nace en la columna donde se dio clic.
 */
patch(KanbanHeader.prototype, {
    setup() {
        super.setup();
        this.actionService = useService("action");
    },

    quickCreate(group) {
        if (this.group.resModel !== "crm.lead") {
            return super.quickCreate(group);
        }
        return this.actionService.doAction({
            type: "ir.actions.act_window",
            res_model: "crm.lead",
            views: [[false, "form"]],
            target: "current",
            context: this.group.context,
        });
    },
});
