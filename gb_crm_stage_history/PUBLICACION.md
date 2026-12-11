# Guía para publicar el módulo en Odoo Apps

## 1. Instala y prueba el módulo

- Coloca la carpeta `gb_crm_stage_history` directamente en `custom-addons`.
- Reinicia Odoo y actualiza la lista de aplicaciones en modo desarrollador.
- Instala o actualiza Historial de etapas CRM.
- Repite la demostración descrita en README.md, verificando el historial y el chatter.

## 2. Prepara el repositorio

- Crea un repositorio Git dedicado a tus aplicaciones Odoo.
- Crea o usa la rama `20.0`.
- Sube la carpeta del módulo con sus archivos, no el ZIP como único archivo.
- Mantén la estructura del módulo, incluyendo el manifiesto, el icono y
  `static/description/index.html`.
- Comprueba que todas las imágenes se visualicen correctamente y no incluyan
  información confidencial.

## 3. Configura el manifiesto

El manifiesto ya contiene el nombre, la versión, el autor, la licencia, las
dependencias estándar y el archivo de portada. No se ha definido un precio:
sin precio, la aplicación se ofrece como gratuita. Si deseas venderla, añade
los campos price y currency cuando hayas decidido el precio y la moneda (USD
o EUR). Conserva una licencia compatible con el código fuente original.

## 4. Registra la aplicación

1. Entra a https://apps.odoo.com/apps/upload e inicia sesión.
2. Registra tu repositorio Git y la rama correspondiente a Odoo 20.
   Ejemplo de URL SSH: ssh://git@github.com/TU-USUARIO/TU-REPO#20.0
3. Si utilizas un repositorio privado, concede el acceso de lectura que
   solicita Odoo Apps en su guía oficial.
4. Espera el resultado del escaneo y verifica la ficha, versión, portada,
   dependencias y descripción.

## 5. Idioma de publicación

Esta es la edición completa solicitada en español: las imágenes contienen
capturas reales de Odoo 20 en español y el README y HTML también están
en español. Odoo Apps exige una descripción y capturas en inglés para publicar
en su tienda. No confundas el README con la ficha comercial: la tienda toma
la descripción de static/description/index.html.

Para cumplir la política, antes del envío a la tienda prepara una versión
inglesa de la ficha y las capturas reales en una instancia con idioma inglés.
No necesitas cambiar la lógica del módulo.

Reglas oficiales:
- https://apps.odoo.com/apps/vendor-guidelines
- https://apps.odoo.com/apps/upload
