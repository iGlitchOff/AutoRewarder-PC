# AutoRewarder PC

AutoRewarder PC es la aplicación de Windows que centraliza las búsquedas y tareas de Microsoft Rewards desde una interfaz gráfica. También puede coordinarse con la aplicación móvil para enviar comandos, consultar el estado del teléfono y ejecutar las búsquedas móviles disponibles.

> Versión documentada: **4.4.12**<br>
> Repositorio de esta distribución: [iGlitchOff/AutoRewarder-PC](https://github.com/iGlitchOff/AutoRewarder-PC)

## Qué hace

La aplicación permite:

- Ejecutar búsquedas de Bing para PC y móvil con cantidades configurables.
- Administrar una o varias cuentas de Microsoft Rewards, cada una con su propio perfil de Edge.
- Ejecutar tareas diarias, check-in, noticias y actividades disponibles en Rewards.
- Ejecutar tareas de Visual Search cuando Microsoft las ofrece.
- Consultar puntos actuales, actividad, historial de búsquedas y resultados de cada ejecución.
- Consultar la hora del último saldo leído y actualizarlo manualmente desde Estadísticas.
- Vincular un teléfono Android mediante QR o código manual.
- Enviar al teléfono acciones como iniciar búsquedas, detener una ejecución y abrir Bing o Edge.
- Consultar actualizaciones de PC y móvil desde la propia aplicación.
- Ejecutarse de forma visible o con el navegador oculto, según la configuración elegida.
- Programar ejecuciones automáticas y arrancar con Windows si el usuario lo activa.

AutoRewarder no crea puntos ni modifica el saldo directamente. Abre los servicios de Microsoft y registra el resultado que el sitio devuelve. Microsoft puede cambiar límites, tareas, diseños, requisitos regionales o criterios de actividad en cualquier momento.

## Descarga

La versión recomendada se descarga desde la sección de releases:

1. Abre [Releases de AutoRewarder PC](https://github.com/iGlitchOff/AutoRewarder-PC/releases).
2. Entra en la versión que quieras instalar.
3. Descarga `AutoRewarder.Windows.Portable.vX.Y.Z.zip` para la versión portable o `AutoRewarder.Windows.vX.Y.Z.zip` para la versión normal.
4. Comprueba que el archivo pertenece al repositorio `iGlitchOff/AutoRewarder-PC`.
5. Si Windows o el antivirus muestran una advertencia, revisa el origen y la suma SHA-256 publicada antes de continuar.

No descargues ejecutables desde enlaces de terceros ni sustituyas archivos dentro de `C:\Program Files\AutoRewarder` sin guardar antes una copia de seguridad.

## Instalación portable

La versión portable no necesita un instalador tradicional. El programa se ejecuta desde la carpeta donde se extrae.

1. Descarga el ZIP de la release.
2. Crea una carpeta propia, por ejemplo `C:\Apps\AutoRewarder`.
3. Extrae todo el contenido del ZIP en esa carpeta.
4. Ejecuta `AutoRewarder-Portable.exe`.
5. Si Windows muestra SmartScreen, verifica que descargaste la release oficial antes de elegir **Más información** y continuar.

La configuración no se guarda necesariamente dentro del ZIP. En Windows se guarda normalmente en:

```text
C:\Users\<usuario>\AppData\Local\AutoRewarder
```

Si junto al ejecutable ya existe una carpeta `config`, esa instalación guarda ahí sus datos. Conserva ese directorio y el de AppData para mantener cuentas, perfiles e historial.

## Recuperación manual del actualizador

La versión 4.4.10 incluye los cambios de 4.6.0 y corrige la numeración para seguir la [base 4.4 de Safarsin](https://github.com/safarsin/AutoRewarder/releases/tag/v4.4). Si usas 4.5.0 a 4.5.19 o 4.6.0, instala el ZIP una vez siguiendo estos pasos. Esas versiones solo detectan números mayores. Para recibir actualizaciones sin permisos de administrador, usa la carpeta de usuario <code>%LOCALAPPDATA%\Programs\AutoRewarder</code> y verifica que el acceso directo apunte a esa copia.

1. Cierra AutoRewarder y el helper, incluido su icono en la bandeja.
2. Guarda una copia de `%LOCALAPPDATA%\AutoRewarder` y, si existe, de la carpeta `config` junto al ejecutable.
3. Descarga el ZIP oficial y extráelo en una carpeta temporal. En el ZIP normal, usa la carpeta `AutoRewarder` para la instalación normal. El ZIP portable trae sus ejecutables en la raíz.
4. En la carpeta de instalación original, mueve fuera el ejecutable actual y `AutoRewarder-Updater.exe`. En la edición normal, mueve también `_internal` completo. Si Windows impide mover un archivo, cierra el proceso que lo usa o reinicia Windows antes de continuar.
5. Copia a la carpeta de instalación el ejecutable de tu edición, `AutoRewarder-Updater.exe` y, en la normal, `_internal`. Abre el ejecutable de la misma edición. Si necesitas volver a la versión anterior, cierra AutoRewarder, retira esos archivos nuevos y devuelve sus equivalentes guardados.

Si se interrumpió una actualización, el helper intenta recuperar sus archivos al reintentar. Si te pide recuperar una copia de `.autorewarder-update\backup`, cierra la aplicación y el helper, haz una copia de esa carpeta y devuelve los archivos respaldados a la raíz de la instalación. Usa el ZIP oficial si falta alguno de los archivos del programa.


Si `4.5.2` ya está instalada pero sigue en pantalla el actualizador oscuro anterior, cierra AutoRewarder y finaliza **AutoRewarder-Updater.exe** desde el Administrador de tareas. Si Windows impide cerrarlo, reinicia antes de actualizar. Sigue los pasos anteriores con el ZIP normal de la última versión si AutoRewarder está en `C:\Program Files\AutoRewarder`. Windows puede pedir permiso de administrador al copiar. El tema se elige en **Ajustes → Apariencia del actualizador**.

## Instalación con instalador

1. Cierra cualquier instancia abierta de AutoRewarder.
2. Ejecuta el instalador de la release.
3. Acepta la carpeta de destino.
4. Finaliza la instalación.
5. Abre AutoRewarder desde el acceso directo.

La instalación incluye los archivos necesarios para ejecutar la interfaz y el motor de automatización. Microsoft Edge debe estar instalado y la cuenta debe poder iniciar sesión normalmente en Bing y Microsoft Rewards.

## Primer inicio, paso a paso

### 1. Agregar una cuenta

1. Abre **Accounts** o **Cuentas**.
2. Pulsa **Add account**.
3. Escribe una etiqueta para identificar la cuenta.
4. Completa el inicio de sesión de Microsoft en la ventana de Edge.
5. Espera a que termine la configuración inicial.
6. Comprueba que la cuenta aparece seleccionada en la ventana principal.

Cada cuenta usa un perfil de Edge separado. No cierres manualmente esa ventana durante la configuración inicial.

### 2. Elegir cantidades

En la pantalla principal puedes establecer por separado:

- Búsquedas de PC.
- Búsquedas móviles.
- Tareas diarias.
- Visual Search, cuando esté disponible.

Los límites efectivos dependen de la cuenta, el país, el dispositivo y el estado de Microsoft Rewards. Si Rewards ya completó una categoría, AutoRewarder no puede forzar puntos adicionales.

### 3. Hacer una primera prueba

Para la primera ejecución se recomienda:

1. Mantener **Hide browser** desactivado.
2. Usar una cantidad pequeña de búsquedas.
3. Pulsar **Start**.
4. Observar el registro y comprobar que Edge abre la cuenta correcta.
5. Pulsar **Stop** solo si quieres detener esa ejecución.

**Stop** detiene la ejecución actual. No debe cerrar toda la aplicación ni borrar la cuenta.

## Uso diario

### Ejecutar búsquedas

1. Selecciona la cuenta.
2. Revisa las cantidades de PC y móvil.
3. Pulsa **Start**.
4. Deja que termine la sesión o usa **Stop** para detenerla manualmente.

El motor utiliza la lista de consultas incluida en el proyecto, pausas variables, escritura con tiempos variables, desplazamiento y navegación entre resultados cuando corresponde. Esto no garantiza que Microsoft acepte cada búsqueda ni elimina los límites del servicio.

### Ejecutar solo tareas

Usa **Tasks only** cuando quieras procesar Daily Set, More Activities, check-in, noticias o Visual Search sin iniciar una sesión completa de búsquedas.

Las tareas dependen del país y de lo que Microsoft muestre en ese momento. Una tarea ausente, ya completada o no disponible no debe considerarse un fallo de la aplicación.

### Revisar puntos e historial

- **Estadísticas** muestra la última lectura del saldo y su fecha. Abrir el panel no inicia Edge. Pulsa **Actualizar saldo** para solicitar una lectura nueva.
- **History** registra consultas, fecha, hora y estado.
- **Aumento de hoy** muestra la diferencia positiva entre el último saldo y la primera lectura del día en el PC. Un canje puede reducir esa diferencia. Para medir una sesión desde el inicio, actualiza el saldo antes de empezar.
- El gráfico muestra **0** si no hay aumento y **—** cuando falta una referencia fiable. Los días antiguos conservan sus contadores de actividad. Las estimaciones previas y los mensajes del teléfono no acreditan puntos.

Si Microsoft pide volver a iniciar sesión, completa el proceso en Edge y vuelve a consultar las estadísticas.

## Vincular el teléfono Android

Usa una red local de confianza. La comunicación local usa HTTP. El servicio del teléfono arranca al abrir la vinculación o al cargar una cuenta con teléfonos guardados. El túnel público queda desactivado de forma predeterminada. Para habilitarlo de forma explícita, inicia la aplicación con la variable de entorno `AR_REMOTE_TUNNEL=1`. Esa opción permite descargar y ejecutar el cliente de túnel y exponer el servicio por Internet.

1. En PC abre **Account > Link phone**.
2. Deja visible el QR.
3. En Android abre AutoRewarder Mobile.
4. Pulsa **Scan QR**.
5. Acepta el permiso de cámara cuando Android lo solicite.
6. Apunta al QR y espera la confirmación.
7. Comprueba en PC que el teléfono aparece como conectado.

El código pertenece a la cuenta activa y caduca a los diez minutos, al cancelar, al generar otro código o tras un uso. Si cambias de cuenta, vincula el teléfono a la cuenta que quieras controlar. Si cambia la dirección del PC, vuelve a conectar manualmente o genera un QR nuevo.

Si el descubrimiento no funciona, usa el código manual mostrado por la aplicación. Una VPN, una red de invitados, el aislamiento Wi-Fi o un firewall pueden impedir la conexión local.

Al desvincular el teléfono, la cuenta de PC debe seguir disponible para ejecutar las funciones que no dependen del teléfono. Check-in y noticias pueden quedar limitados si requieren el dispositivo móvil.

## Actualizaciones

AutoRewarder comprueba las releases de los dos repositorios:

- [AutoRewarder-PC](https://github.com/iGlitchOff/AutoRewarder-PC/releases)
- [AutoRewarder-Mobile](https://github.com/iGlitchOff/AutoRewarder-Mobile/releases)

Cuando encuentra una release propia más reciente, muestra la opción de descargarla. Las releases del repositorio original se notifican como referencia y no se integran automáticamente en esta distribución.

Antes de actualizar:

1. Detén cualquier ejecución.
2. Cierra la aplicación.
3. Copia `C:\Users\<usuario>\AppData\Local\AutoRewarder`.
4. Descarga la release desde GitHub.
5. Sustituye solo los archivos del programa, no la carpeta de configuración.

El tag sigue el formato `v4.X.Y`. Cuando cambia la base de upstream a `4.X`, la primera versión del fork sobre esa base usa `4.X.1`.

## Configuración y datos

```text
C:\Users\<usuario>\AppData\Local\AutoRewarder
├── settings.json       Configuración general
├── accounts.json       Lista de cuentas
├── accounts\<id>\
│   ├── EdgeProfile\    Perfil aislado de Edge
│   ├── history.json    Historial de búsquedas
│   ├── stats.json      Estadísticas y saldo registrado
│   ├── status.json     Estado diario de tareas
│   └── meta.json       Preferencias y programación de la cuenta
└── background_log.txt  Registro de ejecuciones automáticas
```

No compartas estas carpetas públicamente. Pueden contener sesiones, perfiles de navegador o información de actividad.

## Opciones importantes

- **Hide browser**: ejecuta el navegador oculto cuando el flujo lo permite. Para diagnosticar problemas, déjalo desactivado.
- **Auto start**: permite iniciar ejecuciones programadas con Windows.
- **Open AutoRewarder when you sign in**: al iniciar sesión en Windows abre la ventana, hace las búsquedas y tareas pendientes del día con la cuenta seleccionada y se cierra sola al terminar. Si pulsas **Stop** o algo falla, la ventana queda abierta.
- **PC searches / Mobile searches**: cantidades por ejecución.
- **Language**: automático o idioma elegido para la interfaz.
- **Account**: cuenta actualmente activa.

Cambiar una opción no debería borrar el historial. Aun así, guarda una copia antes de modificar varias opciones a la vez.

## Solución de problemas

### Edge no abre o abre una cuenta incorrecta

1. Cierra Edge y AutoRewarder.
2. Comprueba que la cuenta seleccionada sea la correcta.
3. Abre Edge manualmente e inicia sesión en Bing y Rewards.
4. Repite la configuración inicial de esa cuenta si es necesario.

### No se obtienen puntos

Comprueba el saldo directamente en Microsoft Rewards. La cuenta puede haber alcanzado su límite, la actividad puede no estar disponible en la región o Microsoft puede haber cambiado el diseño.

### El móvil no aparece

Comprueba que ambos dispositivos estén en la misma red, desactiva temporalmente VPN y red de invitados, permite AutoRewarder en el firewall y prueba el código manual.

### El QR no escanea

Limpia la cámara, aumenta el brillo del monitor, centra el código completo y evita reflejos. Si el teléfono no tiene cámara disponible, usa el código manual.

### Windows o Play Protect muestran una advertencia

Las advertencias de SmartScreen o Play Protect pueden aparecer en programas distribuidos fuera de una tienda oficial. Descarga únicamente desde los repositorios oficiales, verifica la release y no desactives la seguridad del sistema de forma global.

## Desarrollo y compilación

Para trabajar desde el código fuente se necesita Python 3.12 o compatible, Microsoft Edge y las dependencias del proyecto.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python AutoRewarder.py
```

Para comprobar el proyecto, ejecuta `python -m unittest discover -s scripts -p "test_*.py"` y los `test_*.js` de `scripts` con `node`.

Para compilar y empaquetar las dos ediciones de Windows, instala PyInstaller en el entorno activo y construye el actualizador primero.

```powershell
python -m PyInstaller --noconfirm --clean AutoRewarder_Updater.spec
python -m PyInstaller --noconfirm --clean AutoRewarder.spec
python -m PyInstaller --noconfirm --clean AutoRewarder_Portable.spec
python scripts/package_windows.py 4.4.12
```

### Publicar una versión

Los dos primeros números son los de la versión original de Safarsin, hoy 4.4. En cada publicación sube solo el último.

1. Cambia el número en `src/config.py` y `AutoRewarder.iss`, y escribe las novedades en `.github/release-notes.md`.
2. En GitHub, crea una release con la etiqueta `v` y el número nuevo, márcala como preliminar (**Set as a pre-release**) y publícala.
3. GitHub compila en Windows, prueba los ZIP, los adjunta y la convierte en la última versión. Si algo falla, sigue como preliminar y nadie la recibe.

Crear el instalador requiere Inno Setup 6:

```powershell
& 'C:\Program Files (x86)\Inno Setup 6\iscc.exe' AutoRewarder.iss
```

La aplicación Android sincroniza `gui/phone.html`, `gui/phone.js`, `gui/i18n.js`, `gui/styles.css` y `gui/normalize.css` durante la compilación Gradle.

## Estructura principal

```text
gui/                 Interfaz PC y móvil
src/api.py           API expuesta a la interfaz
src/accounts/        Cuentas y preferencias
src/search/          Búsquedas e historial
src/dailytasks/      Tareas diarias y Visual Search
src/phone_bridge.py  Comunicación PC-móvil
src/tunnel.py        Conexión auxiliar para vinculación
android/             Proyecto Android
assets/              Consultas, iconos y recursos
```

## Aviso

AutoRewarder interactúa con servicios de terceros. El uso de automatización puede estar limitado o prohibido por los términos de Microsoft Rewards. El usuario debe revisar las reglas del servicio y asumir la responsabilidad de su uso, su cuenta y sus resultados.

## Reportar un problema

Incluye:

1. Versión de AutoRewarder.
2. Sistema operativo y región.
3. Cuenta afectada, sin compartir credenciales.
4. Paso exacto que produjo el problema.
5. Mensaje del registro y capturas sin datos privados.

Reporta los problemas en [Issues de AutoRewarder-PC](https://github.com/iGlitchOff/AutoRewarder-PC/issues).
