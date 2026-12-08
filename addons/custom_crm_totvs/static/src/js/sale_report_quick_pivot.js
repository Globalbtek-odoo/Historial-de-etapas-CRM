/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { PivotRenderer } from "@web/views/pivot/pivot_renderer";

const SALE_REPORT_QUICK_PIVOTS = [
    {
        label: "Histórico de ventas",
        colGroupBys: ["date:year"],
        rowGroupBys: ["custom_business_group_id", "partner_id"],
        measures: ["price_subtotal"],
    },
    {
        label: "Reporte de seguimiento semanal por agente (vendedor)",
        colGroupBys: ["date:week"],
        rowGroupBys: ["user_id", "state", "custom_project_installation_date:week"],
        measures: ["price_subtotal"],
    },
    {
        label: "Rastreo por vendedor",
        colGroupBys: ["date:month"],
        rowGroupBys: ["state", "user_id", "custom_customer_type"],
        measures: ["price_subtotal"],
    },
];

const CRM_FORECAST_QUICK_PIVOTS = [
    {
        label: "Seguimiento de vendedores",
        clientAction: "custom_crm_totvs.seller_tracking_report",
    },
];

patch(PivotRenderer.prototype, {
    get quickPivots() {
        const { resModel } = this.model.metaData;
        if (resModel === "sale.report") {
            return SALE_REPORT_QUICK_PIVOTS;
        }
        // Solo CRM > Reportes > Pronóstico trae forecast_field en el contexto
        if (resModel === "crm.lead" && this.model.searchParams?.context?.forecast_field) {
            return CRM_FORECAST_QUICK_PIVOTS;
        }
        return [];
    },

    /**
     * Reemplaza los ejes del pivote y recarga con todos los niveles
     * desplegados (_loadData subdivide por todas las secciones de
     * fullRowGroupBys/fullColGroupBys).
     */
    async onQuickPivotSelected(quickPivot) {
        if (quickPivot.clientAction) {
            return this.env.services.action.doAction({
                type: "ir.actions.client",
                tag: quickPivot.clientAction,
                name: quickPivot.label,
            });
        }
        const { rowGroupBys, colGroupBys, measures } = quickPivot;
        const model = this.model;
        const metaData = model._buildMetaData({
            rowGroupBys,
            colGroupBys,
            activeMeasures: measures,
            expandedRowGroupBys: [],
            expandedColGroupBys: [],
            sortedColumn: null,
        });
        await model._loadData({ metaData, data: model.data }, false);
        model.notify();
    },
});
