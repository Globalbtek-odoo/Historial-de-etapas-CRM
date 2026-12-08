#!/usr/bin/env bash
# test_api.sh — Pruebas manuales de los endpoints de la integración TOTVS ↔ Odoo
# Uso: ./test_api.sh [base_url]
# Ejemplo: ./test_api.sh http://localhost:8069

set -euo pipefail

# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------

API_KEY="591cf167b551dd90c992a71092a2f71b3dfe4aba"
BASE_URL="${1:-https://domain.com}"              # Acepta URL como argumento o usa la de producción

BOLD='\033[1m'
GREEN='\033[0;32m'
RED='\033[0;31m'
CYAN='\033[0;36m'
RESET='\033[0m'

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

pass=0
fail=0

_curl_run() {
    local expected_prefix="$1"
    local label="$2"
    shift 2
    echo -e "\n${CYAN}${BOLD}▶ ${label}${RESET}"
    echo ""
    local http_code
    http_code=$(curl -s -o /tmp/_api_body.json -w "%{http_code}" "$@")
    local body
    body=$(cat /tmp/_api_body.json)

    if command -v jq &>/dev/null; then
        echo "$body" | jq .
    else
        echo "$body"
    fi

    if [[ "$http_code" =~ ^${expected_prefix} ]]; then
        echo -e "  ${GREEN}✔ HTTP ${http_code}${RESET}"
        ((pass++)) || true
    else
        echo -e "  ${RED}✘ HTTP ${http_code} (esperado ${expected_prefix}xx)${RESET}"
        ((fail++)) || true
    fi
}

# Espera respuesta 2xx
run() {
    _curl_run "2" "$@"
}

# Espera respuesta 4xx o 5xx (casos de error intencionados)
run_err() {
    local expected_code="$1"
    local label="$2"
    shift 2
    echo -e "\n${CYAN}${BOLD}▶ ${label}${RESET}"
    echo ""
    local http_code
    http_code=$(curl -s -o /tmp/_api_body.json -w "%{http_code}" "$@")
    local body
    body=$(cat /tmp/_api_body.json)

    if command -v jq &>/dev/null; then
        echo "$body" | jq .
    else
        echo "$body"
    fi

    if [[ "$http_code" == "$expected_code" ]]; then
        echo -e "  ${GREEN}✔ HTTP ${http_code} (error esperado)${RESET}"
        ((pass++)) || true
    else
        echo -e "  ${RED}✘ HTTP ${http_code} (esperado ${expected_code})${RESET}"
        ((fail++)) || true
    fi
}

H_AUTH="Authorization: Bearer ${API_KEY}"
H_JSON="Content-Type: application/json"

# ---------------------------------------------------------------------------
# INT-002 — Productos
# ---------------------------------------------------------------------------

echo -e "\n${BOLD}════════════════════════════════════════"
echo -e " INT-002 · Productos"
echo -e "════════════════════════════════════════${RESET}"

run "POST /product — crear/actualizar producto" \
    -X POST "${BASE_URL}/api/v1/custom/product" \
    -H "${H_AUTH}" \
    -H "${H_JSON}" \
    -d '{
        "product_name": "Refrigerador exhibidor comercial",
        "product_code": "P-REF-COCA-001",
        "barcode": "7501234567890",
        "internal_description": "Refrigerador exhibidor para punto de venta",
        "sales_description": "Refrigerador exhibidor vertical, marca Coca-Cola",
        "purchase_description": "Solicitar garantía vigente",
        "product_type": "consu",
        "category_name": "Equipos Comerciales / Refrigeradores",
        "sales_uom_name": "Pieza",
        "purchase_uom_name": "Pieza",
        "sales_price": 18500.0,
        "cost": 14000.0,
        "currency_code": "MXN",
        "sales_tax_names": ["IVA 16%"],
        "purchase_tax_names": ["IVA 16%"],
        "can_be_sold": true,
        "can_be_purchased": true,
        "vendor_code": "VEND-COCA-001",
        "tracking": "serial",
        "unspsc_code": "24131500",
        "tax_object_code": "02",
        "active": true,
        "custom_CRM_product_code": "CRM-REF-001",
        "custom_vendor_code": "VEND-COCA-001",
        "custom_vendor_product_code": "COCA-REF-450L",
        "custom_brand_code": "COCA",
        "custom_brand_name": "Coca-Cola",
        "custom_part_number": "REF-450L-RED",
        "custom_vendor_cost_currency": "MXN",
        "custom_vendor_unit_cost": 14000.0,
        "custom_vendor_lead_time_days": 21,
        "custom_sku_status": "active",
        "custom_duplicate_validation_key": "VEND-COCA-001",
        "custom_technical_sheet_status": "received",
        "custom_technical_sheet_url": "https://files.demo.com/fichas/ref-450l.pdf"
    }'

