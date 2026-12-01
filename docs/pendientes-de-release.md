# Pendientes de release

Lo que una release deja dicho para otra. Se borra la línea al hacerlo.

- **Exigir el TLS hacia Postgres (auditoría v2, V-02).** Tras desplegar la release que trae
  `DB_SSLMODE`, poner `DB_SSLMODE=require` en las variables del servicio de la API en Render.
  Si el despliegue que eso dispara falla, Render sigue con la versión anterior: quitar la
  variable. Comprobar en el log de arranque «TLS hacia PostgreSQL exigido».
- **Quitar la cookie de refresh vieja (auditoría v2, V-08, ADR-056).** En la primera release
  que salga 8 días o más después de la que trae las cookies `__Host-`: quitar de
  `read_refresh_token` la rama que acepta `refresh_token` del dominio padre, y de las funciones
  de poner y borrar las cookies, `_borra_la_vieja`. Antes, mirar en los logs que «Legacy refresh
  cookie accepted» ya no sale. Mientras exista, un subdominio hermano puede colar su refresh a
  un navegador sin sesión nueva.
- **Dar de alta en Google la dirección de vuelta de la app (ADR-058).** Antes de publicar
  el front y la app que mandan `from_app`: en la consola de Google Cloud, en el cliente
  OAuth, añadir a «Authorized redirect URIs» `https://www.comebackgolf.com/auth/google/app-callback`
  (una por cada front que tenga la suya de `/auth/google/callback`). Sin ella, o con ella
  mal escrita, entrar con Google desde la app acaba en la página de error
  `redirect_uri_mismatch` de Google antes de llegar a la API: no deja nada en los logs. El
  aviso «Google token exchange failed (from_app=True)» es otro caso: Google ya dio el
  código y rechaza el canje, porque la dirección que calcula la API no es la que usó el
  front.
- **Comprobar en PRO las cookies `__Host-` (V-08).** Tras la release, en el navegador (y en el
  iPhone): que la API pone `__Host-access_token` y `__Host-refresh_token` sin Domain, y que
  `access_token` y `refresh_token` del dominio padre desaparecen tras el primer refresco.

- **Partidas rápidas «tiradas por todos» que nadie borra.** La regla se mira al pulsar la
  papelera y al BORRAR una cuenta. No al DESACTIVARLA: si Ana tiró una partida, Bea no, y luego
  se desactiva la cuenta de Bea, la partida ya cumple la regla pero se queda guardada hasta que
  la cuenta de Bea se borre. Decidir si se mira también al desactivar (Agustín pidió solo el
  borrado, 26 nov 2026).
- **El «campo nuevo» que hereda una partida tirada.** Al borrar una partida, su «campo nuevo»
  pasa a la vuelta más antigua que le quede al jugador en ese campo, aunque esa sea una partida
  que él tiene en la papelera: el logro existe pero no lo ve nadie. Decidir si debe saltársela.
