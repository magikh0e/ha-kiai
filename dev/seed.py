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
        "binary_sensor.lanai_door",
        "binary_sensor.garage_door",
        "binary_sensor.garage_side_door",
        "binary_sensor.driveway_gate",
        "binary_sensor.side_gate",
        "binary_sensor.back_gate",
        "binary_sensor.shed_door",
        "binary_sensor.lab_door",
        "binary_sensor.grow_room_door",
    ],
    "perimeter_sensors": [
        "binary_sensor.kitchen_window",
        "binary_sensor.bedroom_window",
    ],
    "interior_sensors": [
        "binary_sensor.bedroom_door",
        "binary_sensor.hallway_motion",
        "binary_sensor.living_room_motion",
        "binary_sensor.kitchen_motion",
        "binary_sensor.garage_motion",
        "binary_sensor.lab_motion",
        "binary_sensor.grow_room_motion",
    ],
    "hazard_sensors": [
        "binary_sensor.water_heater_leak",
        "binary_sensor.grow_room_leak",
        "binary_sensor.laundry_leak",
        "binary_sensor.kitchen_smoke",
        "binary_sensor.lab_smoke",
        "binary_sensor.garage_carbon_monoxide",
    ],
}
CAMERAS = {
    "cameras": [
        "camera.front_lanai_camera",
        "camera.driveway_camera",
        "camera.backyard_camera",
        "camera.garage_camera",
        "camera.lab_camera",
        "camera.grow_room_camera",
    ],
    "retention_days": 14,
    "camera_power": False,
}
# The live view shows the camera in the same area as the sensor that tripped.
AREAS = {
    "Front lanai": [
        "camera.front_lanai_camera",
        "binary_sensor.front_door",
    ],
    "Driveway": [
        "camera.driveway_camera",
        "binary_sensor.driveway_gate",
    ],
    "Backyard": [
        "camera.backyard_camera",
        "binary_sensor.back_door",
        "binary_sensor.lanai_door",
        "binary_sensor.side_gate",
        "binary_sensor.back_gate",
    ],
    "Shed": [
        "binary_sensor.shed_door",
    ],
    "Garage": [
        "camera.garage_camera",
        "binary_sensor.garage_door",
        "binary_sensor.garage_side_door",
        "binary_sensor.garage_motion",
        "binary_sensor.garage_carbon_monoxide",
    ],
    "Lab": [
        "camera.lab_camera",
        "binary_sensor.lab_door",
        "binary_sensor.lab_motion",
        "binary_sensor.lab_smoke",
    ],
    "Grow room": [
        "camera.grow_room_camera",
        "binary_sensor.grow_room_door",
        "binary_sensor.grow_room_motion",
        "binary_sensor.grow_room_leak",
    ],
    "Hallway": [
        "binary_sensor.hallway_motion",
    ],
    "Living room": [
        "binary_sensor.living_room_motion",
    ],
    "Kitchen": [
        "binary_sensor.kitchen_window",
        "binary_sensor.kitchen_motion",
        "binary_sensor.kitchen_smoke",
    ],
    "Bedroom": [
        "binary_sensor.bedroom_door",
        "binary_sensor.bedroom_window",
    ],
    "Laundry": [
        "binary_sensor.laundry_leak",
        "binary_sensor.water_heater_leak",
    ],
}
# Buildings with their own panel. They are fully armed whenever the house is.
ZONES = {
    "Lab": ["Lab"],
    "Grow room": ["Grow room"],
    "Outbuildings": ["Garage", "Shed"],
}
FOLLOW = {
    "when_home": "away",
    "when_night": "away",
    "when_away": "away",
    "when_vacation": "vacation",
    "when_disarmed": "stay",
    "confirm_motion": False,
}
RESPONSES = {
    "notify": ["mobile_app_demo_phone"],
    "dashboard": "/kiai-security",
    "lights": ["light.living_room_lamp", "light.lanai_lights"],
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

        async def fill(page, values):
            flow = await post(options, {"handler": done["result"]["entry_id"]}, **auth)
            step = f"{options}/{flow['flow_id']}"
            if page == "add_zone":
                await post(step, {"next_step_id": "zones"}, **auth)
            await post(step, {"next_step_id": page}, **auth)
            result = await post(step, values, **auth)
            if result["type"] != "menu":
                raise SystemExit(json.dumps(result.get("errors")))

        await fill("responses", RESPONSES)
        await fill("cameras", CAMERAS)

        async with http.ws_connect("/api/websocket") as ws:
            await ws.receive_json()
            await ws.send_json({"type": "auth", "access_token": tokens["access_token"]})
            await ws.receive_json()
            board = yaml.safe_load(
                (HERE.parent / "docs/dashboard.yaml").read_text("utf-8")
            )
            number = 0

            async def send(**message):
                nonlocal number
                number += 1
                await ws.send_json({"id": number, **message})
                result = await ws.receive_json()
                if not result["success"]:
                    raise SystemExit(json.dumps(result["error"]))
                return result["result"]

            # Onboarding already made a few areas.
            areas = {
                area["name"].lower(): area
                for area in await send(type="config/area_registry/list")
            }
            ids = {}
            for name, entities in AREAS.items():
                area = areas.get(name.lower()) or await send(
                    type="config/area_registry/create", name=name
                )
                ids[name] = area["area_id"]
                for entity_id in entities:
                    await send(
                        type="config/entity_registry/update",
                        entity_id=entity_id,
                        area_id=area["area_id"],
                    )
            for name, places in ZONES.items():
                values = {"name": name, "areas": [ids[x] for x in places], **FOLLOW}
                await fill("add_zone", values)
            path = "kiai-security"
            await send(
                type="lovelace/dashboards/create",
                url_path=path,
                title=board["title"],
                icon="mdi:shield-home",
            )
            await send(type="lovelace/config/save", url_path=path, config=board)
    print(f"Ready: {URL}/kiai-security (login is in dev/.env)")


asyncio.run(main())
