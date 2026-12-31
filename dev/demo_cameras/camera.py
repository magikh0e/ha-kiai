"""Draws night-vision style scenes. Someone walks by when a sensor is on."""

import io
import math
import random
import time

from homeassistant.components.camera import Camera
from homeassistant.util import dt as dt_util
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

W, H = 960, 540
# Camera name: the sensors it can see.
CAMERAS = {
    "Front lanai": ["front_door"],
    "Driveway": ["driveway_gate"],
    "Backyard": ["back_door", "lanai_door", "side_gate", "back_gate", "shed_door"],
    "Garage": ["garage_door", "garage_side_door", "garage_motion"],
    "Lab": ["lab_door", "lab_motion"],
    "Grow room": ["grow_room_door", "grow_room_motion"],
}


async def async_setup_platform(hass, config, async_add_entities, discovery_info=None):
    """Add the cameras."""
    async_add_entities(DemoCamera(name, seen) for name, seen in CAMERAS.items())


def _room(d, floor=70, wall=48):
    """Draw a room in one-point perspective."""
    d.rectangle((0, 0, W, H), fill=wall)
    d.polygon([(0, H), (220, 350), (740, 350), (W, H)], fill=floor)
    d.polygon([(0, 0), (220, 90), (740, 90), (W, 0)], fill=wall - 18)
    d.polygon([(0, 0), (220, 90), (220, 350), (0, H)], fill=wall - 8)
    d.polygon([(W, 0), (740, 90), (740, 350), (W, H)], fill=wall - 8)


def _outside(d, horizon):
    d.rectangle((0, 0, W, horizon), fill=14)
    d.rectangle((0, horizon, W, H), fill=52)


def _palm(d, x, y, size, lean=0.15, light=0):
    """Draw a coconut palm with a curved trunk."""
    top = (x + lean * size, y - size)
    trunk = []
    for step in range(13):
        t = step / 12
        trunk.append((x + lean * size * t**2, y - size * t))
    for step, (px, py) in enumerate(trunk):
        r = size * (0.045 - 0.0016 * step)
        d.ellipse(
            (px - r, py - r, px + r, py + r), fill=light + (70 if step % 2 else 60)
        )
    d.line(trunk, fill=light + 66, width=max(3, int(size * 0.055)), joint="curve")
    for degrees, length in (
        (-172, 0.62), (-148, 0.66), (-118, 0.56), (-88, 0.5),
        (-60, 0.56), (-32, 0.66), (-8, 0.62), (165, 0.5), (15, 0.5),
    ):  # fmt: skip
        a = math.radians(degrees)
        shade = light + (58 if degrees < 0 else 44)
        spine = []
        for step in range(11):
            t = step / 10
            # Fronds rise out of the crown, then droop under their own weight.
            spine.append(
                (
                    top[0] + math.cos(a) * length * size * t,
                    top[1] + math.sin(a) * length * size * t * 0.8 + 0.42 * size * t**2,
                )
            )
        d.line(spine, fill=shade + 14, width=max(2, int(size * 0.018)))
        for step, (px, py) in enumerate(spine[1:], 1):
            leaf = size * 0.2 * math.sin(math.pi * min(1, step / 10 * 0.85 + 0.12))
            for side in (-0.35, 0.35):
                d.line(
                    (px, py, px + side * leaf + math.cos(a) * leaf * 0.5, py + leaf),
                    fill=shade,
                    width=max(2, int(size * 0.02)),
                )
    for dx in (-0.04, 0.03):
        r = size * 0.035
        cx, cy = top[0] + dx * size, top[1] + 0.05 * size
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=light + 84)


def _front_lanai(d):
    d.rectangle((0, 0, W, 380), fill=66)
    for y in range(20, 380, 26):
        d.line((0, y, W, y), fill=56, width=2)
    d.polygon([(0, H), (0, 400), (W, 400), (W, H)], fill=84)
    for x in range(-300, W + 300, 90):
        d.line((480 + (x - 480) * 0.7, 400, x, H), fill=70, width=2)
    d.rectangle((390, 110, 570, 400), fill=112)
    d.rectangle((404, 124, 556, 400), fill=92)
    d.rectangle((426, 146, 534, 232), fill=124)
    d.ellipse((534, 270, 548, 284), fill=190)
    d.rectangle((640, 130, 840, 280), fill=112)
    d.rectangle((650, 140, 830, 270), fill=28)
    d.line((740, 140, 740, 270), fill=112, width=6)
    d.polygon([(400, 430), (560, 430), (590, 470), (370, 470)], fill=56)
    _palm(d, 212, 345, 150, 0.08, 95)
    d.polygon([(170, 335), (260, 335), (246, 420), (184, 420)], fill=112)


