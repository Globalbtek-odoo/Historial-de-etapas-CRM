### **Confirmación en ventas**

**Ruta: Ventas > Ordenes > Cotizaciones > editar registro que sea "Cotización" o "Cotización enviada"**



Cambio: 

Cuando se le de clic al botón "Confirmar", revisar que tenga lleno: 

* Dirección de factura
* Forma de pago
* Política de pago
* Uso
* Términos de pago



En el chatter de ese registro debe estar adjunto al menos 1 archivo (de cualquier tipo: imagen/pdf/etc.), que en teoría es el documento de orden de compra que mandó el cliente. 

En caso de que no cumpla con la lista anterior; no deje confirmar esa venta (se siga quedando con estatus: "Cotización" o "Cotización enviada") y se le muestre el siguiente mensaje: 

Mensaje: "Para confirmar la venta se requiere llenar la información fiscal y adjuntar el archivo de orden de compra del cliente".





### Productos con SKU

**Ruta: Ventas > Productos > Productos > editar registro**



Cambio: 

El nombre del label (traducción): "Referencia" cambiarlo por "SKU" 





### Venta-CRM - cotización creada, cambio de estatus en CRM

**Ruta: CRM > Ventas > Mi flujo > editar algún registro del crm (oportunidad) > clic "Nueva cotización"**



Cambio: 

Al crear al menos una cotización, desde la oportunidad del crm, automáticamente cambie el estatus de la oportunidad del CRM a etapa: "Cotización a cliente".



### Ventas - cotización - cualquier cambio volver a ciclo de aprobación

**Ruta: Ventas > Órdenes > Cotizaciones**



Cambio: 

Si la cotización ya estaba "aprobada" y el usuario final (vendedor) hace cualquier modificación y le da en guardar: 

La cotización vuelva a entrar al ciclo de aprobación: ocultar botón de "Confirmar" y volver a habilitar el botón "Solicitar aprobación" (para que el vendedor pueda solicitar de nuevo aprobación).

Si la cotización está ligada a una oportunidad del CRM, entonces esa oportunidad del CRM, cambiar a etapa "En aprobación".





### Ventas - cotización - dato de cuántas veces se mandó a aprobación

**Ruta: Ventas > Órdenes > Cotizaciones**



Cambio: 

Al editar un registro de cotización: en el chatter abajo de los botones "Enviar mensaje / Registrar una nota / Actividad", agregar la siguiente info: 

"Ciclos de recotización: XYZ"

El cálculo lo puedes sacar del chatter, revisando cuántas veces se mandó a aprobación. 

En la tabla donde vienen todas las cotizaciones: del lado derecho agregar la columna "Ciclos de recotización" y en esa columna las celdas sean numerico, de la cantidad de aprobaciones que se hicieron. 





### Venta-CRM - venta confirmada, cambio de estatus en CRM

**Ruta: CRM > Ventas > Mi flujo > editar algún registro del crm (oportunidad) >  en la cotización asociada > confirmar venta**



Cambio: 

Al confirmar al menos una cotización, desde la oportunidad del crm, automáticamente cambie el estatus de la oportunidad del CRM a etapa: "Ganado".



### CRM - Cotizaciones - autocompletar las siguientes

**Ruta: CRM > Ventas > Mi flujo > editar algún registro del crm (oportunidad) >  clic en "Nueva cotización"**



Cambio:

Venga un select que se llame "Autocompletar" allí vengan otras cotizaciones/ventas que se le han hecho a ese cliente (como aún no se llena ninguna info. tomar el cliente/contacto de la oportunidad del CRM). 

Al seleccionar una opción, llene automáticamente todo igual (condiciones de venta/pago/lineas de la orden/etc.), excepto el folio de cotización/venta que asigna odoo (Ej. S0001).

Funcionalidad similar al de Contabilidad > Proveedores > Facturas > Editar registro > Autocompletar 



Nota: 



Todo lo que tenga que ver de hacer "solo lectura", hacerlo readonly, pero que con odoo studio todavía podamos quitarle esa regla, por si se necesita hacer un demo rápido. 

