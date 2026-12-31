# Dev instance

A throwaway Home Assistant with made-up devices, for trying changes and taking
screenshots. It needs Docker and [uv](https://docs.astral.sh/uv/), and is only reachable
from your own computer.

```bash
cd dev
docker compose up -d
uv run --no-project --with aiohttp --with pyyaml python seed.py
```

Open <http://127.0.0.1:8124/kiai-security>. The random demo login is in `dev/.env`.

- Open a door or trip a sensor by switching its **Sim** helper under
  **Settings → Devices & services → Helpers**.
- The cameras are drawn by `demo_cameras/`. Someone walks by while a sensor in that
  area is on.
- After a code change: `docker compose restart`
- Start over: `docker compose down -v`, `docker compose up -d`, then `seed.py` again.
