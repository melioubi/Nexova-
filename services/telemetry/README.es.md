# Telemetría técnica

## Generar al menos 20 eventos reales en Supabase

1. En Supabase abre tu proyecto y entra en **SQL Editor**. Si `public.telemetry_events` ya existe, comprueba que tenga las columnas `timestamp` (`timestamptz`), `event_type` (`text`) y `tags` (`jsonb`); no borres datos existentes. Si no existe, ejecuta:

   ```sql
   create table if not exists public.telemetry_events (
     id uuid primary key default gen_random_uuid(),
     timestamp timestamptz not null,
     service text not null,
     event_type text not null,
     level text not null default 'info',
     value numeric,
     message text,
     tags jsonb not null default '{}'::jsonb
   );
   create index if not exists telemetry_events_type_timestamp_idx
     on public.telemetry_events (event_type, timestamp);
   alter table public.telemetry_events enable row level security;
   ```

   RLS impide el acceso directo desde clientes sin políticas. La conexión PostgreSQL privada de la API debe tener permisos de lectura, inserción y uso de la secuencia; no publiques la contraseña ni la clave de servicio.

2. En la raíz del proyecto configura en tu `.env` existente `DATABASE_URL` con la conexión PostgreSQL del proyecto Supabase, obtenida en **Connect**. Usa el pooler compatible con tu red; reemplaza la contraseña por la real y codifica caracteres especiales en la URL. Añade `TELEMETRY_ENABLED=true`. No compartas el archivo ni sus secretos. Esta conexión también es la del inventario: comprueba que apuntes al proyecto correcto.

3. Desde la raíz ejecuta `docker compose up -d --build --wait`. El backoffice está en `http://localhost:3001/login`; en Codespaces abre el enlace privado del puerto 3001. La configuración de la cuenta demo está en el `.env` de la raíz, solo para desarrollo. En otros despliegues utiliza tu propia cuenta.

4. En el backoffice intenta iniciar sesión una vez con una contraseña incorrecta y después inicia sesión correctamente. Navega varias veces por inventario y proveedores, usa filtros y realiza algunas operaciones de negocio autorizadas, por ejemplo entradas o salidas de inventario. Cada solicitud genera un `http_request`; los logins generan además un evento de autenticación y las escrituras exitosas un `business_action`. No se registran contraseñas, tokens, correos ni cuerpos de solicitudes. Usa datos de prueba y no modifiques información real sin autorización.

5. En el SQL Editor verifica los datos recientes:

   ```sql
   select event_type, count(*) as cantidad
   from public.telemetry_events
   group by event_type order by event_type;

   select timestamp, event_type, tags
   from public.telemetry_events
   order by timestamp desc limit 30;
   ```

   La suma debe ser al menos 20 e incluir `user_login_failed` y `business_action`. Si faltan eventos, continúa navegando o ejecutando acciones reales. Si no aparece ninguno, revisa `TELEMETRY_ENABLED`, la conexión y `docker compose logs backend` sin publicar secretos. Las escrituras de telemetría son opcionales: un fallo se registra en el log y no bloquea la operación.

6. El reporte está restringido a administradores. Una cuenta nueva no es administradora automáticamente. Usa una cuenta `admin` existente o solicita al operador autorizado que le asigne ese rol en TinyDB. Inicia sesión en `http://localhost:8000/docs` mediante **Authorize**, abre `GET /telemetry/report` y pulsa **Try it out**. Sin fechas se muestran los últimos siete días, con el fin redondeado al minuto UTC; para una ventana explícita usa, por ejemplo, `2026-01-01T00:00:00Z` y `2026-01-08T00:00:00Z` (inicio inclusivo, fin exclusivo).

  Si todavía no hay administrador, un operador autorizado puede promover una cuenta existente desde la terminal del servidor. Ejecuta el siguiente comando y escribe el correo cuando se solicite; no introduce ni muestra contraseñas:

  ```bash
  docker compose exec -it backend python -c 'from api.db import get_users_db; from tinydb import Query; email=input("Correo de la cuenta existente: ").strip().lower(); db=get_users_db(); user=db.get(Query().email == email); assert user is not None, "Cuenta no encontrada"; db.update({"role": "admin"}, Query().id == user["id"]); db.close(); print("Rol admin asignado")'
  ```

## Catálogo y métricas

| Evento | Origen | Campos en tags |
| --- | --- | --- |
| `http_request` | Solicitud HTTP | ruta parametrizada, método, estado y duración |
| `user_login_failed` / `user_login_succeeded` | Intento de login | ruta, método, estado y duración |
| `business_action` | Escritura exitosa de inventario, proveedores o dominios | ruta, método, estado y duración |

`events_per_day` agrupa volumen por día UTC y tipo; `error_rate_by_type` calcula la proporción de respuestas HTTP con estado >= 400 por ruta; `auth_failure_rate` divide logins fallidos por intentos diarios. Los resultados se almacenan en memoria 60 segundos por ventana y por proceso; cambios externos pueden tardar ese tiempo en aparecer. El endpoint no ofrece el dashboard opcional.

## Entrega

El PR debe titularse `feat: telemetry report endpoint` y explicar las tres métricas anteriores, indicar que se implementó la métrica de autenticación pero no el dashboard opcional, e incluir una muestra **real** del JSON obtenida tras completar los pasos anteriores. No incluyas tokens ni datos sensibles.