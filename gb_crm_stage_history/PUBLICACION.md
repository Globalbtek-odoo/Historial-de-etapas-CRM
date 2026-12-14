# Guia para publicar el modulo en Odoo Apps

## 1. Instala y prueba el modulo

- Coloca la carpeta `gb_crm_stage_history` directamente en `custom-addons`.
- Reinicia Odoo y actualiza la lista de aplicaciones en modo desarrollador.
- Instala o actualiza Historial de etapas CRM.
- Repite la demostracion descrita en README.md, verificando el historial y el chatter.

## 2. Prepara el repositorio

- Crea un repositorio Git dedicado a tus aplicaciones Odoo.
- Crea o usa la rama `20.0`.
- Sube la carpeta del modulo con sus archivos, no el ZIP como unico archivo.
- Manten la estructura del modulo, incluyendo el manifiesto, el icono y
  `static/description/index.html`.
- Comprueba que todas las imagenes se visualicen correctamente y no incluyan
  informacion confidencial.

## 3. Configura el manifiesto

El manifiesto ya contiene el nombre, la version, el autor, la licencia, las
dependencias estandar y el archivo de portada. No se ha definido un precio:
sin precio, la aplicacion se ofrece como gratuita. Si deseas venderla, anade
los campos price y currency cuando hayas decidido el precio y la moneda (USD
o EUR). Conserva una licencia compatible con el codigo fuente original.

## 4. Registra la aplicacion

1. Entra a https://apps.odoo.com/apps/upload e inicia sesion.
2. Registra tu repositorio Git y la rama correspondiente a Odoo 20.
   Ejemplo de URL SSH: ssh://git@github.com/TU-USUARIO/TU-REPO#20.0
3. Si utilizas un repositorio privado, concede el acceso de lectura que
   solicita Odoo Apps en su guia oficial.
4. Espera el resultado del escaneo y verifica la ficha, version, portada,
   dependencias y descripcion.

## 5. Idioma de publicacion

Esta es la edicion completa solicitada en espanol: las imagenes contienen
capturas reales de Odoo 20 en espanol y el README y HTML tambien estan
en espanol. Odoo Apps exige una descripcion y capturas en ingles para publicar
en su tienda. No confundas el README con la ficha comercial: la tienda toma
la descripcion de static/description/index.html.

Para cumplir la politica, antes del envio a la tienda prepara una version
inglesa de la ficha y las capturas reales en una instancia con idioma ingles.
No necesitas cambiar la logica del modulo.

Reglas oficiales:
- https://apps.odoo.com/apps/vendor-guidelines
- https://apps.odoo.com/apps/upload
