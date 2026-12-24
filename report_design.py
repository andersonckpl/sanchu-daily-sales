"""Shared pastel, phone-first drawing for the daily WhatsApp images. Pillow only, no browser."""
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SCALE, WIDTH, MARGIN = 2, 1080, 48
LEFT, RIGHT = MARGIN + 36, WIDTH - MARGIN - 36
MIN_TEXT = 24
COLORS = {
    'bg': '#FBFAF7', 'card': '#FFFFFF', 'ink': '#2E3440', 'muted': '#5F6675',
    'line': '#ECEAF0', 'track': '#F1F0F5', 'store': '#F3DC9A',
    'good': '#D8EEDF', 'good_ink': '#2C5E45', 'warn': '#FBE3D3', 'warn_ink': '#84452A',
}
UNITS = {
    'Madurai': {'tint': '#E9E4F6', 'mark': '#B9ACDF', 'ink': '#4D4080',
                'ramp': ('#F2EFFA', '#E3DCF3', '#CFC4EA', '#B9ACDF', '#A08FD0')},
    'Coimbatore': {'tint': '#DDEBF6', 'mark': '#9DC3E2', 'ink': '#2B5878',
                   'ramp': ('#EEF4F9', '#D9E8F4', '#BFD8EB', '#9DC3E2', '#78AACF')},
}
FONTS = Path(__file__).resolve().parent / 'fonts'
SYSTEM_FONTS = {
    False: ('/System/Library/Fonts/Supplemental/Arial.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),
    True: ('/System/Library/Fonts/Supplemental/Arial Bold.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'),
}


@lru_cache(None)
def font(size, weight):
    family = 'InterDisplay' if weight == 'Bold' and size >= 44 else 'Inter'
    bundled = FONTS / f'{family}-{weight}.otf'
    # The Mac runtime installs a fixed code list without the font folder.
    for path in (bundled, *map(Path, SYSTEM_FONTS[weight in ('SemiBold', 'Bold')])):
        if path.exists():
            return ImageFont.truetype(str(path), size * SCALE)
    raise RuntimeError('No report font is available.')


def inr(value):
    """Whole rupees with Indian digit groups."""
    if value is None:
        return '—'
    digits = format(abs(value), '.0f')
    head, tail, parts = digits[:-3], digits[-3:], []
    while head:
        parts.insert(0, head[-2:])
        head = head[:-2]
    return ('−' if value < 0 and digits != '0' else '') + '₹' + ','.join(parts + [tail])


def lakh(value):
    if value is None:
        return '—'
    return inr(value) if abs(value) < 100_000 else f"{'−' if value < 0 else ''}₹{abs(value) / 100_000:.2f} L"


def signed(value):
    text = f'{abs(value):.1f}%'
    return text if text == '0.0%' else ('+' if value > 0 else '−') + text


class Sheet:
    """Draw top to bottom, then crop to the height actually used."""

    def __init__(self, unit, title, day):
        self.theme = UNITS[unit]
        self.image = Image.new('RGB', (WIDTH * SCALE, 6000 * SCALE), COLORS['bg'])
        self.draw = ImageDraw.Draw(self.image)
        self.y = MARGIN
        self.rect(MARGIN, self.y, WIDTH - MARGIN, self.y + 150, self.theme['tint'], 32)
        self.text(LEFT, self.y + 54, unit, 50, self.theme['ink'], 'Bold')
        self.text(LEFT, self.y + 108, title, 28, self.theme['ink'], 'Medium')
        self.text(RIGHT, self.y + 75, f'{day.day} {day:%b %Y}', 34, self.theme['ink'], 'SemiBold', 'r')
        self.y += 174

    def rect(self, x1, y1, x2, y2, fill, radius=0):
        self.draw.rounded_rectangle([round(v * SCALE) for v in (x1, y1, x2, y2)], radius * SCALE,
                                    fill=COLORS.get(fill, fill))

    def width(self, value, size, weight='Regular'):
        return self.draw.textlength(value, font=font(size, weight)) / SCALE

    def text(self, x, y, value, size=30, fill='ink', weight='Regular', align='l', max_width=None):
        """Shrink to the smallest readable size, then shorten. A long name never holds a report."""
        while max_width and size > MIN_TEXT and self.width(value, size, weight) > max_width:
            size -= 1
        if max_width and self.width(value, size, weight) > max_width:
            while value and self.width(value + '…', size, weight) > max_width:
                value = value[:-1]
            value = value.rstrip() + '…'
        self.draw.text((x * SCALE, y * SCALE), value, font=font(size, weight),
                       fill=COLORS.get(fill, fill), anchor=align + 'm')

    def card(self, height):
        """Draw a card, move below it and return its top."""
        top = self.y
        self.rect(MARGIN, top, WIDTH - MARGIN, top + height, 'card', 32)
        self.y += height + 24
        return top

    def pill(self, y, value, kind, right):
        width = self.width(value, 26, 'SemiBold') + 36
        left = right - width
        self.rect(left, y - 24, left + width, y + 24, kind, 24)
        self.text(left + width / 2, y, value, 26, kind + '_ink', 'SemiBold', 'm')

    def save(self, output):
        height = round(self.y + 12)
        if height > 6000:
            raise ValueError('The report is too long for one image.')
        image = self.image.crop((0, 0, WIDTH * SCALE, height * SCALE))
        image.save(output, format='PNG', optimize=True)
        with Image.open(output) as saved:
            if saved.format != 'PNG' or saved.size != image.size:
                raise ValueError('The report image is not the expected PNG.')
            saved.verify()
        return list(image.size)
