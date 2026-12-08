import json
import re

from odoo import models, fields, api


class CustomLog(models.Model):
    _name = 'custom.log'
    _description = 'Log de peticiones personalizadas'

    custom_url = fields.Text(string="Url")
    custom_request = fields.Text(string="Petición")
    custom_response = fields.Text(string="Respuesta")
    custom_datetime = fields.Datetime(string="Fecha solicitud")
    custom_user_id = fields.Many2one("res.users", string="Usuario")

    @api.model
    def _mask_api_key(self, request_data):
        """
        Oculta api-key / Authorization antes de guardar la petición en logs.
        Soporta dict anidado, list, JSON string o texto plano.
        """

        if not request_data:
            return request_data

        sensitive_keys = [
            "api-key",
            "apikey",
            "api_key",
            "x-api-key",
            "authorization",
        ]

        def sanitize(value):
            if isinstance(value, dict):
                sanitized = {}

                for key, val in value.items():
                    if str(key).lower() in sensitive_keys:
                        sanitized[key] = "****"
                    else:
                        sanitized[key] = sanitize(val)

                return sanitized

            if isinstance(value, list):
                return [sanitize(item) for item in value]

            return value

        if isinstance(request_data, dict):
            sanitized = sanitize(request_data)
            return json.dumps(sanitized, ensure_ascii=False, default=str)

        if isinstance(request_data, str):
            try:
                parsed = json.loads(request_data)

                if isinstance(parsed, (dict, list)):
                    sanitized = sanitize(parsed)
                    return json.dumps(sanitized, ensure_ascii=False, default=str)

            except Exception:
                pass

            masked = re.sub(
                r'(?i)(api-key|apikey|api_key|x-api-key|authorization)(["\']?\s*[:=]\s*["\']?)(bearer\s+)?[^,"\'}\s&]+',
                r'\1\2****',
                request_data
            )

            return masked

        return str(request_data)

    @api.model
    def create_log(self, custom_url=None, custom_request=None, custom_response=None, custom_user_id=False):
        """
        Crea un log de petición/respuesta de API.
        Solo registra si el parámetro custom_crm_totvs.log_enabled está activo.
        """

        enabled = self.env['ir.config_parameter'].sudo().get_param(
            'custom_crm_totvs.log_enabled', 'False'
        )
        if enabled != 'True':
            return False

        if isinstance(custom_response, (dict, list)):
            custom_response = json.dumps(custom_response, ensure_ascii=False, default=str)

        return self.sudo().create({
            "custom_url": custom_url,
            "custom_request": self._mask_api_key(custom_request),
            "custom_response": custom_response,
            "custom_datetime": fields.Datetime.now(),
            "custom_user_id": custom_user_id or False,
        })