#!/bin/bash
set -e

ODOO_BIN="/home/odoo/src/odoo/odoo-bin"
ODOO_CONF="/home/odoo/.config/odoo/odoo.conf"

echo "Installing Mexican Spanish (es_MX) language..."

$ODOO_BIN \
    --config "$ODOO_CONF" \
    --load-language es_MX \
    --stop-after-init

echo "Language es_MX installed successfully."