def _driveway(d):
    _outside(d, 220)
    _palm(d, 130, 262, 170, 0.15, 14)
    _palm(d, 850, 272, 195, -0.2, 14)
    d.polygon([(400, 220), (560, 220), (900, H), (60, H)], fill=92)
    for x in range(0, 390, 22):
        d.rectangle((x, 200, x + 8, 290), fill=110)
    for x in range(580, W, 22):
        d.rectangle((x, 200, x + 8, 290), fill=110)
    for y in (212, 268):
        d.rectangle((0, y, 390, y + 6), fill=120)
        d.rectangle((580, y, W, y + 6), fill=120)
    d.rectangle((384, 170, 408, 300), fill=150)
    d.rectangle((566, 170, 590, 300), fill=150)


def _backyard(d):
    _outside(d, 230)
    for x in range(0, W, 28):
        d.rectangle((x, 160, x + 24, 262), fill=62 + x // 28 % 3 * 4)
    _palm(d, 730, 350, 250, -0.15, 48)
    _palm(d, 880, 320, 200, 0.1, 34)
    d.rectangle((90, 150, 300, 340), fill=92)
    d.polygon([(70, 154), (195, 84), (320, 154)], fill=112)
    d.rectangle((155, 210, 235, 340), fill=66)
    d.ellipse((220, 272, 228, 280), fill=170)
    d.polygon([(420, H), (470, 270), (540, 270), (640, H)], fill=78)


def _garage(d):
    _room(d)
    d.rectangle((250, 130, 710, 350), fill=84)
    for y in range(130, 350, 44):
        d.line((250, y, 710, y), fill=62, width=4)
    d.rounded_rectangle((300, 290, 660, 440), 36, fill=128)
    d.polygon([(350, 296), (400, 220), (560, 220), (610, 296)], fill=108)
    d.polygon([(368, 290), (408, 232), (552, 232), (592, 290)], fill=36)
    for x in (320, 570):
        d.rounded_rectangle((x, 326, x + 70, 356), 10, fill=205)
        d.rounded_rectangle((x, 410, x + 66, 466), 14, fill=22)
    d.rectangle((436, 380, 524, 408), fill=180)


def _lab(d):
    _room(d, floor=78, wall=70)
    d.rectangle((410, 150, 530, 350), fill=104)
    d.rectangle((424, 164, 516, 240), fill=44)
    for x in (560, 640):
        d.rectangle((x, 110, x + 68, 200), fill=100)
    d.polygon([(0, 350), (230, 270), (330, 270), (200, 400), (0, 470)], fill=136)
    d.polygon([(0, 470), (200, 400), (200, 470), (0, H)], fill=86)
    d.polygon([(630, 270), (730, 270), (W, 350), (W, 470), (760, 400)], fill=136)
    d.polygon([(760, 400), (W, 470), (W, H), (760, 470)], fill=86)
    d.rectangle((110, 236, 200, 306), fill=40)
    d.rectangle((118, 244, 192, 298), fill=178)
    for x, h in ((235, 34), (262, 46), (286, 28)):
        d.polygon(
            [(x, 280 - h), (x + 6, 280 - h), (x + 14, 284), (x - 8, 284)], fill=196
        )
    d.rectangle((790, 220, 812, 320), fill=52)
    d.polygon([(780, 214), (850, 240), (842, 256), (776, 232)], fill=60)
    d.rectangle((770, 318, 850, 332), fill=52)


def _grow_room(d):
    _room(d, floor=60, wall=74)
    rng = random.Random(4)
    for left in (True, False):

        def at(x, left=left):
            return x if left else W - x

        # The lamp hangs over a bench that runs toward the camera.
        d.polygon(
            [(at(60), 70), (at(290), 130), (at(320), 130), (at(180), 70)], fill=235
        )
        d.polygon(
            [(at(0), 440), (at(230), 300), (at(350), 300), (at(250), 440)], fill=118
        )
        for step in range(5):
            t = step / 4
            size = 62 - 36 * t
            for side in (0.0, 1.0):
                x = (60 + 130 * side) * (1 - t) + (250 + 70 * side) * t
                y = 415 - 118 * t
                for _ in range(16):
                    a = rng.uniform(math.pi, 2 * math.pi)
                    r = size * rng.uniform(0.5, 1.25)
                    tip = (at(x + r * math.cos(a) * 0.8), y + r * math.sin(a))
                    d.line((at(x), y, *tip), fill=rng.randint(130, 200), width=5)
    d.rectangle((430, 160, 530, 350), fill=100)
    d.ellipse((520, 250, 528, 258), fill=190)


SCENES = {
    "Front lanai": (_front_lanai, 440, 250),
    "Driveway": (_driveway, 440, 230),
    "Backyard": (_backyard, 470, 240),
    "Garage": (_garage, 500, 260),
    "Lab": (_lab, 480, 270),
    "Grow room": (_grow_room, 490, 280),
}


def _person(base, x, feet, tall, step):
    """Draw someone in a hooded jacket, lit by the camera."""
    layer = Image.new("L", (W, H))
    d = ImageDraw.Draw(layer)
    u = tall / 100
    swing = math.sin(step) * 11 * u

    def limb(points, width, shade):
        d.line(points, fill=shade, width=int(width * u), joint="curve")
        for px, py in points:
            r = width * u / 2
            d.ellipse((px - r, py - r, px + r, py + r), fill=shade)

    hip, neck = feet - 47 * u, feet - 80 * u
    for side, shade in ((1, 118), (-1, 134)):
        knee = (x + side * swing * 0.6, feet - 24 * u)
        limb([(x, hip), knee, (x + side * swing, feet - 3 * u)], 9, shade)
    limb([(x, neck + 6 * u), (x - swing, hip + 2 * u)], 7, 165)
    d.rounded_rectangle(
        (x - 11 * u, neck - 1 * u, x + 11 * u, hip + 7 * u), 7 * u, fill=196
    )
    limb([(x + 3 * u, neck + 6 * u), (x + swing, hip + 2 * u)], 7, 178)
    d.ellipse((x - 8 * u, neck - 17 * u, x + 8 * u, neck + 2 * u), fill=206)
    d.ellipse((x - 1 * u, neck - 13 * u, x + 7 * u, neck - 1 * u), fill=236)
    shadow = Image.new("L", (W, H))
    ImageDraw.Draw(shadow).ellipse(
        (x - 26 * u, feet - 4 * u, x + 30 * u, feet + 6 * u), fill=40
    )
    base = ImageChops.subtract(base, shadow.filter(ImageFilter.GaussianBlur(8)))
    mask = layer.point(lambda v: 255 if v else 0).filter(ImageFilter.GaussianBlur(1))
    return Image.composite(layer, base, mask)


class DemoCamera(Camera):
    """One made-up camera."""

    _attr_frame_interval = 0.5

    def __init__(self, name, sees):
        super().__init__()
        self._attr_name = f"{name} camera"
        self._attr_unique_id = f"demo_{name.lower().replace(' ', '_')}_camera"
        self._label = name.upper()
        self._scene, self._feet, self._tall = SCENES[name]
        self._sees = [f"input_boolean.sim_{key}" for key in sees]
        self._base = None

    async def async_camera_image(self, width=None, height=None):
        """Draw the current frame."""
        someone = any(self.hass.states.is_state(e, "on") for e in self._sees)
        return await self.hass.async_add_executor_job(self._draw, someone)

    def _draw(self, someone):
        if self._base is None:
            base = Image.new("L", (W, H))
            self._scene(ImageDraw.Draw(base))
            glow = Image.new("L", (W, H), 90)
            ImageDraw.Draw(glow).ellipse((-60, -60, W + 60, H + 100), fill=255)
            glow = glow.filter(ImageFilter.GaussianBlur(110))
            self._base = ImageChops.multiply(base, glow)
        frame = self._base
        if someone:
            t = time.time()
            x = W / 2 + 90 + 70 * math.sin(t / 2)
            frame = _person(frame, x, self._feet, self._tall, t * 4)
        frame = frame.filter(ImageFilter.GaussianBlur(1.1))
        noise = Image.effect_noise((W, H), 16)
        frame = ImageChops.add(frame, noise, 1, -120)
        d = ImageDraw.Draw(frame)
        font = ImageFont.load_default(22)
        stamp = dt_util.now().strftime("%Y-%m-%d  %H:%M:%S")
        d.text((18, 14), self._label, font=font, fill=235)
        d.text((W - 18, 14), stamp, font=font, fill=235, anchor="ra")
        out = io.BytesIO()
        frame.convert("RGB").save(out, "JPEG", quality=82)
        return out.getvalue()