run "GET /product/{product_code} — consultar producto" \
    -X GET "${BASE_URL}/api/v1/custom/product/P-REF-COCA-001" \
    -H "${H_AUTH}"

run "PUT /product/{product_code} — actualizar producto" \
    -X PUT "${BASE_URL}/api/v1/custom/product/P-REF-COCA-001" \
    -H "${H_AUTH}" \
    -H "${H_JSON}" \
    -d '{
        "product_code": "P-REF-COCA-001",
        "sales_price": 19500.0,
        "cost": 14500.0,
        "custom_vendor_unit_cost": 14500.0,
        "custom_sku_status": "active",
        "active": true
    }'

run "POST /product — mínimo requerido (product_name + product_code)" \
    -X POST "${BASE_URL}/api/v1/custom/product" \
    -H "${H_AUTH}" \
    -H "${H_JSON}" \
    -d '{"product_name": "Producto mínimo", "product_code": "P-MIN-001"}'

run_err 401 "GET /product — error 401 sin API Key" \
    -X GET "${BASE_URL}/api/v1/custom/product/P-REF-COCA-001"

# ---------------------------------------------------------------------------
# Almacenes
# ---------------------------------------------------------------------------

echo -e "\n${BOLD}════════════════════════════════════════"
echo -e " Almacenes"
echo -e "════════════════════════════════════════${RESET}"

run "POST /warehouse — crear/actualizar almacén" \
    -X POST "${BASE_URL}/api/v1/custom/warehouse" \
    -H "${H_AUTH}" \
    -H "${H_JSON}" \
    -d '{
        "warehouse_name": "CEDIS Norte",
        "warehouse_code": "CDN",
        "company_code": "CRM",
        "address_code": "C-CRM-CDN-001",
        "active": true,
        "custom_warehouse_erp_code": "ALM-CDN-001",
        "custom_warehouse_type": "distribution_center",
        "custom_region": "Norte"
    }'

run "GET /warehouse/{warehouse_code} — consultar almacén" \
    -X GET "${BASE_URL}/api/v1/custom/warehouse/CDN" \
    -H "${H_AUTH}"

run "PUT /warehouse/{warehouse_code} — actualizar almacén" \
    -X PUT "${BASE_URL}/api/v1/custom/warehouse/CDN" \
    -H "${H_AUTH}" \
    -H "${H_JSON}" \
    -d '{
        "warehouse_name": "CEDIS Norte Ampliado",
        "warehouse_code": "CDN",
        "company_code": "CRM",
        "active": true,
        "custom_warehouse_erp_code": "ALM-CDN-001",
        "custom_warehouse_type": "distribution_center",
        "custom_region": "Norte"
    }'

run "POST /warehouse — mínimo requerido (warehouse_name + warehouse_code + company_code)" \
    -X POST "${BASE_URL}/api/v1/custom/warehouse" \
    -H "${H_AUTH}" \
    -H "${H_JSON}" \
    -d '{"warehouse_name": "Almacén mínimo", "warehouse_code": "MIN", "company_code": "CRM"}'

# ---------------------------------------------------------------------------
# INT-001 — Clientes
# ---------------------------------------------------------------------------

echo -e "\n${BOLD}════════════════════════════════════════"
echo -e " INT-001 · Clientes"
echo -e "════════════════════════════════════════${RESET}"

