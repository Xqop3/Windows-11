# Desplegar el bot en una VPS Windows (para no depender de tu PC encendida)

El paquete `MetaTrader5` de Python solo funciona hablando con una terminal MT5 corriendo en
Windows en la misma máquina — no es una API remota. Por eso "la nube" acá significa
específicamente: **una VPS con Windows**, no un servidor Linux genérico. La ventaja es que el
código no cambia en nada; es mover exactamente lo mismo que ya tenés a una máquina que se queda
prendida 24/7 sin gastar tu luz.

## 1. Elegir y contratar la VPS

Buscá específicamente **"Forex VPS"** o **"VPS Windows"** — hay proveedores orientados
justo a esto (mantener MT5/EAs corriendo con baja latencia al broker), y también sirve
cualquier VPS Windows genérica de un proveedor cloud grande. Lo que necesitás pedir:

- Sistema operativo: **Windows Server** (cualquier versión reciente) o Windows 10/11.
- Specs mínimas razonables: 2 vCPU, 4 GB RAM, 40-60 GB de disco — este bot no es pesado.
- Ubicación: si te ofrecen elegir data center, uno cercano al servidor del broker (Vantage)
  reduce el slippage por latencia, pero no es crítico para las estrategias actuales (operan en
  M5, no son de alta frecuencia).
- Costo esperado: entre $10 y $30 USD/mes según proveedor y specs.

Al contratarla te van a dar una **IP pública**, un **usuario** y una **contraseña** para
conectarte por Escritorio Remoto (RDP).

## 2. Conectarte y preparar el Windows

1. Desde tu PC, abrí "Conexión a Escritorio remoto" (`mstsc` en el buscador de Windows) y
   conectate con la IP/usuario/contraseña que te dieron.
2. Dentro de la VPS, instalá:
   - **Python** (mismo instalador que usás en tu PC, desde python.org).
   - **MT5 de Vantage** (el mismo instalador que ya tenés, `Vantage International MT5`).
3. Abrí MT5 en la VPS y logueate con tu cuenta — igual que en tu PC. Dejalo abierto.

## 3. Copiar el proyecto

Formas simples de pasar la carpeta `gold-trading-bot/` de tu PC a la VPS:

- **Copiar y pegar directo** entre la ventana de RDP y tu PC (el portapapeles de RDP soporta
  archivos: copiás la carpeta en tu PC, pegás dentro de la sesión remota).
- O subirla a un ZIP y pasarla por algún servicio de archivos que ya uses (Drive, OneDrive),
  descargándola dentro de la VPS.

Una vez copiada, dentro de la VPS:

```bash
cd gold-trading-bot
pip install -r requirements.txt
python -m pytest tests/ -q
```

Si los 48 tests pasan, quedó todo instalado bien.

## 4. Dejarlo corriendo 24/7 (sin que se corte al cerrar el RDP)

Esto es el paso que la gente suele pasar por alto: si simplemente abrís una terminal por RDP y
corrés `python scripts/run_paper.py`, **el proceso se corta apenas cerrás la sesión de RDP**
(no es como dejar la PC prendida con la ventana minimizada — Windows mata los procesos de la
sesión al desconectarte). Hay tres formas de evitarlo, de más simple a más robusta:

**Opción simple — Programador de tareas de Windows:**
1. Abrí "Programador de tareas" (Task Scheduler) dentro de la VPS.
2. Creá una tarea nueva que ejecute `python.exe` con el argumento
   `C:\ruta\a\gold-trading-bot\scripts\run_paper.py`.
3. En "Desencadenadores" (Triggers), elegí "Al iniciar el sistema".
4. En "Configuración", marcá "Ejecutar tarea lo antes posible si se perdió un inicio
   programado" y **desmarcá** cualquier opción de "detener si la sesión se desconecta".
5. Repetí lo mismo para `scripts/dashboard_server.py`.

Con esto, ambos procesos arrancan solos si la VPS se reinicia, y siguen corriendo aunque cierres
el RDP.

**Opción más robusta — NSSM (Non-Sucking Service Manager):** convierte cualquier script en un
servicio real de Windows, con reinicio automático si crashea. Es la opción que usaría en
producción, pero para arrancar es más de lo que hace falta ahora — la del Programador de tareas
alcanza perfectamente para paper trading.

## 5. Acceder al dashboard desde el celular

Como la VPS tiene una IP pública (no una IP de red local como en tu casa), el dashboard queda
alcanzable desde internet, no solo desde tu WiFi. Por eso el dashboard ya pide un token en la
URL (`?token=...`) — sin eso, cualquiera que adivine la IP y el puerto vería tu balance y tus
trades.

1. En la VPS, corré `python scripts/dashboard_server.py`. Va a imprimir algo como:
   `http://<IP-publica-de-la-VPS>:8000/?token=xxxxxxxx`
2. Puede que tengas que abrir el puerto 8000 en el firewall de Windows de la VPS
   (Firewall de Windows Defender → Reglas de entrada → Nueva regla → Puerto → TCP 8000 → Permitir).
   Algunos proveedores de VPS también tienen su propio firewall de red aparte — revisá el panel
   del proveedor si el puerto sigue sin responder después de abrirlo en Windows.
3. Guardá esa URL completa (con el token) en tu celular — mandártela por WhatsApp a vos mismo
   es la forma más simple. Es la que abrís para ver el estado del bot desde cualquier lado, no
   solo desde tu WiFi de casa.

**No compartas esa URL con nadie** — el token es lo único que protege tu información de cuenta.
Si creés que se filtró, borrá `data/dashboard_token.txt` y reiniciá `dashboard_server.py` para
que genere uno nuevo.

## Resumen de lo que cambia vs. correrlo en tu PC

| | PC de casa | VPS Windows |
|---|---|---|
| Costo | Electricidad de tener la PC prendida 24/7 | ~$10-30 USD/mes de suscripción |
| Uptime | Depende de cortes de luz, reinicios, etc. | Generalmente mucho más estable |
| Acceso al dashboard | Solo desde tu WiFi | Desde cualquier lado (con el token) |
| Cambios de código necesarios | — | Ninguno |
