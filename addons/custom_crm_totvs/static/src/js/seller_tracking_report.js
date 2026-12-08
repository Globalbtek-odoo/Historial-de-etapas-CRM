/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { download } from "@web/core/network/download";
import { MultiRecordSelector } from "@web/core/record_selectors/multi_record_selector";

const countFormatter = new Intl.NumberFormat("es-MX", { maximumFractionDigits: 2 });
const moneyFormatter = new Intl.NumberFormat("es-MX", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function toMonthValue(year, month) {
    return `${year}-${String(month).padStart(2, "0")}`;
}

export class SellerTrackingReport extends Component {
    static template = "custom_crm_totvs.SellerTrackingReport";
    static props = ["*"];
    static components = { MultiRecordSelector };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.ui = useService("ui");
        const today = new Date();
        this.maxMonth = toMonthValue(today.getFullYear(), today.getMonth() + 1);
        this.maxYear = today.getFullYear();
        this.state = useState({
            year: today.getFullYear(),
            month: today.getMonth() + 1,
            viewType: "weekly",
            monthsCount: 1,
            sellerIds: [],
            data: null,
            loading: true,
        });
        onWillStart(() => this.load());
    }

    get sellerDomain() {
        return [["custom_is_seller", "=", true]];
    }

    get monthValue() {
        return toMonthValue(this.state.year, this.state.month);
    }

    get isMonthly() {
        return this.state.viewType === "monthly";
    }

    get canGoNext() {
        return this.isMonthly ? this.state.year < this.maxYear : this.monthValue < this.maxMonth;
    }

    async load() {
        this.state.loading = true;
        this.state.data = await this.orm.call(
            "custom.seller.tracking.report",
            "get_report_data",
            [this.state.year, this.state.month, this.state.sellerIds, this.state.viewType, this.state.monthsCount]
        );
        this.state.loading = false;
    }

    async onSellersUpdate(sellerIds) {
        this.state.sellerIds = sellerIds;
        await this.load();
    }

    async setMonth(year, month) {
        if (toMonthValue(year, month) > this.maxMonth) {
            return;
        }
        this.state.year = year;
        this.state.month = month;
        await this.load();
    }

    onMonthInput(ev) {
        const [year, month] = (ev.target.value || "").split("-").map(Number);
        if (year && month) {
            this.setMonth(year, month);
        }
    }

    async onViewTypeChange(ev) {
        this.state.viewType = ev.target.value;
        if (!this.isMonthly && this.monthValue > this.maxMonth) {
            this.state.month = new Date().getMonth() + 1;
        }
        await this.load();
    }

    async onMonthsCountChange(ev) {
        this.state.monthsCount = parseInt(ev.target.value, 10) || 1;
        await this.load();
    }

    /** Índice global del periodo (para resaltar la semana o el mes en curso). */
    periodOffset(blockIndex) {
        return this.state.data.blocks
            .slice(0, blockIndex)
            .reduce((total, block) => total + block.periods.length, 0);
    }

    isCurrentPeriod(blockIndex, periodIndex) {
        return this.state.data.today_index === this.periodOffset(blockIndex) + periodIndex;
    }

    cellClass(value, extra = "") {
        return `${extra} ${Number(value) < 0 ? "text-danger" : ""}`.trim();
    }

    async setYear(year) {
        if (!year || year < 2000 || year > this.maxYear) {
            return;
        }
        this.state.year = year;
        await this.load();
    }

    onYearInput(ev) {
        this.setYear(parseInt(ev.target.value, 10));
    }

    shiftPeriod(delta) {
        if (this.isMonthly) {
            this.setYear(this.state.year + delta);
        } else {
            this.shiftMonth(delta);
        }
    }

    shiftMonth(delta) {
        const date = new Date(this.state.year, this.state.month - 1 + delta, 1);
        this.setMonth(date.getFullYear(), date.getMonth() + 1);
    }

    async onDownload() {
        this.ui.block();
        try {
            await download({
                url: "/custom_crm_totvs/seller_tracking/xlsx",
                data: {
                    year: this.state.year,
                    month: this.state.month,
                    view_type: this.state.viewType,
                    months_count: this.state.monthsCount,
                    seller_ids: this.state.sellerIds.join(","),
                },
            });
        } finally {
            this.ui.unblock();
        }
    }

    formatValue(value, isMoney) {
        if (value === null || value === undefined) {
            return "";
        }
        const number = Number(value) || 0;
        if (!number) {
            return isMoney ? "-" : "0";
        }
        if (!isMoney) {
            return countFormatter.format(number);
        }
        const symbol = this.state.data?.currency_symbol || "$";
        const formatted = `${symbol}${moneyFormatter.format(Math.abs(number))}`;
        return number < 0 ? `-${formatted}` : formatted;
    }

    /** Abre los registros que forman la celda (oportunidades, pedidos o facturas). */
    openRecords(seller, kpi, ids, columnLabel) {
        if (!ids || !ids.length) {
            return;
        }
        const model = kpi.model || "crm.lead";
        const views = model === "crm.lead"
            ? [[false, "list"], [false, "kanban"], [false, "form"]]
            : [[false, "list"], [false, "form"]];
        this.action.doAction({
            type: "ir.actions.act_window",
            name: `${seller.name} · ${kpi.kpi} · ${columnLabel}`,
            res_model: model,
            domain: [["id", "in", ids]],
            views,
            // Misma lista que "Mi flujo" (con la columna de cotizaciones).
            context: model === "crm.lead"
                ? { active_test: false, create: false, list_view_ref: "crm.crm_case_tree_view_oppor" }
                : { active_test: false, create: false },
            target: "current",
        });
    }

    periodLabel(blockIndex, periodIndex) {
        const block = this.state.data.blocks[blockIndex];
        const period = block.periods[periodIndex];
        return `${period.label}${period.range ? " (" + period.range + ")" : ""} ${block.label}`;
    }

    blockLabel(blockIndex, columnLabel) {
        return `${columnLabel} ${this.state.data.blocks[blockIndex].label}`;
    }

    formatPct(pct) {
        return pct === null || pct === undefined ? "n/a" : `${Math.round(pct)}%`;
    }
}

registry.category("actions").add("custom_crm_totvs.seller_tracking_report", SellerTrackingReport);
