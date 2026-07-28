# Deploying KIAN

KIAN runs entirely on your Mac — Ollama for the models, FastAPI for the web
dashboard, SQLite for memory. There is **no cloud and no paid API**, so
"deploy" means *run it reliably as a service you can always reach*.

## 1. Quick start (foreground)

```bash
./run.sh
```

Starts Ollama (if needed), launches the dashboard, and opens
<http://127.0.0.1:8765> in your browser. `Ctrl-C` stops it.

The old double-click launcher (`KIAN.command`) still works and now opens the
new Control Center dashboard.

## 2. Reach it from other devices (phone, iPad, another laptop)

Bind to all interfaces, then browse to your Mac's LAN IP:

```bash
KIAN_HOST=0.0.0.0 ./run.sh
# then on any device on the same Wi-Fi:  http://<your-mac-ip>:8765
```

Find your IP with `ipconfig getifaddr en0`.

> ⚠️ There is no auth. Only expose on a network you trust. Do **not** port-forward
> KIAN to the public internet — the Actions/Forms agents can open apps and drive
> your browser. For remote access use a private tunnel (Tailscale / `100.x` IP)
> instead of a public port.

## 3. Run it as an always-on background service (launchd)

So KIAN starts on login and restarts if it dies:

```bash
cp deploy/com.kian.server.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.kian.server.plist
```

Stop / remove it:

```bash
launchctl unload ~/Library/LaunchAgents/com.kian.server.plist
```

Logs go to `logs/server.log` and `logs/ollama.log`.

## 4. Configuration

| What            | Where                          |
|-----------------|--------------------------------|
| Host / port     | `KIAN_HOST` / `KIAN_PORT` env, or `config.yaml → server` |
| Models          | `config.yaml → models`         |
| Enabled agents  | `config.yaml → agents.enabled` |
| Data / DB       | `data/kian.db`                 |
| Logs            | `logs/`                        |

## 5. Health check

```bash
curl -s http://127.0.0.1:8765/health
# {"ok":true,"ollama":true}
```

The dashboard header shows Ollama status, uptime, and a live "working on"
indicator so you can see at a glance that everything is up.
