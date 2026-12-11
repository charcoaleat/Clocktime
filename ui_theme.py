"""Clocktime colors and raster textures shared by the native views."""

import math
from functools import lru_cache

from PIL import Image, ImageColor, ImageDraw

BG = "#10171c"
CARD = "#172229"
INSET = "#131d24"
CARD2 = "#23323c"
GLASS = "#1b2933"
TEXT = "#eff3f6"
MUTED = "#abbbc6"
SUBTLE = "#7e909f"
STROKE = "#32434f"
HOVER = "#30434f"
PRIMARY = "#55508c"
PRIMARY_HOVER = "#625a9c"
SELECTED = "#353650"
FOCUS = "#c6b9f4"
FOCUS_FILL = "#9686d4"
REST = "#a1dbc9"
REST_FILL = "#68b69f"
REST_SURFACE = "#1a2c2d"
# Higher-saturation variants keep work/rest phases distinct on the compact dial.
DIAL_FOCUS = "#b69cff"
DIAL_REST = "#55ddb4"
DIAL_APP = "#75c9f7"
DIAL_TRACK = "#2a3945"
WAITING = "#e1be90"
INTERRUPTION = "#e2a8b8"
APP_USAGE = "#9abedc"
APP_SURFACE = "#223842"
HEAT_LEVELS = (INSET, "#254539", "#2e5948", "#377558", "#85c6a0")
HEAT_INK = "#132b21"
TIMER_FONT = "Segoe UI Semilight"


def mix(base, accent, amount):
    return tuple(round(a + (b - a) * amount)
                 for a, b in zip(ImageColor.getrgb(base), ImageColor.getrgb(accent)))


def shade(base, accent, amount):
    return "#{:02x}{:02x}{:02x}".format(*mix(base, accent, amount))


@lru_cache(maxsize=8)
def light_bands(size, base, accent, strength):
    """Make a horizontally seamless tile with broad light and fine horizontal ribbons."""
    strength = max(0, min(100, strength)) / 100
    width, height = 144, 80
    lanes = ((.08, .046, .40, .11), (.25, .023, .42, .65),
             (.32, .013, .20, .40), (.48, .085, .87, .82),
             (.57, .017, .43, .25), (.71, .029, .51, .48),
             (.83, .015, .28, .10), (.94, .052, .46, .68))
    columns = []
    for x in range(width):
        angle = math.tau * x / width
        columns.append([
            (center + .014 * math.sin(angle + phase * math.tau), spread,
             weight * (.16 + .84 * (.5 + .5 * math.cos(angle - phase * math.tau)) ** 2))
            for center, spread, weight, phase in lanes
        ])
    rgb = ImageColor.getrgb(accent)
    ramp = [(*rgb, round(strength * index)) for index in range(256)]
    tile = Image.new("RGBA", (width, height))
    rows = []
    for y in range(height):
        row = []
        for x, column in enumerate(columns):
            weight = min(1, sum(
                power * math.exp(-.5 * ((y / height - center) / spread) ** 2)
                for center, spread, power in column))
            weight *= math.sin(math.pi * x / (width - 1)) ** 2
            weight *= math.sin(math.pi * y / (height - 1)) ** 2
            row.append(ramp[round(255 * weight)])
        rows.extend(row)
    tile.putdata(rows)
    # Pad with neighboring tiles so resampling also wraps across the seam.
    padded = Image.new("RGBA", (width * 3, height))
    for offset in (0, width, width * 2):
        padded.paste(tile, (offset, 0))
    return padded.resize(size, Image.Resampling.BICUBIC, box=(width, 0, width * 2, height))


def sweep_texture(period, base, peak):
    """Build a repeating color strip with a long soft tail and shorter leading edge."""
    colors = []
    for index in range(period):
        phase = index / period
        if phase < .72:
            weight = phase / .72
        else:
            weight = (1 - phase) / .28
        weight = max(0, min(1, weight))
        colors.append(mix(base, peak, weight * weight * (3 - 2 * weight)))
    texture = Image.new("RGB", (period * 3, 1))
    texture.putdata(colors * 3)
    return texture


def sample_sweep(texture, width, offset):
    return texture.transform((width, 1), Image.Transform.AFFINE,
                             (1, 0, offset, 0, 1, 0), resample=Image.Resampling.BILINEAR)


def capsule_mask(width, height):
    scale = 3
    mask = Image.new("L", (width * scale, height * scale))
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, width * scale - 1, height * scale - 1), radius=height * scale / 2, fill=255)
    return mask.resize((width, height), Image.Resampling.LANCZOS)


def chart_curve(points, samples=8):
    """Monotone Hermite interpolation: keep exact data points without overshoot."""
    if len(points) < 3:
        return list(points)
    slopes = [(y2 - y1) / (x2 - x1)
              for (x1, y1), (x2, y2) in zip(points, points[1:])]
    tangents = [slopes[0]]
    for left, right in zip(slopes, slopes[1:]):
        tangents.append(0 if left * right <= 0 else 2 * left * right / (left + right))
    tangents.append(slopes[-1])
    curve = []
    for index, ((x1, y1), (x2, y2)) in enumerate(zip(points, points[1:])):
        for step in range(samples):
            t = step / samples
            h00, h10 = 2 * t ** 3 - 3 * t ** 2 + 1, t ** 3 - 2 * t ** 2 + t
            h01, h11 = -2 * t ** 3 + 3 * t ** 2, t ** 3 - t ** 2
            value = h00 * y1 + h10 * (x2 - x1) * tangents[index]
            value += h01 * y2 + h11 * (x2 - x1) * tangents[index + 1]
            curve.append((x1 + t * (x2 - x1), min(max(y1, y2), max(min(y1, y2), value))))
    return curve + [points[-1]]


def chart_area(size, points, baseline, accent):
    """Antialiased translucent area fill, fading vertically towards the baseline."""
    scale = 2
    width, height = size
    mask = Image.new("L", (width * scale, height * scale))
    outline = [(points[0][0], baseline), *points, (points[-1][0], baseline)]
    ImageDraw.Draw(mask).polygon([(round(x * scale), round(y * scale)) for x, y in outline], fill=255)
    gradient = Image.new("L", mask.size)
    pen = ImageDraw.Draw(gradient)
    for row in range(height * scale):
        opacity = round(52 * max(0, 1 - row / max(1, baseline * scale)))
        pen.line((0, row, width * scale, row), fill=opacity)
    from PIL import ImageChops
    picture = Image.new("RGBA", mask.size, accent)
    picture.putalpha(ImageChops.multiply(mask, gradient))
    return picture.resize(size, Image.Resampling.LANCZOS)
