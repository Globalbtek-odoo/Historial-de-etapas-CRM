import logging

from odoo import models

_logger = logging.getLogger(__name__)


class ProjectTaskCustom(models.Model):
    _inherit = 'project.task'

    def write(self, vals):
        res = super().write(vals)

        if 'stage_id' not in vals:
            return res
        if self.env.context.get('totvs_project_sync_applying'):
            return res

        projects = self.mapped('project_id').filtered('custom_project_code')
        for project in projects:
            project._call_conn_43_project_update()

        return res
