/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { FormController } from "@web/views/form/form_controller";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";

patch(FormController.prototype, {
    setup() {
        super.setup(...arguments);
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.action = useService("action");
    },

    async beforeExecuteActionButton(clickParams) {
        const model = this.model?.root?.resModel || "";
        const method = clickParams?.name || "";

        const geoMethods = {
            action_open_checkin_geo:  "action_do_checkin",
            action_open_checkout_geo: "action_do_checkout",
        };

        if (model === "calendar.event" && geoMethods[method]) {
            await this._executeWithGeo(geoMethods[method]);
            return false;
        }

        return super.beforeExecuteActionButton(clickParams);
    },

    async _executeWithGeo(serverMethod) {
        const resId = this.model?.root?.resId;
        if (!resId) return;

        let lat = 0.0, lng = 0.0;

        try {
            const pos = await new Promise((resolve, reject) =>
                navigator.geolocation.getCurrentPosition(resolve, reject, {
                    enableHighAccuracy: true,
                    timeout: 10000,
                })
            );
            lat = pos.coords.latitude;
            lng = pos.coords.longitude;
        } catch (e) {
            this.notification.add(
                _t("Sin ubicación, se guardará con coordenadas (0, 0)."),
                { type: "warning" }
            );
        }

        const action = await this.orm.call(
            "calendar.event",
            serverMethod,
            [[resId], lat, lng],
        );

        // Recarga el form
        await this.model.root.load();
        this.render(true);

        // Abre el wizard con onClose para recargar al cerrar
        if (action && action.type === 'ir.actions.act_window') {
            await this.action.doAction({
                type: 'ir.actions.act_window',
                name: action.name,
                res_model: action.res_model,
                view_mode: 'form',
                views: [[false, 'form']],
                target: 'new',
                context: action.context || {},
            }, {
                onClose: async () => {
                    await this.model.root.load();
                    this.render(true);
                },
            });
        }
    },
});