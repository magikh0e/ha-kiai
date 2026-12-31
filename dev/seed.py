"""Set up the dev instance: a demo user, Kiaʻi, and the example dashboard.

Run once on a fresh instance, from this folder:
    uv run --no-project --with aiohttp --with pyyaml python seed.py
The random demo login is written to dev/.env, which git ignores.
"""

import asyncio
import json
import secrets
from pathlib import Path

import aiohttp
import yaml

URL = "http://127.0.0.1:8124"
CLIENT = f"{URL}/"
HERE = Path(__file__).parent
SENSORS = {
    "entry_sensors": [
        "binary_sensor.front_door",
        "binary_sensor.back_door",
        "binary_sensor.patio_door",
        "binary_sensor.garage_door",
        "binary_sensor.garage_side_door",
        "binary_sensor.driveway_gate",
        "binary_sensor.side_gate",
    ],
    "perimeter_sensors": [
        "binary_sensor.kitchen_window",
        "binary_sensor.bedroom_window",
        "binary_sensor.workshop_door",
        "binary_sensor.shed_door",
    ],
    "interior_sensors": [
        "binary_sensor.bedroom_door",
        "binary_sensor.hallway_motion",
        "binary_sensor.living_room_motion",
        "binary_sensor.garage_motion",
        "binary_sensor.workshop_motion",
    ],
    "hazard_sensors": [
        "binary_sensor.water_heater_leak",
        "binary_sensor.laundry_leak",
        "binary_sensor.kitchen_smoke",
        "binary_sensor.garage_carbon_monoxide",
    ],
}
RESPONSES = {
    "notify": ["mobile_app_demo_phone"],
    "lights": ["light.living_room_lamp", "light.porch_lights"],
    "sirens": ["switch.hallway_siren"],
    "alarm_volume": 80,
    "voice_delay": 5,
    "siren_delay": 15,
}


async def main() -> None:
    async with aiohttp.ClientSession(URL, raise_for_status=True) as http:

        async def post(path, data, **kwargs):
            async with http.post(path, json=data, **kwargs) as response:
                return await response.json()

        login = {"username": "demo", "password": secrets.token_urlsafe(12)}
        code = await post(
            "/api/onboarding/users",
            {"client_id": CLIENT, "name": "Demo", "language": "en", **login},
        )
        form = {
            "grant_type": "authorization_code",
            "code": code["auth_code"],
            "client_id": CLIENT,
        }
        async with http.post("/auth/token", data=form) as response:
            tokens = await response.json()
        (HERE / ".env").write_text(
            f"KIAI_DEV_USER={login['username']}\n"
            f"KIAI_DEV_PASSWORD={login['password']}\n"
            f"KIAI_DEV_REFRESH={tokens['refresh_token']}\n"
        )
        auth = {"headers": {"Authorization": f"Bearer {tokens['access_token']}"}}
        await post("/api/onboarding/core_config", {}, **auth)
        await post("/api/onboarding/analytics", {}, **auth)
        await post(
            "/api/onboarding/integration",
            {"client_id": CLIENT, "redirect_uri": CLIENT},
            **auth,
        )

        flows = "/api/config/config_entries/flow"
        flow = await post(flows, {"handler": "kiai"}, **auth)
        done = await post(f"{flows}/{flow['flow_id']}", SENSORS, **auth)
        options = "/api/config/config_entries/options/flow"
        flow = await post(options, {"handler": done["result"]["entry_id"]}, **auth)
        step = f"{options}/{flow['flow_id']}"
        await post(step, {"next_step_id": "responses"}, **auth)
        await post(step, RESPONSES, **auth)

        async with http.ws_connect("/api/websocket") as ws:
            await ws.receive_json()
            await ws.send_json({"type": "auth", "access_token": tokens["access_token"]})
            await ws.receive_json()
            board = yaml.safe_load(
                (HERE.parent / "docs/dashboard.yaml").read_text("utf-8")
            )
            for number, message in enumerate(
                (
                    {
                        "type": "lovelace/dashboards/create",
                        "url_path": "kiai-security",
                        "title": board["title"],
                        "icon": "mdi:shield-home",
                    },
                    {
                        "type": "lovelace/config/save",
                        "url_path": "kiai-security",
                        "config": board,
                    },
                ),
                1,
            ):
                await ws.send_json({"id": number, **message})
                result = await ws.receive_json()
                if not result["success"]:
                    raise SystemExit(json.dumps(result["error"]))
    print(f"Ready: {URL}/kiai-security (login is in dev/.env)")


asyncio.run(main())