run "POST /customer — crear/actualizar cliente" \
    -X POST "${BASE_URL}/api/v1/custom/customer" \
    -H "${H_AUTH}" \
    -H "${H_JSON}" \
    -d '{
        "customer_name": "Walmart México S.A. de C.V.",
        "customer_code": "C-WALMART-001",
        "tax_id": "WME920501ABC",
        "fiscal_regime_code": "601",
        "company_type": "company",
        "street": "Av. Universidad 936",
        "street2": "Santa Cruz Atoyac",
        "city": "Ciudad de México",
        "state_code": "CMX",
        "zip": "03310",
        "country_code": "MX",
        "email": "compras@walmart.com.mx",
        "phone": "5550000000",
        "mobile": "5512345678",
        "website": "https://www.walmartmexico.com",
        "parent_customer_code": "GRP-WALMART-MX",
        "salesperson_code": "carlos.lopez@CRM.com",
        "sales_team_name": "Ventas Norte",
        "is_customer": true,
        "is_vendor": false,
        "tags": ["Retail", "Cliente Estratégico"],
        "payment_term_name": "30 días",
        "receivable_account_code": "105.01",
        "payable_account_code": "201.01",
        "active": true,
        "custom_customer_code": "C8928",
        "custom_customer_account_status": "active",
        "custom_customer_type": "proyectos_comercial",
        "custom_customer_ranking": "A",
        "custom_blacklist_status": "clear",
        "custom_blacklist_reason": null,
        "custom_credit_line_amount": 250000.0,
        "custom_credit_status": "approved",
        "custom_corporate_group_code": "GC-AVALANZ",
        "custom_customer_relation_type": "final_consumer",
        "custom_final_customer_code": null,
        "custom_sales_history_summary": "Ventas 2025: $1.8M, 6 proyectos",
        "custom_requires_salesperson_reassignment": false,
        "custom_last_quote_date": "2026-04-15"
    }'

run "GET /customer/{customer_code} — consultar cliente" \
    -X GET "${BASE_URL}/api/v1/custom/customer/C-WALMART-001" \
    -H "${H_AUTH}"

run "PUT /customer/{customer_code} — actualizar cliente" \
    -X PUT "${BASE_URL}/api/v1/custom/customer/C-WALMART-001" \
    -H "${H_AUTH}" \
    -H "${H_JSON}" \
    -d '{
        "customer_code": "C-WALMART-001",
        "custom_customer_account_status": "inactive",
        "custom_credit_status": "suspended",
        "custom_credit_line_amount": 100000.0,
        "active": true
    }'

run "POST /customer — mínimo requerido (customer_name + customer_code)" \
    -X POST "${BASE_URL}/api/v1/custom/customer" \
    -H "${H_AUTH}" \
    -H "${H_JSON}" \
    -d '{"customer_name": "Cliente mínimo", "customer_code": "C-MIN-001"}'

# ---------------------------------------------------------------------------
# INT-007 — Condiciones de pago
# ---------------------------------------------------------------------------

echo -e "\n${BOLD}════════════════════════════════════════"
echo -e " INT-007 · Condiciones de Pago"
echo -e "════════════════════════════════════════${RESET}"

run "POST /payment-term — crear/actualizar condición de pago" \
    -X POST "${BASE_URL}/api/v1/custom/payment-term" \
    -H "${H_AUTH}" \
    -H "${H_JSON}" \
    -d '{
        "payment_term_name": "30 días",
        "company_code": "CRM",
        "active": true,
        "note": "Pago a 30 días naturales",
        "display_on_invoice": true,
        "lines": [
            {
                "value_type": "percent",
                "value_amount": 100,
                "delay_type": "days_after",
                "days": 30,
                "days_next_month": 0
            }
        ]
    }'

run "GET /payment-term/{payment_term_name} — consultar condición de pago" \
    -X GET "${BASE_URL}/api/v1/custom/payment-term/30%20d%C3%ADas" \
    -H "${H_AUTH}"

run "PUT /payment-term/{payment_term_name} — actualizar condición de pago" \
    -X PUT "${BASE_URL}/api/v1/custom/payment-term/30%20d%C3%ADas" \
    -H "${H_AUTH}" \
    -H "${H_JSON}" \
    -d '{
        "company_code": "CRM",
        "note": "Pago a 30 días naturales — actualizado",
        "lines": [
            {
                "value_type": "percent",
                "value_amount": 50,
                "delay_type": "days_after",
                "days": 15,
                "days_next_month": 0
            },
            {
                "value_type": "balance",
                "value_amount": 0,
                "delay_type": "days_after",
                "days": 30,
                "days_next_month": 0
            }
        ]
    }'

run "POST /payment-term — mínimo requerido (payment_term_name + company_code)" \
    -X POST "${BASE_URL}/api/v1/custom/payment-term" \
    -H "${H_AUTH}" \
    -H "${H_JSON}" \
    -d '{"payment_term_name": "Contado", "company_code": "CRM"}'

# ---------------------------------------------------------------------------
# Resumen
# ---------------------------------------------------------------------------

echo -e "\n${BOLD}════════════════════════════════════════${RESET}"
echo -e " Resultado: ${GREEN}${pass} pasaron${RESET}  ${RED}${fail} fallaron${RESET}"
echo -e "${BOLD}════════════════════════════════════════${RESET}\n"

[[ $fail -eq 0 ]]
