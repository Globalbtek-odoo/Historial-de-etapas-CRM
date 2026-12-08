# Instrucciones para usar las conexiones al middleware

## Odoo.sh
En Odoo.sh se debe de acceder a lps parámetros en modo desarrollador para configurar credenciales:
```
(Modo Desarrollador) Ajustes -> Técnico -> Parámetros -> Parámetros del sistema
```

Una vez dentro las credenciales que se deben de configurar son las siguientes:
- totvs_middleware.user : Usuario.
- totvs_middleware.password : Contraseña.
- totvs_middleware.mock_mode = false : Esto es para usar los endpoints/conexiones reales.