"""
ЗОНА: ВЫБРОС — атмосферный top-down шутер на выживание (pygame).

Управление:
    WASD / стрелки  — движение          Shift      — бег
    Мышь            — прицел            ЛКМ        — огонь (зажать)
    ПКМ / G         — граната           Пробел     — рывок (неуязвимость)
    1 2 3 / колесо  — оружие            R          — перезарядка
    F               — фонарь            M          — звук вкл/выкл
    F11             — полный экран      Esc        — пауза

Ищи артефакты по писку детектора, держись подальше от аномалий
(или заманивай в них мутантов), а когда завоет сирена — беги в укрытие.
"""

import array
import itertools
import math
import os
import random
from pathlib import Path

import pygame

V = pygame.math.Vector2
TAU = math.tau

W, H = 1280, 720
LS = 2  # масштаб карты освещения (рендерим свет в половинном разрешении)
LW, LH = W // LS, H // LS
WORLD = 2400
CELL = 160
MAX_PARTS = 1600
MM = 170  # размер миникарты
CENTER = V(WORLD / 2, WORLD / 2)
RECORD_FILE = Path.home() / ".zona_vybros_record"

HUD_FG = (220, 226, 210)
HUD_DIM = (120, 132, 118)
AMBER = (255, 184, 70)
RED = (232, 62, 52)
RADC = (196, 232, 64)
CYAN = (110, 220, 255)
GREEN = (110, 240, 130)
# Arial Black без синтетического bold: у Impact/Arial Black нет жирного начертания, и pygame «размазывает» буквы
DISPLAY = "arialblack,impact,consolas"


# ============================================================ helpers
def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def lerp(a, b, t):
    return a + (b - a) * t


def damp(rate, dt):
    return 1.0 - math.exp(-rate * dt)


def lerp_col(c1, c2, t):
    t = clamp(t, 0.0, 1.0)
    return (
        int(lerp(c1[0], c2[0], t)),
        int(lerp(c1[1], c2[1], t)),
        int(lerp(c1[2], c2[2], t)),
    )


def scale_col(c, k):
    return (
        clamp(int(c[0] * k), 0, 255),
        clamp(int(c[1] * k), 0, 255),
        clamp(int(c[2] * k), 0, 255),
    )


def from_angle(a, length=1.0):
    return V(math.cos(a) * length, math.sin(a) * length)


def norm(v):
    ln = v.length()
    return v / ln if ln > 1e-6 else V()


def angle_diff(a, b):
    return (a - b + math.pi) % TAU - math.pi


def seg_circle(x0, y0, dx, dy, cx, cy, r):
    """Параметр t∈[0,1] первого пересечения отрезка с окружностью или None."""
    fx = x0 - cx
    fy = y0 - cy
    c = fx * fx + fy * fy - r * r
    if c <= 0:
        return 0.0
    a = dx * dx + dy * dy
    if a < 1e-9:
        return None
    b = 2 * (fx * dx + fy * dy)
    disc = b * b - 4 * a * c
    if disc < 0:
        return None
    t = (-b - math.sqrt(disc)) / (2 * a)
    if 0.0 <= t <= 1.0:
        return t
    return None


def make_bolt(a, b, depth=5, jitter=40.0):
    """Ломаная молнии методом смещения средней точки."""
    pts = [V(a), V(b)]
    for _ in range(depth):
        new = [pts[0]]
        for i in range(len(pts) - 1):
            p0, p1 = pts[i], pts[i + 1]
            mid = (p0 + p1) / 2
            d = p1 - p0
            perp = norm(V(-d.y, d.x)) * random.uniform(-jitter, jitter)
            new.append(mid + perp)
            new.append(p1)
        pts = new
        jitter *= 0.55
    return pts


def catmull(points, step=8.0):
    out = []
    pts = [points[0]] + points + [points[-1]]
    for i in range(1, len(pts) - 2):
        p0, p1, p2, p3 = pts[i - 1], pts[i], pts[i + 1], pts[i + 2]
        seg = max(2, int(p1.distance_to(p2) / step))
        for j in range(seg):
            t = j / seg
            t2, t3 = t * t, t * t * t
            out.append(
                0.5
                * (
                    (2 * p1)
                    + (-p0 + p2) * t
                    + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t2
                    + (-p0 + 3 * p1 - 3 * p2 + p3) * t3
                )
            )
    out.append(points[-1])
    return out


# ============================================================ textures
TEX = {}


def _cache_guard():
    if len(TEX) > 900:
        TEX.clear()


def radial_tex(radius, color, falloff=2.0):
    """Радиальный градиент на чёрном фоне — для аддитивного света и свечения."""
    radius = max(2, int(radius))
    key = ("rad", radius, color, falloff)
    s = TEX.get(key)
    if s is None:
        _cache_guard()
        s = pygame.Surface((radius * 2, radius * 2), 0, 32)
        s.fill((0, 0, 0))
        steps = max(6, min(radius, 36))
        for i in range(steps, 0, -1):
            k = i / steps
            inten = (1.0 - k) ** falloff
            c = (int(color[0] * inten), int(color[1] * inten), int(color[2] * inten))
            pygame.draw.circle(s, c, (radius, radius), max(1, int(radius * k)))
        TEX[key] = s
    return s


def light_tex(r, color, inten):
    rr = max(8, int(r / LS) // 8 * 8)
    lvl = max(1, min(6, int(inten * 6 + 0.5)))
    c = (color[0] * lvl // 6, color[1] * lvl // 6, color[2] * lvl // 6)
    return radial_tex(rr, c, 1.5)


def glow_tex(r, color):
    r = int(r)
    r = max(2, r if r <= 16 else r // 4 * 4)
    c = (int(color[0]) // 16 * 16, int(color[1]) // 16 * 16, int(color[2]) // 16 * 16)
    return radial_tex(r, c, 2.2)


def soft_sprite(r, color, alpha, falloff=1.3):
    r = max(2, int(r))
    key = ("soft", r, color, alpha, falloff)
    s = TEX.get(key)
    if s is None:
        _cache_guard()
        s = pygame.Surface((r * 2, r * 2), pygame.SRCALPHA)
        steps = max(4, min(r, 28))
        for i in range(steps, 0, -1):
            k = i / steps
            a = int(alpha * (1 - k) ** falloff)
            pygame.draw.circle(
                s, (color[0], color[1], color[2], a), (r, r), max(1, int(r * k))
            )
        TEX[key] = s
    return s


def shadow_sprite(r):
    r = int(r)
    key = ("shadow", r)
    s = TEX.get(key)
    if s is None:
        base = soft_sprite(r, (0, 0, 0), 150, 0.8)
        s = pygame.transform.smoothscale(base, (int(r * 2.6), int(r * 1.7)))
        TEX[key] = s
    return s


def make_cone(length, half_deg):
    size = length * 2
    s = pygame.Surface((size, size), 0, 32)
    s.fill((0, 0, 0))
    c = length
    steps = 12
    for i in range(steps):
        t = i / (steps - 1)
        ha = math.radians(half_deg) * (1.0 - 0.75 * t)
        inten = 0.16 + 0.84 * t**1.3
        col = (int(255 * inten), int(244 * inten), int(212 * inten))
        pts = [(c, c)]
        for j in range(13):
            a = -ha + 2 * ha * j / 12
            pts.append((c + math.cos(a) * length, c + math.sin(a) * length))
        pygame.draw.polygon(s, col, pts)
    fall = radial_tex(length, (255, 255, 255), 0.9)
    s.blit(fall, (0, 0), special_flags=pygame.BLEND_RGB_MULT)
    small = pygame.transform.smoothscale(s, (size // 6, size // 6))
    s = pygame.transform.smoothscale(small, (size, size))
    nr = int(length * 0.24)
    s.blit(
        radial_tex(nr, (110, 104, 92), 1.4),
        (c - nr, c - nr),
        special_flags=pygame.BLEND_RGB_ADD,
    )
    return s


def make_vignette(color, strength):
    s = pygame.Surface((W // 4, H // 4), pygame.SRCALPHA)
    w, h = s.get_size()
    s.fill((color[0], color[1], color[2], strength))
    steps = 30
    for i in range(steps):
        t = i / steps
        a = int(strength * (1 - t) ** 1.8)
        rect = pygame.Rect(
            0, 0, int(w * 1.45 * (1 - t * 0.55)), int(h * 1.45 * (1 - t * 0.55))
        )
        rect.center = (w // 2, h // 2)
        pygame.draw.ellipse(s, (color[0], color[1], color[2], a), rect)
    return pygame.transform.smoothscale(s, (W, H))


def make_grain(size, black=10, white=13):
    rnd = os.urandom(size * size)
    buf = bytearray(size * size * 4)
    for i, v in enumerate(rnd):
        j = i * 4
        if v < 128:
            buf[j + 3] = (128 - v) // black
        else:
            buf[j] = buf[j + 1] = buf[j + 2] = 255
            buf[j + 3] = (v - 128) // white
    surf = pygame.image.frombuffer(bytes(buf), (size, size), "RGBA").copy()
    return surf.convert_alpha() if pygame.display.get_surface() else surf


def make_grain_sheet(tile):
    """Полноэкранный лист зерна с запасом под смещение: один blit за кадр вместо пятнадцати."""
    ts = tile.get_width()
    sheet = pygame.Surface((W + ts, H + ts), pygame.SRCALPHA)
    for x in range(0, W + ts, ts):
        for y in range(0, H + ts, ts):
            sheet.blit(tile, (x, y))
    return sheet.convert_alpha() if pygame.display.get_surface() else sheet


def make_add_vignette(color):
    """Виньетка для аддитивного наложения: чёрный центр, цветные края."""
    base = pygame.Surface((W, H), 0, 32)
    base.fill((0, 0, 0))
    base.blit(make_vignette(color, 255), (0, 0))
    return base


def brighten(surf, k):
    """Умножает яркость поверхности на k∈[1,2]: освещение потом только затемняет."""
    tmp = surf.copy()
    gray = pygame.Surface(surf.get_size(), 0, 32)
    gray.fill((int(255 * (k - 1)),) * 3)
    tmp.blit(gray, (0, 0), special_flags=pygame.BLEND_RGB_MULT)
    surf.blit(tmp, (0, 0), special_flags=pygame.BLEND_RGB_ADD)


# ============================================================ fonts
class Fonts:
    def __init__(self):
        self.fonts = {}
        self.cache = {}

    def font(self, size, bold=False, face="consolas"):
        key = (size, bold, face)
        f = self.fonts.get(key)
        if f is None:
            f = pygame.font.SysFont(face, size, bold=bold)
            self.fonts[key] = f
        return f

    def text(self, s, size, color, bold=False, face="consolas", bg=None):
        key = (s, size, color, bold, face, bg)
        surf = self.cache.get(key)
        if surf is None:
            if len(self.cache) > 600:
                self.cache.clear()
            surf = self.font(size, bold, face).render(s, True, color, bg)
            self.cache[key] = surf
        return surf


# ============================================================ sound
class _LP:
    __slots__ = ("a", "y")

    def __init__(self, a):
        self.a = a
        self.y = 0.0

    def __call__(self, x):
        self.y += self.a * (x - self.y)
        return self.y


def _loopify(data, fade):
    n = len(data) - fade
    out = data[:n]
    for i in range(fade):
        k = i / fade
        out[i] = data[i] * k + data[n + i] * (1 - k)
    return out


class Sfx:
    """Процедурный синтез всех звуков — никаких внешних файлов."""

    LOOP_WIND, LOOP_SIREN, LOOP_HEART, LOOP_RUMBLE = 0, 1, 2, 3

    def __init__(self):
        self.ok = False
        self.muted = False
        self.sounds = {}
        self.cool = {}
        self.listener = V()
        try:
            init = pygame.mixer.get_init()
            if not init:
                pygame.mixer.init(22050, -16, 2, 512)
                init = pygame.mixer.get_init()
            if not init:
                return
            self.freq, _, self.ch = init
            pygame.mixer.set_num_channels(40)
            pygame.mixer.set_reserved(4)
        except pygame.error:
            return
        self.ok = True
        self._build()

    def _snd(self, data, vol=0.9):
        peak = max(1e-6, max(abs(x) for x in data))
        k = vol / peak * 32767
        mono = array.array("h", [int(x * k) for x in data])
        if self.ch == 1:
            buf = mono
        else:
            buf = array.array("h", bytes(len(mono) * 2 * self.ch))
            for c in range(self.ch):
                buf[c :: self.ch] = mono
        return pygame.mixer.Sound(buffer=buf.tobytes())

    def _build(self):
        sr = self.freq
        rr = random.Random(7)

        # таблица белого шума из os.urandom: на порядок быстрее random() в цикле
        nz = itertools.cycle(
            [(b - 127.5) / 127.5 for b in os.urandom(sr * 3 + 7919)]
        ).__next__

        def n_of(d):
            return int(sr * d)

        S = self.sounds
        sin, exp = math.sin, math.exp

        # --- выстрелы
        lp = _LP(0.35)
        S["pistol"] = self._snd(
            [
                lp(nz()) * exp(-t * 24)
                + sin(TAU * 150 * t - t * t * 500) * exp(-t * 30) * 0.9
                for t in (i / sr for i in range(n_of(0.28)))
            ],
            0.75,
        )
        lp = _LP(0.5)
        S["rifle"] = self._snd(
            [
                lp(nz()) * exp(-t * 32) + sin(TAU * 190 * t) * exp(-t * 42) * 0.8
                for t in (i / sr for i in range(n_of(0.2)))
            ],
            0.6,
        )
        lp, lp2 = _LP(0.2), _LP(0.04)
        S["shotgun"] = self._snd(
            [
                lp(nz()) * exp(-t * 10)
                + sin(TAU * 72 * t) * exp(-t * 13) * 1.1
                + lp2(nz()) * exp(-t * 4) * 2.0
                for t in (i / sr for i in range(n_of(0.65)))
            ],
            0.95,
        )
        # --- взрыв
        lp, lp2 = _LP(0.06), _LP(0.6)
        S["boom"] = self._snd(
            [
                lp(nz()) * exp(-t * 2.3) * 2.5
                + sin(TAU * (55 - 18 * t) * t) * exp(-t * 3.2) * 1.2
                + lp2(nz()) * exp(-t * 40) * 0.6
                for t in (i / sr for i in range(n_of(2.0)))
            ],
            1.0,
        )
        lp = _LP(0.05)
        S["slam"] = self._snd(
            [
                lp(nz()) * exp(-t * 4) * 2.4
                + sin(TAU * (42 - 14 * t) * t) * exp(-t * 4) * 1.4
                for t in (i / sr for i in range(n_of(1.2)))
            ],
            1.0,
        )
        # --- попадания
        lp = _LP(0.25)
        S["hit"] = self._snd(
            [lp(nz()) * exp(-t * 45) for t in (i / sr for i in range(n_of(0.09)))], 0.5
        )
        lp = _LP(0.12)
        S["gore"] = self._snd(
            [
                lp(nz()) * exp(-t * 9) * (1 + 0.7 * sin(TAU * 28 * t))
                for t in (i / sr for i in range(n_of(0.35)))
            ],
            0.7,
        )
        lp = _LP(0.8)
        S["tink"] = self._snd(
            [
                lp(nz()) * exp(-t * 90) * 0.3 + sin(TAU * 3200 * t) * exp(-t * 60) * 0.4
                for t in (i / sr for i in range(n_of(0.08)))
            ],
            0.35,
        )
        lp = _LP(0.1)
        S["hurt"] = self._snd(
            [
                lp(nz()) * exp(-t * 12)
                + sin(TAU * (170 - 200 * t) * t) * exp(-t * 10) * 0.8
                for t in (i / sr for i in range(n_of(0.25)))
            ],
            0.7,
        )

        # --- интерфейс и подбор
        def tone_seq(notes, each, vol=0.5, shape=0.3):
            out = []
            for f in notes:
                for i in range(n_of(each)):
                    t = i / sr
                    env = min(1, t * 200) * exp(-t * 9)
                    out.append(
                        (sin(TAU * f * t) + shape * math.copysign(1, sin(TAU * f * t)))
                        * env
                    )
            return self._snd(out, vol)

        S["pickup"] = tone_seq([660, 990], 0.08, 0.45)
        S["beep"] = tone_seq([1750], 0.06, 0.32, 0.0)
        S["gbeep"] = tone_seq([2400], 0.035, 0.25, 0.0)
        out = []
        for i in range(n_of(1.1)):
            t = i / sr
            v = 0.0
            for j, f in enumerate((523, 659, 784, 1046, 1318)):
                tt = t - j * 0.07
                if tt > 0:
                    v += (
                        sin(TAU * f * tt)
                        * exp(-tt * 3.5)
                        * (0.6 + 0.4 * sin(TAU * 9 * tt))
                    )
            out.append(v)
        S["artifact"] = self._snd(out, 0.55)
        S["click"] = self._snd(
            [nz() * exp(-t * 1200) for t in (i / sr for i in range(n_of(0.008)))], 0.5
        )

        def clicks(times, d):
            lpc = _LP(0.7)
            out = []
            for i in range(n_of(d)):
                t = i / sr
                v = 0.0
                for t0 in times:
                    if t >= t0:
                        v += exp(-(t - t0) * 140)
                out.append(lpc(nz()) * v)
            return out

        S["reload"] = self._snd(clicks((0.0, 0.32), 0.45), 0.45)
        S["empty"] = self._snd(clicks((0.0,), 0.05), 0.3)
        # --- монстры
        lp = _LP(0.08)
        out = []
        ph = 0.0
        for i in range(n_of(0.7)):
            t = i / sr
            f = 70 + 22 * sin(TAU * 7 * t)
            ph += f / sr
            saw = (ph % 1.0) * 2 - 1
            env = min(1, t * 12) * exp(-t * 3)
            out.append(lp(saw * (0.7 + 0.5 * nz())) * env)
        S["growl"] = self._snd(out, 0.6)
        lp = _LP(0.06)
        out = []
        ph = 0.0
        for i in range(n_of(1.7)):
            t = i / sr
            f = 48 + 16 * sin(TAU * 5 * t) + 25 * exp(-t * 2)
            ph += f / sr
            saw = (ph % 1.0) * 2 - 1
            env = min(1, t * 6) * exp(-t * 1.6)
            out.append(lp(saw + 0.6 * nz()) * env)
        S["roar"] = self._snd(out, 0.9)
        out = []
        lp = _LP(0.3)
        for i in range(n_of(0.22)):
            t = i / sr
            out.append(
                sin(TAU * (650 - 1800 * t) * t) * exp(-t * 14) * 0.7
                + lp(nz()) * exp(-t * 20) * 0.4
            )
        S["spit"] = self._snd(out, 0.45)
        # --- движение
        out = []
        lp = _LP(0.05)
        d = 0.32
        for i in range(n_of(d)):
            t = i / sr
            lp.a = 0.05 + 0.35 * (t / d)
            out.append(lp(nz()) * sin(math.pi * t / d))
        S["whoosh"] = self._snd(out, 0.5)
        # --- аномалии
        out = []
        lp = _LP(0.9)
        sq = 1.0
        for i in range(n_of(0.4)):
            t = i / sr
            if rr.random() < 0.012:
                sq = -sq
            out.append(
                (sq * 0.6 + lp(nz()) * 0.5)
                * exp(-t * 7)
                * (0.6 + 0.4 * sin(TAU * 120 * t))
            )
        S["zap"] = self._snd(out, 0.55)
        out = []
        lp = _LP(0.12)
        d = 1.1
        for i in range(n_of(d)):
            t = i / sr
            out.append(
                lp(nz())
                * sin(math.pi * t / d)
                * (0.7 + 0.3 * sin(TAU * 13 * t + rr.random()))
            )
        S["fire"] = self._snd(out, 0.6)
        # --- погода и выброс
        out = []
        lp, lp2 = _LP(0.025), _LP(0.5)
        bursts = [rr.uniform(0, 2.2) for _ in range(5)]
        for i in range(n_of(3.0)):
            t = i / sr
            env = exp(-t * 1.1) * 0.6
            for b in bursts:
                if t > b:
                    env += exp(-(t - b) * 3) * 0.35
            out.append(lp(nz()) * env * 3 + lp2(nz()) * exp(-t * 18) * 0.5)
        S["thunder"] = self._snd(out, 0.9)
        out = []
        ph = 0.0
        for i in range(n_of(3.2)):
            t = i / sr
            f = 560 + 240 * sin(TAU * t / 1.5 - math.pi / 2)
            ph += TAU * f / sr
            out.append(math.tanh(2.6 * sin(ph)) * 0.6 + 0.25 * sin(2 * ph))
        S["siren"] = self._snd(_loopify(out, n_of(0.2)), 0.42)
        out = []
        for i in range(n_of(0.9)):
            t = i / sr
            v = 0.0
            for t0, a in ((0.0, 1.0), (0.24, 0.7)):
                if t >= t0:
                    v += sin(TAU * 52 * (t - t0)) * exp(-(t - t0) * 22) * a
            out.append(v)
        S["heart"] = self._snd(out, 0.8)
        out = []
        lp, lp2 = _LP(0.018), _LP(0.4)
        for i in range(n_of(5.4)):
            t = i / sr
            gust = 0.55 + 0.45 * sin(TAU * t / 5.0 * 2) * sin(TAU * t / 5.0 * 3 + 1)
            n = nz()
            hiss = n - lp2(n)
            out.append(lp(nz()) * gust * 6 + hiss * 0.12)
        S["wind"] = self._snd(_loopify(out, n_of(0.4)), 0.55)
        out = []
        lp = _LP(0.012)
        for i in range(n_of(4.3)):
            t = i / sr
            out.append(
                lp(nz()) * (0.8 + 0.2 * sin(TAU * 0.5 * t)) + sin(TAU * 38 * t) * 0.04
            )
        S["rumble"] = self._snd(_loopify(out, n_of(0.3)), 0.9)

    # --- проигрывание
    def play(self, name, vol=1.0, pos=None, cd=0.0):
        if not self.ok or self.muted:
            return
        now = pygame.time.get_ticks() / 1000.0
        if cd:
            if now - self.cool.get(name, -9.0) < cd:
                return
            self.cool[name] = now
        left = right = vol
        if pos is not None:
            dx = pos[0] - self.listener.x
            dy = pos[1] - self.listener.y
            att = 1.0 - math.hypot(dx, dy) / 1400.0
            if att <= 0.02:
                return
            pan = clamp(dx / 700.0, -1.0, 1.0)
            left = vol * att * (1 - max(0.0, pan) * 0.75)
            right = vol * att * (1 + min(0.0, pan) * 0.75)
        ch = self.sounds[name].play()
        if ch is not None:
            ch.set_volume(clamp(left, 0, 1), clamp(right, 0, 1))

    def loop(self, idx, name, vol):
        if not self.ok:
            return
        ch = pygame.mixer.Channel(idx)
        if not ch.get_busy():
            ch.play(self.sounds[name], loops=-1)
        ch.set_volume(0.0 if self.muted else clamp(vol, 0, 1))

    def stop(self, idx):
        if self.ok:
            pygame.mixer.Channel(idx).stop()

    def toggle_mute(self):
        if not self.ok:
            return
        self.muted = not self.muted
        if self.muted:
            for i in range(4):
                pygame.mixer.Channel(i).set_volume(0.0)


# ============================================================ data
WEAPONS = [
    dict(
        name="ПМ",
        key="pistol",
        dmg=24,
        rate=0.17,
        mag=12,
        reserve=None,
        reload=0.85,
        spread=0.025,
        pellets=1,
        speed=1500,
        knock=160,
        shake=0.10,
        bloom=0.03,
        recoil=40,
        kick=6,
        gun=18,
        vol=0.55,
    ),
    dict(
        name="ОБРЕЗ",
        key="shotgun",
        dmg=12,
        rate=0.6,
        mag=2,
        reserve=14,
        reload=1.2,
        spread=0.2,
        pellets=10,
        speed=1300,
        knock=330,
        shake=0.42,
        bloom=0.08,
        recoil=230,
        kick=22,
        gun=26,
        vol=0.85,
    ),
    dict(
        name="АВТОМАТ",
        key="rifle",
        dmg=16,
        rate=0.09,
        mag=30,
        reserve=60,
        reload=1.45,
        spread=0.05,
        pellets=1,
        speed=1700,
        knock=110,
        shake=0.12,
        bloom=0.022,
        recoil=30,
        kick=5,
        gun=30,
        vol=0.45,
    ),
]

MUTANTS = {
    "runner": dict(
        name="Шныга", r=11, hp=28, speed=235, dmg=7, score=10, color=(132, 66, 54)
    ),
    "brute": dict(
        name="Шатун", r=26, hp=280, speed=80, dmg=22, score=60, color=(104, 82, 66)
    ),
    "spitter": dict(
        name="Плевун", r=15, hp=55, speed=115, dmg=10, score=30, color=(92, 110, 58)
    ),
    "phantom": dict(
        name="Морок", r=14, hp=75, speed=170, dmg=14, score=40, color=(70, 58, 96)
    ),
    "boss": dict(
        name="КОЛОСС", r=50, hp=2600, speed=66, dmg=30, score=1500, color=(116, 58, 50)
    ),
}

ARTIFACTS = {
    "kaplya": dict(
        name="Капля", color=(90, 170, 255), w=3.0, score=150, text="+40 к здоровью"
    ),
    "svetlyak": dict(
        name="Светляк",
        color=(255, 230, 100),
        w=3.0,
        score=150,
        text="радиация выведена",
    ),
    "ezh": dict(
        name="Ёж", color=(255, 120, 50), w=2.0, score=200, text="урон +60% на 20 с"
    ),
    "vihr": dict(
        name="Вихрь",
        color=(90, 255, 220),
        w=2.0,
        score=200,
        text="скорость +35% на 20 с",
    ),
    "serdce": dict(
        name="Сердце Зоны",
        color=(255, 70, 150),
        w=0.6,
        score=600,
        text="полное исцеление и щит",
    ),
}

PICKUPS = {
    "ammo": ((235, 185, 70), "патроны"),
    "med": ((240, 240, 240), "аптечка +35"),
    "gren": ((130, 190, 90), "граната"),
    "antirad": ((240, 220, 60), "антирад -50"),
}


# ============================================================ world
class Solid:
    __slots__ = ("kind", "rect", "pos", "r", "surf", "alive", "hp", "fuse")

    def __init__(self, kind, rect=None, pos=None, r=0, surf=None):
        self.kind = kind
        self.rect = rect
        self.pos = pos
        self.r = r
        self.surf = surf
        self.alive = True
        self.hp = 30.0
        self.fuse = -1.0


class World:
    def __init__(self, seed=None):
        self.rng = random.Random(seed)
        self.terrain = pygame.Surface((WORLD, WORLD), 0, 32)
        self.solids = []
        self.shelters = []
        self.anomaly_spots = []
        self.hotspots = []
        self.road_pts = []
        self.grid = {}
        self._ground()
        self._roads()
        self._shelters()
        self._buildings()
        self._wrecks()
        self._anomalies()
        self._hotspots()
        self._trees()
        self._barrels()
        self._details()
        self._border()
        brighten(self.terrain, 1.55)
        for s in self.solids:
            self._add_grid(s)
            if s.kind == "building":
                brighten(s.surf, 1.3)
        self.rect_solids = [s for s in self.solids if s.rect is not None]
        self.minimap = self._minimap()

    # ---- placement
    def free(self, x, y, rad, center_clear=280):
        if not (90 + rad < x < WORLD - 90 - rad and 90 + rad < y < WORLD - 90 - rad):
            return False
        if center_clear and math.hypot(x - CENTER.x, y - CENTER.y) < center_clear:
            return False
        for s in self.solids:
            if s.rect is not None:
                if s.rect.inflate(rad * 2, rad * 2).collidepoint(x, y):
                    return False
            elif math.hypot(x - s.pos.x, y - s.pos.y) < rad + s.r:
                return False
        for sh in self.shelters:
            if sh.inflate(rad * 2 + 40, rad * 2 + 40).collidepoint(x, y):
                return False
        for _kind, p, r in self.anomaly_spots:
            if math.hypot(x - p.x, y - p.y) < r + rad:
                return False
        return True

    # ---- generation
    def _ground(self):
        R, t = self.rng, self.terrain
        t.fill((38, 44, 34))
        pal = [
            (44, 52, 38),
            (34, 40, 30),
            (50, 50, 38),
            (30, 34, 28),
            (46, 44, 34),
            (40, 48, 36),
            (56, 56, 42),
            (36, 36, 32),
        ]
        for _ in range(700):
            pygame.draw.circle(
                t,
                R.choice(pal),
                (R.randrange(WORLD), R.randrange(WORLD)),
                R.randint(30, 150),
            )
        small = pygame.transform.smoothscale(t, (WORLD // 12, WORLD // 12))
        pygame.transform.smoothscale(small, (WORLD, WORLD), t)
        for _ in range(2600):
            c = R.choice(pal)
            c = scale_col(c, R.uniform(0.8, 1.15))
            pygame.draw.circle(
                t, c, (R.randrange(WORLD), R.randrange(WORLD)), R.randint(3, 16)
            )

    def _roads(self):
        R, t = self.rng, self.terrain
        for n in range(3):
            if n == 0:
                pts = [V(-60, R.randint(500, 1900))] + [
                    V(x, R.randint(400, 2000)) for x in (600, 1200, 1800)
                ]
                pts.append(V(WORLD + 60, R.randint(500, 1900)))
            elif n == 1:
                pts = [V(R.randint(500, 1900), -60)] + [
                    V(R.randint(400, 2000), y) for y in (600, 1200, 1800)
                ]
                pts.append(V(R.randint(500, 1900), WORLD + 60))
            else:
                pts = [
                    V(-60, R.randint(100, 700)),
                    V(R.randint(700, 1100), R.randint(500, 900)),
                    V(R.randint(1300, 1700), R.randint(1500, 1900)),
                    V(R.randint(1700, 2300), WORLD + 60),
                ]
            curve = catmull(pts, 7)
            w = R.randint(28, 36)
            for p in curve:
                pygame.draw.circle(t, (40, 38, 34), p, w + 8)
            for p in curve:
                pygame.draw.circle(t, (50, 50, 49), p, w)
            for i, p in enumerate(curve):
                if i % 4 == 0:
                    pygame.draw.circle(
                        t,
                        scale_col((50, 50, 49), R.uniform(0.85, 1.1)),
                        p + V(R.uniform(-w, w), R.uniform(-w, w)) * 0.7,
                        R.randint(4, 12),
                    )
                if i % 9 == 0 and i + 3 < len(curve):
                    pygame.draw.line(t, (104, 102, 86), curve[i], curve[i + 3], 3)
                if R.random() < 0.04:
                    pygame.draw.circle(
                        t,
                        (28, 28, 28),
                        p + V(R.uniform(-w, w), R.uniform(-w, w)) * 0.6,
                        R.randint(5, 11),
                    )
            for _ in range(len(curve) // 6):
                p = R.choice(curve) + V(R.uniform(-w, w), R.uniform(-w, w)) * 0.8
                pl = [p]
                for _k in range(R.randint(3, 6)):
                    pl.append(pl[-1] + V(R.uniform(-14, 14), R.uniform(-14, 14)))
                pygame.draw.lines(t, (32, 32, 32), False, pl, 1)
            self.road_pts.extend(curve[::25])

    def _shelters(self):
        R, t = self.rng, self.terrain
        font = pygame.font.SysFont("consolas", 20, bold=True)
        for qx, qy in ((560, 560), (1840, 560), (560, 1840), (1840, 1840)):
            x = qx + R.randint(-160, 160)
            y = qy + R.randint(-160, 160)
            rect = pygame.Rect(0, 0, 184, 140)
            rect.center = (x, y)
            self.shelters.append(rect)
            pygame.draw.rect(t, (30, 30, 28), rect.inflate(16, 16))
            pygame.draw.rect(t, (88, 90, 86), rect)
            inner = rect.inflate(-24, -24)
            t.set_clip(rect)
            pygame.draw.rect(t, (196, 160, 40), rect)
            for k in range(-rect.h, rect.w + rect.h, 22):
                pygame.draw.line(
                    t,
                    (30, 28, 24),
                    (rect.left + k, rect.top),
                    (rect.left + k - rect.h, rect.bottom),
                    9,
                )
            t.set_clip(None)
            pygame.draw.rect(t, (84, 86, 82), inner)
            for _ in range(30):
                pygame.draw.circle(
                    t,
                    scale_col((84, 86, 82), R.uniform(0.8, 1.1)),
                    (
                        R.randint(inner.left, inner.right),
                        R.randint(inner.top, inner.bottom),
                    ),
                    R.randint(2, 7),
                )
            hc = (inner.centerx, inner.centery + 14)
            pygame.draw.circle(t, (52, 54, 52), hc, 24)
            pygame.draw.circle(t, (34, 36, 34), hc, 24, 4)
            pygame.draw.line(
                t, (34, 36, 34), (hc[0] - 18, hc[1]), (hc[0] + 18, hc[1]), 4
            )
            label = font.render("УКРЫТИЕ", True, (170, 172, 160))
            t.blit(label, (inner.centerx - label.get_width() // 2, inner.top + 6))

    def _make_roof(self, w, h):
        R = self.rng
        s = pygame.Surface((w, h), 0, 32)
        base = R.choice([(76, 76, 72), (68, 66, 62), (82, 78, 70), (64, 68, 66)])
        s.fill(base)
        step = R.choice([38, 46, 58])
        for x in range(step, w, step):
            pygame.draw.line(s, scale_col(base, 0.85), (x, 0), (x, h), 2)
        for y in range(step, h, step):
            pygame.draw.line(s, scale_col(base, 0.85), (0, y), (w, y), 2)
        for _ in range(w * h // 1300):
            c = R.choice(
                [scale_col(base, R.uniform(0.75, 1.15)), (58, 70, 48), (86, 66, 50)]
            )
            pygame.draw.circle(s, c, (R.randrange(w), R.randrange(h)), R.randint(3, 18))
        for _ in range(R.randint(4, 9)):
            pl = [V(R.randrange(w), R.randrange(h))]
            for _k in range(R.randint(3, 8)):
                pl.append(pl[-1] + V(R.uniform(-22, 22), R.uniform(-22, 22)))
            pygame.draw.lines(s, (38, 38, 36), False, pl, 1)
        for _ in range(R.randint(0, 2)):
            cx, cy = R.randint(30, w - 30), R.randint(30, h - 30)
            pts = [
                (
                    cx + math.cos(a) * R.uniform(10, 26),
                    cy + math.sin(a) * R.uniform(10, 26),
                )
                for a in [k * TAU / 9 for k in range(9)]
            ]
            pygame.draw.polygon(
                s, (110, 108, 100), [(px + 3, py + 3) for px, py in pts]
            )
            pygame.draw.polygon(s, (16, 16, 16), pts)
        for _ in range(R.randint(1, 3)):
            bw, bh = R.randint(18, 34), R.randint(14, 26)
            bx, by = R.randint(8, w - bw - 8), R.randint(8, h - bh - 8)
            pygame.draw.rect(s, (40, 40, 40), (bx + 4, by + 5, bw, bh))
            pygame.draw.rect(s, scale_col(base, 1.25), (bx, by, bw, bh))
            for k in range(by + 4, by + bh - 2, 4):
                pygame.draw.line(
                    s, scale_col(base, 0.7), (bx + 3, k), (bx + bw - 3, k), 1
                )
        pygame.draw.rect(s, scale_col(base, 1.3), (0, 0, w, h), 6)
        pygame.draw.line(s, scale_col(base, 0.55), (0, h - 3), (w, h - 3), 6)
        pygame.draw.line(s, scale_col(base, 0.55), (w - 3, 0), (w - 3, h), 6)
        return s

    def _bake_shadow(self, rect, off=(16, 20)):
        sh = pygame.Surface((rect.w + 40, rect.h + 40), pygame.SRCALPHA)
        for i, a in enumerate((40, 50, 60)):
            pygame.draw.rect(
                sh,
                (0, 0, 0, a),
                (
                    off[0] - 6 + i * 3,
                    off[1] - 6 + i * 3,
                    rect.w + 8 - i * 6,
                    rect.h + 8 - i * 6,
                ),
                border_radius=6,
            )
        self.terrain.blit(sh, rect.topleft)

    def _buildings(self):
        R, t = self.rng, self.terrain
        placed = 0
        for _ in range(500):
            if placed >= 15:
                break
            w, h = R.randint(130, 300), R.randint(110, 240)
            x, y = R.randint(120, WORLD - 120 - w), R.randint(120, WORLD - 120 - h)
            rect = pygame.Rect(x, y, w, h)
            if rect.inflate(560, 560).collidepoint(CENTER):
                continue
            if any(rect.colliderect(sh.inflate(220, 220)) for sh in self.shelters):
                continue
            if any(
                s.rect.inflate(170, 170).colliderect(rect)
                for s in self.solids
                if s.rect is not None
            ):
                continue
            self._bake_shadow(rect)
            for _k in range(R.randint(8, 18)):
                side = R.randrange(4)
                if side == 0:
                    p = (R.randint(rect.left, rect.right), rect.top - R.randint(4, 30))
                elif side == 1:
                    p = (
                        R.randint(rect.left, rect.right),
                        rect.bottom + R.randint(4, 30),
                    )
                elif side == 2:
                    p = (rect.left - R.randint(4, 30), R.randint(rect.top, rect.bottom))
                else:
                    p = (
                        rect.right + R.randint(4, 30),
                        R.randint(rect.top, rect.bottom),
                    )
                pygame.draw.rect(
                    t,
                    scale_col((80, 78, 72), R.uniform(0.6, 1.1)),
                    (p[0], p[1], R.randint(3, 10), R.randint(3, 8)),
                )
            self.solids.append(Solid("building", rect=rect, surf=self._make_roof(w, h)))
            placed += 1

    def _wrecks(self):
        R = self.rng
        placed = 0
        tries = 0
        while placed < 11 and tries < 300:
            tries += 1
            p = R.choice(self.road_pts) + V(R.uniform(-40, 40), R.uniform(-40, 40))
            horiz = R.random() < 0.5
            w, h = (78, 36) if horiz else (36, 78)
            if not self.free(p.x, p.y, 60):
                continue
            rect = pygame.Rect(0, 0, w, h)
            rect.center = (int(p.x), int(p.y))
            s = pygame.Surface((w, h), pygame.SRCALPHA)
            body = R.choice([(96, 64, 44), (70, 76, 82), (64, 74, 56), (110, 100, 80)])
            pygame.draw.rect(s, body, (0, 0, w, h), border_radius=8)
            for _k in range(10):
                pygame.draw.circle(
                    s,
                    R.choice([(110, 60, 30), (70, 40, 24), scale_col(body, 0.7)]),
                    (R.randrange(w), R.randrange(h)),
                    R.randint(2, 7),
                )
            if horiz:
                pygame.draw.rect(
                    s, (24, 28, 32), (w * 0.28, 4, 10, h - 8), border_radius=3
                )
                pygame.draw.rect(
                    s,
                    scale_col(body, 1.15),
                    (w * 0.42, 5, w * 0.3, h - 10),
                    border_radius=4,
                )
                pygame.draw.rect(
                    s, (24, 28, 32), (w * 0.74, 5, 7, h - 10), border_radius=2
                )
            else:
                pygame.draw.rect(
                    s, (24, 28, 32), (4, h * 0.28, w - 8, 10), border_radius=3
                )
                pygame.draw.rect(
                    s,
                    scale_col(body, 1.15),
                    (5, h * 0.42, w - 10, h * 0.3),
                    border_radius=4,
                )
                pygame.draw.rect(
                    s, (24, 28, 32), (5, h * 0.74, w - 10, 7), border_radius=2
                )
            pygame.draw.rect(s, scale_col(body, 0.5), (0, 0, w, h), 2, border_radius=8)
            self._bake_shadow(rect, (8, 10))
            self.solids.append(Solid("wreck", rect=rect, surf=s))
            placed += 1

    def _anomalies(self):
        R, t = self.rng, self.terrain
        plan = ["vortex"] * 4 + ["spark"] * 5 + ["fire"] * 5 + ["acid"] * 4
        radius = {"vortex": 120, "spark": 80, "fire": 50, "acid": 65}
        for kind in plan:
            r = radius[kind]
            for _ in range(200):
                x, y = R.randint(200, WORLD - 200), R.randint(200, WORLD - 200)
                if math.hypot(x - CENTER.x, y - CENTER.y) < 340:
                    continue
                if not self.free(x, y, r + 40):
                    continue
                if any(
                    math.hypot(x - p.x, y - p.y) < 260
                    for _k, p, _r in self.anomaly_spots
                ):
                    continue
                p = V(x, y)
                self.anomaly_spots.append((kind, p, r))
                if kind == "vortex":
                    t.blit(soft_sprite(r, (14, 10, 20), 150, 0.9), (x - r, y - r))
                    for _k in range(90):
                        a = R.uniform(0, TAU)
                        d = R.uniform(r * 0.5, r * 1.15)
                        q = p + from_angle(a, d)
                        tang = from_angle(a + math.pi / 2, R.uniform(4, 12))
                        pygame.draw.line(t, (70, 64, 56), q - tang, q + tang, 2)
                elif kind == "spark":
                    t.blit(
                        soft_sprite(r + 20, (10, 14, 22), 170, 0.9),
                        (x - r - 20, y - r - 20),
                    )
                    for _k in range(14):
                        a = R.uniform(0, TAU)
                        pl = [p + from_angle(a, R.uniform(5, 20))]
                        for _j in range(5):
                            a += R.uniform(-0.5, 0.5)
                            pl.append(pl[-1] + from_angle(a, R.uniform(8, 18)))
                        pygame.draw.lines(t, (60, 76, 96), False, pl, 1)
                elif kind == "fire":
                    t.blit(
                        soft_sprite(r + 26, (6, 4, 2), 210, 0.7),
                        (x - r - 26, y - r - 26),
                    )
                    for _k in range(40):
                        pygame.draw.circle(
                            t,
                            R.choice([(60, 56, 52), (30, 22, 18), (80, 44, 20)]),
                            p + V(R.uniform(-r, r), R.uniform(-r, r)),
                            R.randint(1, 4),
                        )
                else:
                    t.blit(
                        soft_sprite(r + 30, (74, 70, 30), 120, 0.7),
                        (x - r - 30, y - r - 30),
                    )
                break

    def _hotspots(self):
        R, t = self.rng, self.terrain
        for _ in range(9):
            for _k in range(100):
                x, y = R.randint(200, WORLD - 200), R.randint(200, WORLD - 200)
                if math.hypot(x - CENTER.x, y - CENTER.y) < 380:
                    continue
                r = R.randint(110, 200)
                self.hotspots.append((V(x, y), r, R.uniform(5, 12)))
                t.blit(soft_sprite(r, (110, 112, 30), 55, 0.7), (x - r, y - r))
                for _j in range(r // 3):
                    q = V(x, y) + from_angle(R.uniform(0, TAU), R.uniform(0, r))
                    pygame.draw.line(
                        t,
                        (110, 100, 50),
                        q,
                        q + V(R.uniform(-4, 4), R.uniform(-6, -2)),
                        1,
                    )
                sp = V(x, y) + from_angle(R.uniform(0, TAU), r * 0.95)
                pygame.draw.line(t, (60, 50, 40), sp, sp + V(0, 14), 2)
                pygame.draw.polygon(
                    t,
                    (200, 170, 40),
                    [(sp.x, sp.y - 12), (sp.x - 9, sp.y + 3), (sp.x + 9, sp.y + 3)],
                )
                pygame.draw.polygon(
                    t,
                    (30, 26, 20),
                    [(sp.x, sp.y - 12), (sp.x - 9, sp.y + 3), (sp.x + 9, sp.y + 3)],
                    1,
                )
                pygame.draw.circle(t, (30, 26, 20), (sp.x, sp.y - 2), 2)
                break

    def _trees(self):
        R, t = self.rng, self.terrain
        placed = 0
        for _ in range(1400):
            if placed >= 85:
                break
            x, y = R.randint(120, WORLD - 120), R.randint(120, WORLD - 120)
            if not self.free(x, y, 34, 200):
                continue
            cr = R.randint(30, 50)
            s = pygame.Surface((cr * 2, cr * 2), pygame.SRCALPHA)
            for _k in range(R.randint(6, 11)):
                a = R.uniform(0, TAU)
                d = R.uniform(0.5, 0.95) * cr
                end = V(cr, cr) + from_angle(a, d)
                pygame.draw.line(s, (54, 44, 34, 255), (cr, cr), end, R.randint(2, 4))
                for _j in range(2):
                    b = a + R.uniform(-0.8, 0.8)
                    mid = V(cr, cr) + from_angle(a, d * R.uniform(0.4, 0.8))
                    pygame.draw.line(
                        s, (58, 48, 38, 255), mid, mid + from_angle(b, d * 0.4), 1
                    )
            for _k in range(R.randint(5, 12)):
                q = V(cr, cr) + from_angle(R.uniform(0, TAU), R.uniform(0, cr * 0.7))
                col = R.choice([(46, 54, 34), (56, 58, 36), (66, 60, 38), (40, 46, 32)])
                pygame.draw.circle(
                    s, (col[0], col[1], col[2], 215), q, R.randint(6, 14)
                )
            pygame.draw.circle(s, (48, 38, 30, 255), (cr, cr), 9)
            t.blit(soft_sprite(cr, (0, 0, 0), 90, 0.9), (x - cr + 14, y - cr + 16))
            self.solids.append(Solid("tree", pos=V(x, y), r=11, surf=s))
            placed += 1

    def _barrels(self):
        R = self.rng
        bld = [s for s in self.solids if s.kind == "building"]
        count = 0
        for _ in range(400):
            if count >= 26 or not bld:
                break
            b = R.choice(bld).rect
            side = R.randrange(4)
            if side == 0:
                p = V(R.randint(b.left, b.right), b.top - 22)
            elif side == 1:
                p = V(R.randint(b.left, b.right), b.bottom + 22)
            elif side == 2:
                p = V(b.left - 22, R.randint(b.top, b.bottom))
            else:
                p = V(b.right + 22, R.randint(b.top, b.bottom))
            ok = all(
                math.hypot(p.x - s.pos.x, p.y - s.pos.y) > 30
                for s in self.solids
                if s.kind == "barrel"
            )
            if ok and 120 < p.x < WORLD - 120 and 120 < p.y < WORLD - 120:
                self.solids.append(Solid("barrel", pos=p, r=12))
                count += 1

    def _details(self):
        R, t = self.rng, self.terrain
        greens = [(62, 78, 46), (72, 84, 50), (56, 68, 42), (86, 82, 52), (92, 86, 56)]
        for _ in range(9000):
            x, y = R.randrange(WORLD), R.randrange(WORLD)
            c = R.choice(greens)
            for _k in range(3):
                pygame.draw.line(
                    t, c, (x, y), (x + R.randint(-4, 4), y - R.randint(2, 7)), 1
                )
        for _ in range(16000):
            c = R.choice([(28, 30, 24), (60, 62, 50), (24, 26, 22), (70, 66, 56)])
            t.fill(
                c,
                (
                    R.randrange(WORLD),
                    R.randrange(WORLD),
                    R.randint(1, 2),
                    R.randint(1, 2),
                ),
            )
        for _ in range(500):
            p = (R.randrange(WORLD), R.randrange(WORLD))
            pygame.draw.circle(t, (78, 76, 70), p, R.randint(2, 5))
            pygame.draw.circle(t, (40, 40, 38), p, R.randint(2, 5), 1)
        for _ in range(60):
            p = V(R.randrange(WORLD), R.randrange(WORLD))
            rect = pygame.Rect(0, 0, R.randint(30, 80), R.randint(16, 40))
            rect.center = p
            pygame.draw.ellipse(t, (26, 32, 40), rect)
            pygame.draw.ellipse(
                t,
                (50, 60, 70),
                rect.inflate(-rect.w // 2, -rect.h // 2).move(-3, -2),
                1,
            )

    def _border(self):
        t = self.terrain
        m = 46
        dark = pygame.Surface((WORLD, m), pygame.SRCALPHA)
        dark.fill((0, 0, 0, 150))
        t.blit(dark, (0, 0))
        t.blit(dark, (0, WORLD - m))
        dark = pygame.transform.rotate(dark, 90)
        t.blit(dark, (0, 0))
        t.blit(dark, (WORLD - m, 0))
        for k in range(0, WORLD, 64):
            for p in ((k, m), (k, WORLD - m), (m, k), (WORLD - m, k)):
                pygame.draw.rect(t, (96, 96, 90), (p[0] - 4, p[1] - 4, 8, 8))
        for off in (-3, 3):
            pygame.draw.line(t, (70, 70, 66), (m, m + off), (WORLD - m, m + off), 1)
            pygame.draw.line(
                t, (70, 70, 66), (m, WORLD - m + off), (WORLD - m, WORLD - m + off), 1
            )
            pygame.draw.line(t, (70, 70, 66), (m + off, m), (m + off, WORLD - m), 1)
            pygame.draw.line(
                t, (70, 70, 66), (WORLD - m + off, m), (WORLD - m + off, WORLD - m), 1
            )

    def _minimap(self):
        mm = pygame.transform.smoothscale(self.terrain, (MM, MM))
        mm.fill((40, 40, 40), special_flags=pygame.BLEND_RGB_SUB)
        k = MM / WORLD
        for s in self.solids:
            if s.kind == "building":
                r = s.rect
                pygame.draw.rect(
                    mm,
                    (120, 120, 112),
                    (r.x * k, r.y * k, max(2, r.w * k), max(2, r.h * k)),
                )
        for sh in self.shelters:
            pygame.draw.rect(
                mm, (60, 200, 90), (sh.x * k, sh.y * k, sh.w * k, sh.h * k), 1
            )
        return mm

    # ---- spatial queries
    def _add_grid(self, s):
        if s.rect is not None:
            b = s.rect.inflate(128, 128)
        else:
            b = pygame.Rect(
                s.pos.x - s.r - 64, s.pos.y - s.r - 64, (s.r + 64) * 2, (s.r + 64) * 2
            )
        for cx in range(b.left // CELL, b.right // CELL + 1):
            for cy in range(b.top // CELL, b.bottom // CELL + 1):
                self.grid.setdefault((cx, cy), []).append(s)

    def near(self, x, y):
        return self.grid.get((int(x) // CELL, int(y) // CELL), ())

    def collide_circle(self, pos, r):
        hit = False
        for s in self.near(pos.x, pos.y):
            if s.rect is not None:
                rc = s.rect
                cx = clamp(pos.x, rc.left, rc.right)
                cy = clamp(pos.y, rc.top, rc.bottom)
                dx, dy = pos.x - cx, pos.y - cy
                d2 = dx * dx + dy * dy
                if d2 < r * r:
                    if d2 > 1e-6:
                        d = math.sqrt(d2)
                        k = (r - d) / d
                        pos.x += dx * k
                        pos.y += dy * k
                    else:
                        lft, rgt = pos.x - rc.left, rc.right - pos.x
                        top, bot = pos.y - rc.top, rc.bottom - pos.y
                        m = min(lft, rgt, top, bot)
                        if m == lft:
                            pos.x = rc.left - r
                        elif m == rgt:
                            pos.x = rc.right + r
                        elif m == top:
                            pos.y = rc.top - r
                        else:
                            pos.y = rc.bottom + r
                    hit = True
            elif s.alive:
                dx, dy = pos.x - s.pos.x, pos.y - s.pos.y
                rr = r + s.r
                d2 = dx * dx + dy * dy
                if 1e-6 < d2 < rr * rr:
                    d = math.sqrt(d2)
                    k = (rr - d) / d
                    pos.x += dx * k
                    pos.y += dy * k
                    hit = True
        return hit

    def blocked(self, x, y, r):
        for s in self.near(x, y):
            if s.rect is not None:
                if s.rect.inflate(r * 2, r * 2).collidepoint(x, y):
                    return True
            elif s.alive and math.hypot(x - s.pos.x, y - s.pos.y) < r + s.r:
                return True
        return False

    def raycast(self, p0, p1):
        best_t, best = 2.0, None
        dx, dy = p1.x - p0.x, p1.y - p0.y
        seg = math.hypot(dx, dy) or 1.0
        seen = set()
        for cell in (self.near(p0.x, p0.y), self.near(p1.x, p1.y)):
            for s in cell:
                if id(s) in seen:
                    continue
                seen.add(id(s))
                if s.rect is not None:
                    clip = s.rect.clipline(p0.x, p0.y, p1.x, p1.y)
                    if clip:
                        t = math.hypot(clip[0][0] - p0.x, clip[0][1] - p0.y) / seg
                        if t < best_t:
                            best_t, best = t, s
                elif s.alive:
                    t = seg_circle(p0.x, p0.y, dx, dy, s.pos.x, s.pos.y, s.r)
                    if t is not None and t < best_t:
                        best_t, best = t, s
        if best is None:
            return None
        return best_t, best

    def los_blocked(self, p0, p1):
        for s in self.rect_solids:
            if s.rect.clipline(p0.x, p0.y, p1.x, p1.y):
                return True
        return False


# ============================================================ entities
class Gun:
    def __init__(self, spec):
        self.spec = spec
        self.ammo = spec["mag"]
        self.reserve = spec["reserve"]
        self.reload_t = 0.0

    def can_reload(self):
        return (
            self.reload_t <= 0
            and self.ammo < self.spec["mag"]
            and (self.reserve is None or self.reserve > 0)
        )


class Player:
    def __init__(self, pos):
        self.pos = V(pos)
        self.vel = V()
        self.kb = V()
        self.ext = V()
        self.r = 13
        self.hp = 100.0
        self.hp_ghost = 100.0
        self.ghost_delay = 0.0
        self.rad = 0.0
        self.stamina = 100.0
        self.angle = 0.0
        self.guns = [Gun(s) for s in WEAPONS]
        self.wi = 0
        self.grenades = 3
        self.cooldown = 0.0
        self.dash_t = 0.0
        self.dash_cd = 0.0
        self.dash_dir = V(1, 0)
        self.invuln = 0.0
        self.buffs = {"damage": 0.0, "speed": 0.0, "shield": 0.0}
        self.flashlight = True
        self.spread = 0.0
        self.walk = 0.0
        self.alive = True
        self.slow = 1.0
        self.in_shelter = False
        self.muzzle = V(pos)

    @property
    def gun(self):
        return self.guns[self.wi]


class Mutant:
    def __init__(self, kind, pos, cycle):
        sp = MUTANTS[kind]
        self.kind = kind
        self.sp = sp
        self.pos = V(pos)
        self.vel = V()
        self.kb = V()
        self.r = sp["r"]
        mult = 1 + 0.2 * cycle
        self.maxhp = self.hp = sp["hp"] * mult
        self.speed = sp["speed"] * (1 + 0.05 * cycle) * random.uniform(0.9, 1.1)
        self.dmg = sp["dmg"]
        self.flash = 0.0
        self.bite_cd = 0.5
        self.anim = random.random() * 10
        self.seed = random.random() * 10
        self.state = "walk"
        self.st = 0.0
        self.cd = random.uniform(1.0, 3.0)
        self.cd2 = 6.0
        self.facing = 0.0
        self.dead = False
        self.stuck_t = 0.4
        self.avoid = 0.0
        self.avoid_sign = 1
        self.last = V(pos)
        self.vis = 0.0
        self.charge_dir = V()
        self.slow = 1.0
        self.rage = False
        self.strafe = random.choice((-1, 1))
        self.surf = (
            pygame.Surface((self.r * 5, self.r * 5), pygame.SRCALPHA)
            if kind == "phantom"
            else None
        )


class P:
    __slots__ = (
        "kind",
        "x",
        "y",
        "vx",
        "vy",
        "life",
        "max",
        "size",
        "color",
        "drag",
        "z",
        "vz",
        "glow",
        "grow",
    )

    def __init__(
        self,
        kind,
        x,
        y,
        vx,
        vy,
        life,
        size,
        color,
        drag=2.5,
        z=0.0,
        vz=0.0,
        glow=False,
        grow=0.0,
    ):
        self.kind = kind
        self.x, self.y, self.vx, self.vy = x, y, vx, vy
        self.life = self.max = life
        self.size = size
        self.color = color
        self.drag = drag
        self.z, self.vz = z, vz
        self.glow = glow
        self.grow = grow


class Obj:
    """Универсальный контейнер для мелких сущностей (пули, гранаты, кольца...)."""

    def __init__(self, **kw):
        self.__dict__.update(kw)


class Anomaly:
    def __init__(self, kind, pos, r):
        self.kind = kind
        self.pos = V(pos)
        self.r = r
        self.t = random.random() * 10
        self.cd = random.uniform(0.5, 2.0)
        self.state = "idle"
        self.st = 0.0
        self.debris = (
            [
                [
                    random.uniform(0, TAU),
                    random.uniform(10, r),
                    random.uniform(1.0, 2.5),
                ]
                for _ in range(42)
            ]
            if kind == "vortex"
            else []
        )
        self.pool = None
        if kind == "acid":
            s = pygame.Surface((r * 2 + 20, r * 2 + 20), pygame.SRCALPHA)
            c = r + 10
            for _ in range(16):
                q = V(c, c) + from_angle(
                    random.uniform(0, TAU), random.uniform(0, r * 0.55)
                )
                pygame.draw.circle(
                    s, (70, 170, 50, 120), q, random.randint(r // 3, r // 2 + 4)
                )
            for _ in range(10):
                q = V(c, c) + from_angle(
                    random.uniform(0, TAU), random.uniform(0, r * 0.5)
                )
                pygame.draw.circle(s, (150, 240, 90, 90), q, random.randint(4, 12))
            self.pool = s


class Inp:
    def __init__(self):
        self.keys = set()
        self.click = False
        self.rclick = False
        self.wheel = 0
        self.focus_lost = False
        self.move = V()
        self.sprint = False
        self.fire = False
        self.aim = V(W / 2, H / 2)


# ============================================================ game
class Game:
    def __init__(self, screen):
        self.screen = screen
        self.clock = pygame.time.Clock()
        self.fonts = Fonts()
        self.loading("Синтез звуков Зоны...")
        self.sfx = Sfx()
        self.lightmap = pygame.Surface((LW, LH), 0, 32)
        self.flashmap = pygame.Surface((LW, LH), 0, 32)
        self.lm_big = pygame.Surface((W, H), 0, 32)
        self.tint = pygame.Surface((W, H), 0, 32)
        self.tint_small = pygame.Surface((LW, LH), 0, 32)
        self.cone = make_cone(300, 27)
        self.vignette = make_vignette((0, 0, 0), 215)
        self.vig_add = {
            "red": make_add_vignette((190, 10, 6)),
            "green": make_add_vignette((70, 150, 10)),
        }
        self.vig_levels = {}
        self.grain = [
            make_grain_sheet(make_grain(256)),
            make_grain_sheet(make_grain(256, 5, 6)),
        ]
        self.record = self.load_record()
        self.running = True
        self.real_time = 0.0
        self.show_fps = False
        self.fog = [
            [
                random.uniform(0, W + 600),
                random.uniform(0, H + 600),
                random.uniform(10, 30),
                random.randint(220, 300),
            ]
            for _ in range(5)
        ]
        self.rain = [
            [
                random.uniform(0, W),
                random.uniform(0, H),
                random.uniform(900, 1300),
                random.uniform(10, 22),
            ]
            for _ in range(230)
        ]
        self.new_world()
        self.state = "title"

    # ---------------------------------------------------------------- setup
    def loading(self, text):
        self.screen.fill((6, 8, 6))
        t = self.fonts.text(text, 26, HUD_DIM)
        self.screen.blit(t, (W // 2 - t.get_width() // 2, H // 2 - 13))
        pygame.display.flip()
        pygame.event.pump()

    def load_record(self):
        try:
            return int(RECORD_FILE.read_text(encoding="utf-8").strip() or 0)
        except (OSError, ValueError):
            return 0

    def save_record(self):
        if self.score > self.record:
            self.record = self.score
            self.new_record = True
            try:
                RECORD_FILE.write_text(str(self.record), encoding="utf-8")
            except OSError:
                pass

    def new_world(self):
        self.loading("Зона формируется...")
        self.world = World()
        self.anomalies = [Anomaly(k, p, r) for k, p, r in self.world.anomaly_spots]
        self.reset_run()

    def reset_run(self):
        self.player = Player(CENTER)
        self.mutants = []
        self.bullets = []
        self.globs = []
        self.grenades = []
        self.rings = []
        self.bolts = []
        self.parts = []
        self.tlights = []
        self.ftexts = []
        self.hazards = []
        self.pickups = []
        self.artifacts = []
        self.feed = []
        self.banner = None
        self.scheduled = []
        self.time = 0.0
        self.score = 0
        self.kills = 0
        self.arts_found = 0
        self.surges_survived = 0
        self.new_record = False
        self.combo = 0
        self.combo_t = 0.0
        self.kill_times = []
        self.streak_level = 0
        self.spawn_t = 3.0
        self.cycle = 0
        self.em_state = "calm"
        self.em_timer = 80.0
        self.flash_t = 0.0
        self.next_lightning = random.uniform(6, 14)
        self.trauma = 0.0
        self.glitch = 0.0
        self.hurt_flash = 0.0
        self.slowmo = 0.0
        self.hitstop = 0.0
        self.hitmarker = 0.0
        self.killmarker = 0.0
        self.cam = V(CENTER)
        self.cam_kick = V()
        self.det_t = 0.0
        self.det_led = 0.0
        self.det_info = None
        self.dying_t = 0.0
        self.boss = None
        self.mm_sweep = 0.0
        self.frame_lights = []
        self.frame_glows = []
        self.frame_dots = []
        self.frame_lines = []
        for _ in range(7):
            self.spawn_artifact()

    def start_run(self):
        self.reset_run()
        self.state = "play"
        self.show_banner("ДОБРО ПОЖАЛОВАТЬ В ЗОНУ", AMBER, 3.0)
        self.add_feed("ЛКМ — огонь, ПКМ — граната, ПРОБЕЛ — рывок, SHIFT — бег", HUD_FG)
        self.add_feed(
            "Детектор пищит рядом с артефактами. Сирена — беги в укрытие!", HUD_FG
        )

    # ---------------------------------------------------------------- main loop
    def run(self):
        while self.running:
            dt = min(self.clock.tick(60) / 1000.0, 1 / 30)
            self.step(dt)
            pygame.display.flip()

    def read_input(self):
        inp = Inp()
        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                self.running = False
            elif e.type == pygame.KEYDOWN:
                inp.keys.add(e.key)
            elif e.type == pygame.MOUSEBUTTONDOWN:
                if e.button == 1:
                    inp.click = True
                elif e.button == 3:
                    inp.rclick = True
            elif e.type == pygame.MOUSEWHEEL:
                inp.wheel += e.y
            elif e.type == pygame.WINDOWFOCUSLOST:
                inp.focus_lost = True
        k = pygame.key.get_pressed()
        mx = (k[pygame.K_d] or k[pygame.K_RIGHT]) - (k[pygame.K_a] or k[pygame.K_LEFT])
        my = (k[pygame.K_s] or k[pygame.K_DOWN]) - (k[pygame.K_w] or k[pygame.K_UP])
        inp.move = norm(V(mx, my))
        inp.sprint = bool(k[pygame.K_LSHIFT] or k[pygame.K_RSHIFT])
        inp.fire = pygame.mouse.get_pressed()[0]
        inp.aim = V(pygame.mouse.get_pos())
        return inp

    def step(self, dt):
        inp = self.read_input()
        self.real_time += dt
        if pygame.K_F11 in inp.keys:
            try:
                pygame.display.toggle_fullscreen()
            except pygame.error:
                pass
        if pygame.K_m in inp.keys:
            self.sfx.toggle_mute()
        if pygame.K_F3 in inp.keys:
            self.show_fps = not self.show_fps

        st = self.state
        if st == "title":
            if pygame.K_ESCAPE in inp.keys:
                self.running = False
            elif inp.click or pygame.K_RETURN in inp.keys or pygame.K_SPACE in inp.keys:
                self.start_run()
            else:
                self.update_title(dt)
        elif st == "play":
            if pygame.K_ESCAPE in inp.keys or inp.focus_lost:
                self.state = "pause"
            else:
                self.update_play(dt, inp)
        elif st == "pause":
            if pygame.K_ESCAPE in inp.keys or inp.click:
                self.state = "play"
            elif pygame.K_q in inp.keys:
                self.new_world()
                self.state = "title"
        elif st == "dying":
            self.update_play(dt, Inp())
            self.dying_t -= dt
            if self.dying_t <= 0:
                self.state = "dead"
        elif st == "dead":
            self.update_play(dt * 0.3, Inp())
            if pygame.K_r in inp.keys or pygame.K_RETURN in inp.keys:
                self.new_world()
                self.start_run()
            elif pygame.K_ESCAPE in inp.keys:
                self.new_world()
                self.state = "title"
        self.update_audio(dt)
        self.draw(inp)

    # ---------------------------------------------------------------- helpers
    def add_shake(self, v):
        self.trauma = min(1.0, self.trauma + v)

    def add_feed(self, text, color):
        self.feed.append([text, color, 5.0])
        if len(self.feed) > 5:
            self.feed.pop(0)

    def show_banner(self, text, color, dur=2.5, size=54):
        self.banner = [text, color, dur, dur, size]

    def ftext(self, pos, text, color, size=18, life=0.8):
        self.ftexts.append(
            Obj(
                pos=V(pos),
                text=text,
                color=color,
                life=life,
                max=life,
                size=size,
                vel=V(random.uniform(-20, 20), -70),
            )
        )

    def light(self, pos, r, color, life):
        self.tlights.append([pos.x, pos.y, r, color, life, life])

    def schedule(self, delay, fn):
        self.scheduled.append([self.time + delay, fn])

    def emit(
        self,
        kind,
        pos,
        n,
        spd,
        life,
        size,
        color,
        ang=None,
        spread=math.pi,
        drag=2.5,
        z=0.0,
        vz=(0, 0),
        glow=False,
        grow=0.0,
    ):
        if len(self.parts) > MAX_PARTS:
            n = max(1, n // 4)
        rnd = random.uniform
        for _ in range(n):
            a = rnd(0, TAU) if ang is None else ang + rnd(-spread, spread)
            sp = rnd(spd[0], spd[1])
            col = color() if callable(color) else color
            self.parts.append(
                P(
                    kind,
                    pos[0],
                    pos[1],
                    math.cos(a) * sp,
                    math.sin(a) * sp,
                    rnd(life[0], life[1]),
                    rnd(size[0], size[1]),
                    col,
                    drag,
                    z,
                    rnd(vz[0], vz[1]),
                    glow,
                    grow,
                )
            )

    def blood_col(self):
        return (random.randint(110, 170), random.randint(8, 20), random.randint(8, 16))

    def bake_splat(self, x, y, size, dirv=None):
        t = self.world.terrain
        for _ in range(int(size * 0.7) + 4):
            ox, oy = random.gauss(0, size * 0.45), random.gauss(0, size * 0.45)
            if dirv is not None:
                k = random.uniform(0, size)
                ox += dirv.x * k
                oy += dirv.y * k
            pygame.draw.circle(
                t,
                (random.randint(60, 105), random.randint(4, 14), random.randint(4, 12)),
                (int(x + ox), int(y + oy)),
                random.randint(2, max(3, int(size * 0.33))),
            )

    def bake_scorch(self, x, y, r):
        r = int(r)
        self.world.terrain.blit(soft_sprite(r, (8, 6, 4), 200, 0.6), (x - r, y - r))
        for _ in range(r // 2):
            q = V(x, y) + from_angle(random.uniform(0, TAU), random.uniform(0, r * 0.9))
            pygame.draw.circle(
                self.world.terrain,
                random.choice([(20, 18, 16), (50, 46, 40)]),
                q,
                random.randint(1, 3),
            )

    def in_shelter(self, pos):
        return any(sh.collidepoint(pos.x, pos.y) for sh in self.world.shelters)

    def nearest_shelter(self, pos):
        return min(
            self.world.shelters,
            key=lambda r: (r.centerx - pos.x) ** 2 + (r.centery - pos.y) ** 2,
        )

    def cam_topleft(self):
        x = clamp(self.cam.x - W / 2, 0, WORLD - W)
        y = clamp(self.cam.y - H / 2, 0, WORLD - H)
        return V(x, y)

    # ---------------------------------------------------------------- spawning
    def spawn_artifact(self, near=None):
        kinds = list(ARTIFACTS)
        weights = [ARTIFACTS[k]["w"] for k in kinds]
        for _ in range(30):
            if near is None:
                an = random.choice(self.anomalies)
                pos = an.pos + from_angle(
                    random.uniform(0, TAU), random.uniform(an.r * 0.45, an.r + 50)
                )
            else:
                pos = near + from_angle(random.uniform(0, TAU), random.uniform(0, 40))
            if (
                100 < pos.x < WORLD - 100
                and 100 < pos.y < WORLD - 100
                and not self.world.blocked(pos.x, pos.y, 14)
            ):
                kind = random.choices(kinds, weights)[0] if near is None else "serdce"
                self.artifacts.append(Obj(kind=kind, pos=pos, t=random.random() * 10))
                return

    def spawn_pos(self, rmin=650, rmax=900):
        p = self.player.pos
        for _ in range(16):
            pos = p + from_angle(random.uniform(0, TAU), random.uniform(rmin, rmax))
            if not (80 < pos.x < WORLD - 80 and 80 < pos.y < WORLD - 80):
                continue
            if self.world.blocked(pos.x, pos.y, 30):
                continue
            return pos
        return None

    def spawn_tick(self, dt):
        if not self.player.alive or self.em_state == "surge":
            return
        self.spawn_t -= dt
        cap = min(70, 16 + int(self.time / 12) + self.cycle * 8)
        if self.spawn_t > 0 or len(self.mutants) >= cap:
            return
        t = self.time
        self.spawn_t = max(0.45, 2.4 - t / 80) * random.uniform(0.7, 1.3)
        opts = [("runner", 10)]
        if t > 35:
            opts.append(("spitter", 3))
        if t > 65:
            opts.append(("brute", 2))
        if t > 100:
            opts.append(("phantom", 2.5))
        kind = random.choices([o[0] for o in opts], [o[1] for o in opts])[0]
        pos = self.spawn_pos()
        if pos is None:
            return
        n = random.randint(1, min(5, 2 + int(t // 60))) if kind == "runner" else 1
        for _ in range(n):
            self.mutants.append(
                Mutant(
                    kind,
                    pos + V(random.uniform(-40, 40), random.uniform(-40, 40)),
                    self.cycle,
                )
            )
        if random.random() < 0.4:
            self.sfx.play("growl", 0.7, pos, cd=0.6)

    def spawn_boss(self):
        pos = self.spawn_pos(600, 750) or (self.player.pos + V(600, 0))
        b = Mutant("boss", pos, max(0, self.cycle - 1))
        self.mutants.append(b)
        self.boss = b
        self.show_banner("КОЛОСС ПРОБУДИЛСЯ", RED, 3.2, 60)
        self.sfx.play("roar", 1.0)
        self.add_shake(0.5)

    # ---------------------------------------------------------------- update: title
    def update_title(self, dt):
        self.time += dt
        self.player.alive = False
        self.cam = CENTER + V(
            math.cos(self.time * 0.05) * 650, math.sin(self.time * 0.07) * 520
        )
        self.player.pos = V(self.cam)
        self.sfx.listener = V(self.cam)
        self.update_anomalies(dt)
        self.update_weather(dt)
        self.update_fx(dt)
        self.update_particles(dt)

    # ---------------------------------------------------------------- update: play
    def update_play(self, dt_real, inp):
        dt = dt_real
        if self.slowmo > 0:
            self.slowmo -= dt_real
            dt *= 0.3
        if self.hitstop > 0:
            self.hitstop -= dt_real
            dt = 0.0
        self.time += dt
        p = self.player
        if p.alive:
            self.update_player(dt, inp)
        self.spawn_tick(dt)
        for m in self.mutants:
            self.update_mutant(m, dt)
        self.separate_mutants()
        self.update_bullets(dt)
        self.update_globs(dt)
        self.update_grenades(dt)
        self.update_anomalies(dt)
        self.update_hazards(dt)
        self.update_hotspots(dt)
        self.update_barrels(dt)
        self.update_items(dt)
        self.update_emission(dt)
        self.update_weather(dt)
        self.update_fx(dt)
        self.update_particles(dt)
        self.mutants = [m for m in self.mutants if not m.dead]
        if self.boss is not None and self.boss.dead:
            self.boss = None
        for item in self.scheduled[:]:
            if self.time >= item[0]:
                self.scheduled.remove(item)
                item[1]()
        # камера
        tl = self.cam_topleft()
        if p.alive:
            aim_w = tl + inp.aim
            look = aim_w - p.pos
            if look.length() > 240:
                look.scale_to_length(240)
            target = p.pos + look * 0.28
        else:
            target = p.pos
        self.cam += (target - self.cam) * damp(7, dt_real)
        self.cam += self.cam_kick
        self.cam_kick *= math.exp(-14 * dt_real)
        self.sfx.listener = V(p.pos)
        # комбо и стрики
        self.combo_t -= dt
        if self.combo_t <= 0:
            self.combo = 0
        self.kill_times = [k for k in self.kill_times if self.time - k < 5.0]
        if not self.kill_times:
            self.streak_level = 0

    def update_player(self, dt, inp):
        p = self.player
        tl = self.cam_topleft()
        aim_w = tl + inp.aim
        to = aim_w - p.pos
        if to.length_squared() > 4:
            p.angle = math.atan2(to.y, to.x)
        f = from_angle(p.angle)
        for k in p.buffs:
            p.buffs[k] = max(0.0, p.buffs[k] - dt)
        p.invuln = max(0.0, p.invuln - dt)
        p.dash_cd = max(0.0, p.dash_cd - dt)
        p.spread = max(0.0, p.spread - dt * 0.6)
        # движение
        speed = 215 * (1.35 if p.buffs["speed"] > 0 else 1.0) * p.slow
        p.slow = 1.0
        moving = inp.move.length_squared() > 0
        if inp.sprint and moving and p.stamina > 1:
            speed *= 1.55
            p.stamina = max(0.0, p.stamina - 30 * dt)
            p.spread = min(0.2, p.spread + dt * 0.25)
        else:
            p.stamina = min(100.0, p.stamina + 20 * dt)
        if pygame.K_SPACE in inp.keys and p.dash_cd <= 0 and p.stamina >= 20:
            p.dash_dir = V(inp.move) if moving else V(f)
            p.dash_t = 0.17
            p.dash_cd = 0.45 if p.buffs["speed"] > 0 else 0.85
            p.stamina -= 20
            self.sfx.play("whoosh", 0.7)
            self.emit("dust", p.pos, 10, (40, 120), (0.3, 0.6), (2, 4), (90, 90, 80))
        if p.dash_t > 0:
            p.dash_t -= dt
            p.vel = p.dash_dir * 880
            if random.random() < 0.7:
                self.parts.append(
                    P("ghost", p.pos.x, p.pos.y, 0, 0, 0.25, 13, (120, 220, 255), 0)
                )
        else:
            p.vel += (inp.move * speed - p.vel) * damp(14, dt)
        p.pos += (p.vel + p.kb + p.ext) * dt
        p.kb *= math.exp(-8 * dt)
        p.ext = V()
        self.world.collide_circle(p.pos, p.r)
        p.pos.x = clamp(p.pos.x, 60, WORLD - 60)
        p.pos.y = clamp(p.pos.y, 60, WORLD - 60)
        p.walk += p.vel.length() * dt / 16
        p.in_shelter = self.in_shelter(p.pos)
        if p.hp_ghost > p.hp:
            p.ghost_delay -= dt
            if p.ghost_delay <= 0:
                p.hp_ghost = max(p.hp, p.hp_ghost - 60 * dt)
        else:
            p.hp_ghost = p.hp
        # оружие
        for i, key in enumerate((pygame.K_1, pygame.K_2, pygame.K_3)):
            if key in inp.keys and p.wi != i:
                self.switch_gun(i)
        if inp.wheel:
            self.switch_gun((p.wi - inp.wheel) % len(p.guns))
        if pygame.K_f in inp.keys:
            p.flashlight = not p.flashlight
            self.sfx.play("empty", 0.6)
        g = p.gun
        if pygame.K_r in inp.keys and g.can_reload():
            self.start_reload(g)
        if g.reload_t > 0:
            g.reload_t -= dt
            if g.reload_t <= 0:
                need = g.spec["mag"] - g.ammo
                take = need if g.reserve is None else min(need, g.reserve)
                g.ammo += take
                if g.reserve is not None:
                    g.reserve -= take
        p.cooldown -= dt
        if inp.fire and p.cooldown <= 0 and g.reload_t <= 0:
            if g.ammo > 0:
                self.fire(g)
            elif g.can_reload():
                self.start_reload(g)
            else:
                self.sfx.play("empty", 0.5, cd=0.25)
                p.cooldown = 0.25
        if (inp.rclick or pygame.K_g in inp.keys) and p.grenades > 0:
            self.throw_grenade(aim_w)
        p.muzzle = p.pos + f * (8 + g.spec["gun"]) + V(-f.y, f.x) * 5

    def switch_gun(self, i):
        p = self.player
        p.gun.reload_t = 0.0
        p.wi = i
        p.cooldown = max(p.cooldown, 0.18)
        self.sfx.play("reload", 0.35)

    def start_reload(self, g):
        g.reload_t = g.spec["reload"]
        self.sfx.play("reload", 0.55)

    def fire(self, g):
        p = self.player
        spec = g.spec
        p.cooldown = spec["rate"]
        g.ammo -= 1
        f = from_angle(p.angle)
        perp = V(-f.y, f.x)
        muzzle = p.pos + f * (8 + spec["gun"]) + perp * 5
        dmg = spec["dmg"] * (1.6 if p.buffs["damage"] > 0 else 1.0)
        color = (255, 150, 70) if p.buffs["damage"] > 0 else (255, 226, 150)
        for _ in range(spec["pellets"]):
            a = p.angle + random.uniform(-1, 1) * (spec["spread"] + p.spread * 0.5)
            v = from_angle(a, spec["speed"] * random.uniform(0.9, 1.08))
            self.bullets.append(
                Obj(
                    pos=V(muzzle),
                    vel=v,
                    dmg=dmg,
                    life=0.75,
                    knock=spec["knock"],
                    color=color,
                )
            )
        p.spread = min(0.3, p.spread + spec["bloom"])
        p.vel -= f * spec["recoil"]
        self.cam_kick -= f * spec["kick"] * 0.25
        self.add_shake(spec["shake"])
        self.muzzle_t = 0.05
        self.light(muzzle, 300 if spec["pellets"] > 1 else 240, (255, 200, 120), 0.07)
        self.emit(
            "spark",
            muzzle,
            3 if spec["pellets"] == 1 else 8,
            (200, 520),
            (0.05, 0.14),
            (1, 2),
            (255, 210, 120),
            ang=p.angle,
            spread=0.5,
            drag=6,
            glow=True,
        )
        self.emit(
            "smoke",
            muzzle,
            2 if spec["pellets"] == 1 else 6,
            (20, 80),
            (0.4, 0.9),
            (4, 8),
            (90, 90, 86),
            ang=p.angle,
            spread=0.6,
            drag=3,
            grow=18,
        )
        self.parts.append(
            P(
                "casing",
                muzzle.x - f.x * 10,
                muzzle.y - f.y * 10,
                perp.x * random.uniform(90, 160) - f.x * 30,
                perp.y * random.uniform(90, 160) - f.y * 30,
                1.5,
                2,
                (190, 150, 60),
                1.5,
                14,
                random.uniform(150, 260),
            )
        )
        self.sfx.play(spec["key"], spec["vol"])
        self.flash_gun = (V(muzzle), p.angle, spec["pellets"] > 1)

    def throw_grenade(self, target):
        p = self.player
        p.grenades -= 1
        d = target - p.pos
        dist = min(d.length(), 430)
        T = 0.7
        v = norm(d) * (dist / T)
        self.grenades.append(
            Obj(pos=V(p.pos), vel=v, z=10.0, vz=1100 * T / 2, fuse=1.45, blink=0.0)
        )
        self.sfx.play("whoosh", 0.5)

    def hurt_player(self, amount, dirv=None, raw=False):
        p = self.player
        if not p.alive:
            return
        if p.buffs["shield"] > 0:
            return
        if not raw and (p.invuln > 0 or p.dash_t > 0):
            return
        p.hp -= amount
        p.ghost_delay = 0.55
        if raw:
            self.hurt_flash = min(0.7, self.hurt_flash + amount * 0.03)
        else:
            p.invuln = 0.28
            self.hurt_flash = min(1.0, self.hurt_flash + amount / 22)
            self.add_shake(min(0.6, amount / 35))
            self.emit(
                "blood",
                p.pos,
                8,
                (60, 200),
                (0.4, 0.8),
                (1.5, 3),
                self.blood_col,
                z=10,
                vz=(80, 220),
                drag=3,
            )
            self.sfx.play("hurt", 0.7, cd=0.15)
            if dirv is not None:
                p.kb += dirv * amount * 20
            if amount >= 14:
                self.glitch = max(self.glitch, 0.18)
        if p.hp <= 0:
            self.player_die()

    def player_die(self):
        p = self.player
        p.alive = False
        p.hp = 0
        self.state = "dying"
        self.dying_t = 2.6
        self.slowmo = 2.0
        self.glitch = 0.6
        self.add_shake(1.0)
        self.emit(
            "blood",
            p.pos,
            40,
            (60, 320),
            (0.5, 1.2),
            (2, 4),
            self.blood_col,
            z=12,
            vz=(100, 320),
            drag=2.5,
        )
        self.bake_splat(p.pos.x, p.pos.y, 26)
        self.sfx.play("gore", 1.0)
        self.sfx.play("hurt", 1.0)
        self.sfx.stop(Sfx.LOOP_SIREN)
        self.save_record()

    # ---------------------------------------------------------------- mutants
    def update_mutant(self, m, dt):
        if dt <= 0:
            return
        p = self.player
        target = p.pos if p.alive else m.pos + from_angle(m.seed + self.time * 0.3, 100)
        to = target - m.pos
        d = to.length() or 1.0
        dirv = to / d
        m.flash = max(0.0, m.flash - dt)
        m.bite_cd -= dt
        m.cd -= dt
        m.st -= dt
        m.anim += dt
        spd = m.speed * m.slow
        m.slow = 1.0
        desired = dirv * spd
        k = m.kind
        if k == "runner":
            perp = V(-dirv.y, dirv.x)
            wob = math.sin(m.anim * 5 + m.seed) * 0.55 if d > 90 else 0.0
            desired = norm(dirv + perp * wob) * spd
        elif k == "brute":
            if m.state == "walk":
                if d < 330 and m.cd <= 0 and p.alive:
                    m.state, m.st = "windup", 0.65
                    self.sfx.play("growl", 0.9, m.pos)
            elif m.state == "windup":
                desired = V()
                m.charge_dir = V(dirv)
                if m.st <= 0:
                    m.state, m.st = "charge", 0.75
                    self.sfx.play("whoosh", 0.8, m.pos)
            elif m.state == "charge":
                desired = m.charge_dir * 560
                if random.random() < 0.6:
                    self.emit(
                        "dust", m.pos, 1, (10, 40), (0.4, 0.8), (3, 6), (80, 76, 66)
                    )
                if m.st <= 0:
                    m.state, m.cd = "walk", random.uniform(2.5, 4.0)
            elif m.state == "stun":
                desired = V()
                if m.st <= 0:
                    m.state, m.cd = "walk", random.uniform(1.5, 3.0)
        elif k == "spitter":
            if d < 230:
                desired = -dirv * spd
            elif d < 400:
                desired = V(-dirv.y, dirv.x) * spd * 0.7 * m.strafe
                if random.random() < dt * 0.5:
                    m.strafe *= -1
            if m.cd <= 0 and d < 520 and p.alive:
                if not self.world.los_blocked(m.pos, p.pos):
                    lead = p.pos + p.vel * (d / 360) * 0.6
                    dv = norm(lead - m.pos)
                    self.globs.append(Obj(pos=m.pos + dv * m.r, vel=dv * 360, life=2.0))
                    self.sfx.play("spit", 0.7, m.pos)
                    m.cd = random.uniform(2.0, 3.0)
                else:
                    m.cd = 0.6
        elif k == "phantom":
            in_beam = False
            if p.alive and p.flashlight and d < 580:
                in_beam = abs(angle_diff(math.atan2(-to.y, -to.x), p.angle)) < 0.5
            target_vis = 1.0 if (in_beam or d < 110 or m.flash > 0) else 0.0
            m.vis += (target_vis - m.vis) * damp(6, dt)
            if m.cd <= 0 and d > 170 and p.alive:
                for _ in range(8):
                    np_ = p.pos + from_angle(
                        random.uniform(0, TAU), random.uniform(170, 250)
                    )
                    if (
                        80 < np_.x < WORLD - 80
                        and 80 < np_.y < WORLD - 80
                        and not self.world.blocked(np_.x, np_.y, m.r)
                    ):
                        self.emit(
                            "smoke",
                            m.pos,
                            10,
                            (30, 120),
                            (0.4, 0.9),
                            (6, 12),
                            (40, 30, 60),
                            grow=20,
                        )
                        m.pos = V(np_)
                        self.emit(
                            "smoke",
                            m.pos,
                            10,
                            (30, 120),
                            (0.4, 0.9),
                            (6, 12),
                            (40, 30, 60),
                            grow=20,
                        )
                        self.sfx.play("whoosh", 0.6, m.pos)
                        break
                m.cd = random.uniform(3.5, 6.0)
        elif k == "boss":
            if m.hp < m.maxhp * 0.5 and not m.rage:
                m.rage = True
                m.speed *= 1.4
                self.show_banner("КОЛОСС В ЯРОСТИ!", RED, 2.2, 52)
                self.sfx.play("roar", 1.0, m.pos)
            if m.state == "walk":
                if d < 280 and m.cd <= 0 and p.alive:
                    m.state, m.st = "windup", 0.85
                    self.sfx.play("growl", 1.0, m.pos)
            elif m.state == "windup":
                desired = V()
                if m.st <= 0:
                    self.boss_slam(m)
                    m.state, m.cd = "walk", 2.2 if m.rage else 3.4
            m.cd2 -= dt
            if m.cd2 <= 0 and p.alive:
                m.cd2 = 9.0
                for _ in range(5 if m.rage else 3):
                    q = m.pos + from_angle(
                        random.uniform(0, TAU), random.uniform(70, 110)
                    )
                    if not self.world.blocked(q.x, q.y, 14):
                        self.mutants.append(Mutant("runner", q, self.cycle))
                        self.emit(
                            "dust", q, 8, (40, 120), (0.4, 0.8), (3, 6), (80, 70, 60)
                        )
                self.sfx.play("roar", 0.8, m.pos)
        if m.avoid > 0:
            m.avoid -= dt
            desired = desired.rotate(80 * m.avoid_sign)
        accel = 30 if (k == "brute" and m.state == "charge") else 9
        m.vel += (desired - m.vel) * min(1.0, accel * dt)
        m.pos += (m.vel + m.kb) * dt
        m.kb *= math.exp(-7 * dt)
        hit = self.world.collide_circle(m.pos, m.r)
        if k == "brute" and m.state == "charge" and hit:
            m.state, m.st = "stun", 1.1
            self.add_shake(0.25 * self.near_k(m.pos))
            self.emit("dust", m.pos, 16, (40, 160), (0.4, 0.9), (3, 7), (90, 86, 76))
            self.sfx.play("slam", 0.5, m.pos)
        m.stuck_t -= dt
        if m.stuck_t <= 0:
            m.stuck_t = 0.4
            if m.pos.distance_to(m.last) < 10 and d > 70 and m.state == "walk":
                m.avoid = 0.8
                m.avoid_sign = random.choice((-1, 1))
            m.last = V(m.pos)
        m.pos.x = clamp(m.pos.x, 40, WORLD - 40)
        m.pos.y = clamp(m.pos.y, 40, WORLD - 40)
        if m.vel.length_squared() > 100:
            m.facing = math.atan2(m.vel.y, m.vel.x)
        elif d > 1:
            m.facing = math.atan2(dirv.y, dirv.x)
        reach = m.r + p.r + 3
        if p.alive and d < reach:
            if k == "brute" and m.state == "charge":
                self.hurt_player(m.dmg * 1.3, dirv)
                p.kb += dirv * 650
                m.state, m.cd = "walk", 3.0
            elif m.bite_cd <= 0:
                self.hurt_player(m.dmg, dirv)
                m.bite_cd = 1.0 if k == "boss" else 0.75
            m.pos -= dirv * (reach - d) * 0.5

    def near_k(self, pos):
        return clamp(1.0 - pos.distance_to(self.player.pos) / 900, 0.0, 1.0)

    def boss_slam(self, m):
        self.rings.append(
            Obj(
                pos=V(m.pos),
                r0=20,
                r1=340,
                life=0.55,
                max=0.55,
                color=(255, 90, 50),
                dmg=26,
                hit=False,
                width=6,
            )
        )
        self.add_shake(0.9 * self.near_k(m.pos) + 0.1)
        self.emit(
            "dust", m.pos, 40, (100, 380), (0.5, 1.1), (4, 9), (96, 88, 74), drag=3
        )
        self.emit(
            "debris",
            m.pos,
            14,
            (80, 260),
            (0.8, 1.4),
            (2, 4),
            (90, 86, 78),
            z=8,
            vz=(200, 420),
        )
        self.light(m.pos, 260, (255, 120, 60), 0.25)
        self.sfx.play("slam", 1.0, m.pos)
        for _ in range(6):
            a = random.uniform(0, TAU)
            pl = [m.pos + from_angle(a, 30)]
            for _k in range(5):
                a += random.uniform(-0.4, 0.4)
                pl.append(pl[-1] + from_angle(a, random.uniform(12, 26)))
            pygame.draw.lines(self.world.terrain, (24, 22, 20), False, pl, 2)

    def separate_mutants(self):
        ms = self.mutants
        n = len(ms)
        for i in range(n):
            a = ms[i]
            ax, ay = a.pos.x, a.pos.y
            for j in range(i + 1, n):
                b = ms[j]
                dx = b.pos.x - ax
                if dx > 110 or dx < -110:
                    continue
                dy = b.pos.y - ay
                if dy > 110 or dy < -110:
                    continue
                rr = a.r + b.r
                d2 = dx * dx + dy * dy
                if 1e-4 < d2 < rr * rr:
                    d = math.sqrt(d2)
                    push = (rr - d) / d
                    wa = b.r / rr
                    wb = a.r / rr
                    a.pos.x -= dx * push * wa
                    a.pos.y -= dy * push * wa
                    b.pos.x += dx * push * wb
                    b.pos.y += dy * push * wb

    def damage_mutant(self, m, dmg, dirv, knock, quiet=False):
        if m.dead:
            return
        m.hp -= dmg
        m.flash = 0.07
        if m.kind == "phantom":
            m.vis = 1.0
        m.kb += dirv * knock * (14 / m.r)
        if not quiet:
            self.emit(
                "blood",
                m.pos,
                5,
                (60, 260),
                (0.3, 0.7),
                (1.5, 3),
                self.blood_col,
                ang=math.atan2(dirv.y, dirv.x),
                spread=0.7,
                z=8,
                vz=(60, 200),
                drag=3,
            )
            self.ftext(
                m.pos + V(random.uniform(-8, 8), -m.r),
                str(int(dmg)),
                (255, 240, 200) if dmg < 30 else AMBER,
                16 if dmg < 30 else 22,
                0.6,
            )
            self.hitmarker = 0.12
            self.sfx.play("hit", 0.5, m.pos, cd=0.03)
        if m.hp <= 0:
            self.kill_mutant(m, dirv)

    def kill_mutant(self, m, dirv=None, how=None):
        if m.dead:
            return
        m.dead = True
        big = m.kind in ("brute", "boss")
        n = 60 if m.kind == "boss" else 28 if big else 16
        ang = math.atan2(dirv.y, dirv.x) if dirv is not None else None
        self.emit(
            "blood",
            m.pos,
            n,
            (80, 380),
            (0.4, 1.0),
            (1.5, 4),
            self.blood_col,
            ang=ang,
            spread=1.2 if ang else math.pi,
            z=10,
            vz=(80, 300),
            drag=2.5,
        )
        self.emit(
            "chunk",
            m.pos,
            4 + m.r // 4,
            (60, 260),
            (0.6, 1.2),
            (2, 4),
            scale_col(m.sp["color"], 0.6),
            z=10,
            vz=(150, 360),
            drag=2,
        )
        self.bake_splat(m.pos.x, m.pos.y, m.r * 1.3, dirv)
        self.sfx.play("gore", 0.8 if big else 0.55, m.pos, cd=0.04)
        self.killmarker = 0.18
        self.combo += 1
        self.combo_t = 2.6
        mult = min(5, 1 + self.combo // 5)
        gain = m.sp["score"] * mult
        self.score += gain
        self.kills += 1
        self.kill_times.append(self.time)
        self.ftext(
            m.pos + V(0, -m.r - 10),
            f"+{gain}",
            AMBER if mult == 1 else (255, 120, 60),
            18 if mult == 1 else 22,
            1.0,
        )
        if how:
            self.ftext(m.pos + V(0, -m.r - 34), how, (200, 150, 255), 20, 1.2)
        streak = len(self.kill_times)
        for lvl, (need, text) in enumerate(
            ((8, "РЕЗНЯ!"), (15, "МЯСОРУБКА!"), (25, "ГНЕВ ЗОНЫ!")), start=1
        ):
            if streak >= need and self.streak_level < lvl:
                self.streak_level = lvl
                self.show_banner(text, (255, 110, 60), 1.6, 64)
                self.score += 100 * lvl
                self.glitch = max(self.glitch, 0.25)
        if m.kind == "brute":
            self.add_shake(0.35 * self.near_k(m.pos))
            self.hitstop = 0.05
        if m.kind == "boss":
            self.add_shake(1.0)
            self.slowmo = 1.4
            self.glitch = 0.5
            self.light(m.pos, 600, (255, 90, 70), 0.6)
            self.emit(
                "fire",
                m.pos,
                40,
                (60, 300),
                (0.4, 1.0),
                (6, 12),
                (255, 160, 80),
                drag=3,
                glow=True,
            )
            self.show_banner("КОЛОСС ПОВЕРЖЕН", AMBER, 3.0, 60)
            self.spawn_artifact(near=m.pos)
            for kind in ("ammo", "med", "gren", "ammo"):
                self.pickups.append(
                    Obj(
                        kind=kind,
                        pos=m.pos + from_angle(random.uniform(0, TAU), 40),
                        life=30.0,
                        t=0.0,
                    )
                )
            return
        roll = random.random()
        drop = None
        if roll < 0.2:
            drop = "ammo"
        elif roll < 0.26:
            drop = "med"
        elif roll < 0.31:
            drop = "gren"
        elif roll < 0.36:
            drop = "antirad"
        if big and drop is None:
            drop = random.choice(("ammo", "med", "gren"))
        if drop:
            self.pickups.append(Obj(kind=drop, pos=V(m.pos), life=25.0, t=0.0))

    # ---------------------------------------------------------------- projectiles
    def update_bullets(self, dt):
        if dt <= 0:
            return
        vortexes = [a for a in self.anomalies if a.kind == "vortex"]
        keep = []
        for b in self.bullets:
            b.life -= dt
            if b.life <= 0:
                continue
            for an in vortexes:
                dv = an.pos - b.pos
                dist = dv.length()
                if 1 < dist < an.r * 1.3:
                    b.vel += dv / dist * 4200 * (1 - dist / (an.r * 1.3)) * dt
            p0 = V(b.pos)
            p1 = b.pos + b.vel * dt
            dx, dy = p1.x - p0.x, p1.y - p0.y
            wall = self.world.raycast(p0, p1)
            wall_t = wall[0] if wall else 2.0
            best_t, best_m = wall_t, None
            minx, maxx = min(p0.x, p1.x) - 60, max(p0.x, p1.x) + 60
            for m in self.mutants:
                if m.dead or m.pos.x < minx or m.pos.x > maxx:
                    continue
                t = seg_circle(p0.x, p0.y, dx, dy, m.pos.x, m.pos.y, m.r + 2)
                if t is not None and t < best_t:
                    best_t, best_m = t, m
            if best_m is not None:
                self.damage_mutant(best_m, b.dmg, norm(b.vel), b.knock)
                continue
            if wall:
                hp_ = p0 + (p1 - p0) * wall_t
                s = wall[1]
                ang = math.atan2(-dy, -dx)
                self.emit(
                    "spark",
                    hp_,
                    5,
                    (120, 380),
                    (0.08, 0.2),
                    (1, 2),
                    (255, 210, 140),
                    ang=ang,
                    spread=1.0,
                    drag=5,
                    glow=True,
                )
                self.emit(
                    "dust",
                    hp_,
                    3,
                    (20, 80),
                    (0.3, 0.6),
                    (2, 4),
                    (110, 106, 96),
                    ang=ang,
                    spread=1.0,
                )
                self.light(hp_, 90, (255, 200, 140), 0.06)
                self.sfx.play("tink", 0.4, hp_, cd=0.04)
                if s.kind == "barrel":
                    s.hp -= b.dmg
                    if s.hp <= 0 and s.fuse < 0:
                        s.fuse = 0.15
                continue
            b.pos = p1
            keep.append(b)
        self.bullets = keep

    def update_globs(self, dt):
        if dt <= 0:
            return
        p = self.player
        keep = []
        for g in self.globs:
            g.life -= dt
            g.pos += g.vel * dt
            if random.random() < 0.5:
                self.parts.append(
                    P(
                        "drip",
                        g.pos.x,
                        g.pos.y,
                        0,
                        0,
                        0.4,
                        3,
                        (120, 230, 70),
                        0,
                        glow=True,
                    )
                )
            hit_player = p.alive and g.pos.distance_to(p.pos) < p.r + 8
            if hit_player or g.life <= 0 or self.world.blocked(g.pos.x, g.pos.y, 4):
                if hit_player:
                    self.hurt_player(11, norm(g.vel))
                self.hazards.append(
                    Obj(kind="acid", pos=V(g.pos), r=38, life=3.5, max=3.5)
                )
                self.emit(
                    "drip",
                    g.pos,
                    10,
                    (60, 200),
                    (0.3, 0.6),
                    (2, 4),
                    (120, 230, 70),
                    drag=4,
                    glow=True,
                )
                self.sfx.play("hit", 0.5, g.pos)
                continue
            keep.append(g)
        self.globs = keep

    def update_grenades(self, dt):
        if dt <= 0:
            return
        keep = []
        for g in self.grenades:
            g.fuse -= dt
            g.vz -= 1100 * dt
            g.z += g.vz * dt
            if g.z <= 0:
                g.z = 0
                if g.vz < -120:
                    g.vz = -g.vz * 0.38
                    g.vel *= 0.62
                    self.sfx.play("tink", 0.5, g.pos, cd=0.05)
                else:
                    g.vz = 0
                    g.vel *= math.exp(-4 * dt)
            for an in self.anomalies:
                if an.kind == "vortex":
                    dv = an.pos - g.pos
                    dist = dv.length()
                    if 1 < dist < an.r:
                        g.vel += dv / dist * 900 * (1 - dist / an.r) * dt
            nx = g.pos.x + g.vel.x * dt
            if self.world.blocked(nx, g.pos.y, 5):
                g.vel.x *= -0.5
            else:
                g.pos.x = nx
            ny = g.pos.y + g.vel.y * dt
            if self.world.blocked(g.pos.x, ny, 5):
                g.vel.y *= -0.5
            else:
                g.pos.y = ny
            g.blink -= dt
            if g.blink <= 0:
                g.blink = 0.08 if g.fuse < 0.5 else 0.22
                self.sfx.play("gbeep", 0.45, g.pos)
            if g.fuse <= 0:
                self.explode(g.pos, 150, 130)
                continue
            keep.append(g)
        self.grenades = keep

    def explode(self, pos, radius, dmg):
        pos = V(pos)
        p = self.player
        self.add_shake(0.9 * self.near_k(pos) + 0.1)
        self.sfx.play("boom", 1.0, pos)
        self.light(pos, 520, (255, 170, 90), 0.4)
        self.rings.append(
            Obj(
                pos=V(pos),
                r0=10,
                r1=radius * 1.5,
                life=0.32,
                max=0.32,
                color=(255, 200, 140),
                dmg=0,
                hit=True,
                width=5,
            )
        )
        self.emit(
            "fire",
            pos,
            34,
            (60, 380),
            (0.25, 0.7),
            (6, 14),
            (255, 180, 90),
            drag=4,
            glow=True,
        )
        self.emit(
            "smoke",
            pos,
            22,
            (30, 200),
            (0.9, 2.2),
            (10, 20),
            (60, 58, 54),
            drag=2.5,
            grow=26,
        )
        self.emit(
            "spark",
            pos,
            28,
            (250, 700),
            (0.2, 0.6),
            (1, 2),
            (255, 220, 140),
            drag=3,
            glow=True,
        )
        self.emit(
            "debris",
            pos,
            10,
            (100, 360),
            (0.8, 1.4),
            (2, 4),
            (70, 66, 60),
            z=6,
            vz=(220, 480),
        )
        self.bake_scorch(pos.x, pos.y, radius * 0.55)
        self.glitch = max(self.glitch, 0.22 * self.near_k(pos))
        self.hitstop = max(self.hitstop, 0.04)
        kills_before = self.kills
        for m in self.mutants:
            if m.dead:
                continue
            d = m.pos.distance_to(pos)
            if d < radius + m.r:
                k = 1 - clamp(d / (radius + m.r), 0, 1)
                self.damage_mutant(
                    m,
                    dmg * (0.35 + 0.65 * k) * (1.6 if p.buffs["damage"] > 0 else 1.0),
                    norm(m.pos - pos),
                    900 * k,
                )
        if p.alive:
            d = p.pos.distance_to(pos)
            if d < radius:
                k = 1 - d / radius
                self.hurt_player(dmg * 0.4 * k, norm(p.pos - pos))
        for s in self.world.solids:
            if (
                s.kind == "barrel"
                and s.alive
                and s.fuse < 0
                and s.pos.distance_to(pos) < radius
            ):
                s.fuse = random.uniform(0.1, 0.25)
        for _ in range(3):
            q = pos + from_angle(
                random.uniform(0, TAU), random.uniform(10, radius * 0.6)
            )
            self.hazards.append(
                Obj(kind="fire", pos=q, r=30, life=random.uniform(2.0, 3.5), max=3.5)
            )
        n = self.kills - kills_before
        if n >= 3:
            self.slowmo = max(self.slowmo, 0.7)
            self.show_banner(f"МУЛЬТИКИЛЛ x{n}", (255, 150, 60), 1.8, 60)
            self.score += 50 * n

    # ---------------------------------------------------------------- world systems
    def update_anomalies(self, dt):
        if dt <= 0:
            return
        p = self.player
        for an in self.anomalies:
            an.t += dt
            k = an.kind
            if k == "vortex":
                for deb in an.debris:
                    deb[0] += deb[2] * (1.8 - deb[1] / an.r) * dt * 2
                    deb[1] -= 28 * dt
                    if deb[1] < 8:
                        deb[1] = an.r * random.uniform(0.8, 1.05)
                if p.alive:
                    dv = an.pos - p.pos
                    dist = dv.length()
                    if 1 < dist < an.r:
                        f = 1 - dist / an.r
                        p.ext += (
                            dv / dist * 430 * f * f + V(-dv.y, dv.x) / dist * 120 * f
                        )
                        if dist < 30:
                            self.hurt_player(45 * dt, raw=True)
                            p.rad += 6 * dt
                            self.add_shake(0.03)
                for m in self.mutants:
                    if m.dead:
                        continue
                    dv = an.pos - m.pos
                    dist = dv.length()
                    if dist < an.r:
                        f = 1 - dist / an.r
                        if dist > 1:
                            m.pos += (
                                dv / dist * 330 * f + V(-dv.y, dv.x) / dist * 150 * f
                            ) * dt
                        if dist < 26:
                            if m.kind == "boss":
                                self.damage_mutant(m, 200 * dt, V(), 0, quiet=True)
                            else:
                                self.emit(
                                    "fire",
                                    an.pos,
                                    12,
                                    (60, 220),
                                    (0.2, 0.5),
                                    (4, 8),
                                    (200, 120, 255),
                                    glow=True,
                                )
                                self.light(an.pos, 260, (190, 120, 255), 0.25)
                                self.add_shake(0.15 * self.near_k(an.pos))
                                self.score += 40
                                self.kill_mutant(m, None, "ВОРОНКА!")
                for pk in self.pickups:
                    dv = an.pos - pk.pos
                    dist = dv.length()
                    if 1 < dist < an.r:
                        pk.pos += dv / dist * 120 * (1 - dist / an.r) * dt
            elif k == "spark":
                an.cd -= dt
                if random.random() < dt * 6:
                    a = an.pos + from_angle(
                        random.uniform(0, TAU), random.uniform(0, an.r * 0.5)
                    )
                    b = an.pos + from_angle(
                        random.uniform(0, TAU), random.uniform(an.r * 0.3, an.r * 0.8)
                    )
                    self.bolts.append(
                        Obj(
                            pts=make_bolt(a, b, 3, 10),
                            life=0.07,
                            max=0.07,
                            color=(140, 200, 255),
                            width=1,
                        )
                    )
                if an.cd <= 0:
                    targets = []
                    reach = an.r * 1.4
                    if p.alive and p.pos.distance_to(an.pos) < reach:
                        targets.append(("p", p.pos))
                    for m in self.mutants:
                        if not m.dead and m.pos.distance_to(an.pos) < reach:
                            targets.append((m, m.pos))
                    if targets:
                        an.cd = random.uniform(0.9, 1.6)
                        for tgt, pos in targets[:4]:
                            self.bolts.append(
                                Obj(
                                    pts=make_bolt(an.pos, pos, 5, 24),
                                    life=0.16,
                                    max=0.16,
                                    color=(150, 210, 255),
                                    width=3,
                                )
                            )
                            self.emit(
                                "spark",
                                pos,
                                8,
                                (100, 300),
                                (0.1, 0.3),
                                (1, 2),
                                (170, 220, 255),
                                drag=5,
                                glow=True,
                            )
                            if tgt == "p":
                                self.hurt_player(18, norm(p.pos - an.pos))
                            else:
                                self.damage_mutant(
                                    tgt, 70, norm(tgt.pos - an.pos), 200, quiet=True
                                )
                                if tgt.dead:
                                    self.ftext(tgt.pos, "РАЗРЯД!", CYAN, 18, 1.0)
                        self.light(an.pos, 380, (120, 190, 255), 0.18)
                        self.sfx.play("zap", 0.8, an.pos)
                        self.add_shake(0.12 * self.near_k(an.pos))
            elif k == "fire":
                an.st -= dt
                if an.state == "idle":
                    an.cd -= dt
                    if random.random() < dt * 4:
                        self.parts.append(
                            P(
                                "ember",
                                an.pos.x + random.uniform(-20, 20),
                                an.pos.y + random.uniform(-20, 20),
                                random.uniform(-15, 15),
                                random.uniform(-50, -20),
                                1.0,
                                2,
                                (255, 140, 50),
                                0.5,
                                glow=True,
                            )
                        )
                    if an.cd <= 0:
                        trig = p.alive and p.pos.distance_to(an.pos) < an.r + 10
                        trig = trig or any(
                            m.pos.distance_to(an.pos) < an.r
                            for m in self.mutants
                            if not m.dead
                        )
                        if trig:
                            an.state, an.st = "armed", 0.3
                            self.sfx.play("whoosh", 0.6, an.pos)
                elif an.state == "armed":
                    if an.st <= 0:
                        an.state, an.st = "active", 1.3
                        self.sfx.play("fire", 0.9, an.pos)
                        self.add_shake(0.1 * self.near_k(an.pos))
                elif an.state == "active":
                    self.emit(
                        "fire",
                        an.pos,
                        5,
                        (30, 160),
                        (0.3, 0.7),
                        (6, 14),
                        (255, 170, 80),
                        drag=2,
                        glow=True,
                    )
                    if random.random() < 0.3:
                        self.emit(
                            "smoke",
                            an.pos,
                            1,
                            (20, 60),
                            (0.8, 1.5),
                            (8, 14),
                            (50, 46, 42),
                            grow=20,
                        )
                    reach = an.r * 1.15
                    if p.alive and p.pos.distance_to(an.pos) < reach:
                        self.hurt_player(42 * dt, raw=True)
                    for m in self.mutants:
                        if not m.dead and m.pos.distance_to(an.pos) < reach + m.r:
                            self.damage_mutant(m, 90 * dt, V(), 0, quiet=True)
                            if m.dead:
                                self.ftext(m.pos, "ПЕКЛО!", (255, 150, 60), 18, 1.0)
                    if an.st <= 0:
                        an.state, an.cd = "idle", 1.6
            elif k == "acid":
                if random.random() < dt * 5:
                    q = an.pos + from_angle(
                        random.uniform(0, TAU), random.uniform(0, an.r * 0.6)
                    )
                    self.parts.append(
                        P(
                            "bubble",
                            q.x,
                            q.y,
                            0,
                            0,
                            random.uniform(0.4, 0.9),
                            random.uniform(2, 5),
                            (150, 240, 100),
                            0,
                        )
                    )
                if p.alive and p.pos.distance_to(an.pos) < an.r * 0.8:
                    p.slow = 0.5
                    self.hurt_player(9 * dt, raw=True)
                for m in self.mutants:
                    if not m.dead and m.pos.distance_to(an.pos) < an.r * 0.8:
                        m.slow = 0.55
                        self.damage_mutant(m, 22 * dt, V(), 0, quiet=True)

    def update_hazards(self, dt):
        if dt <= 0:
            return
        p = self.player
        keep = []
        for hz in self.hazards:
            hz.life -= dt
            if hz.life <= 0:
                continue
            if hz.kind == "fire" and random.random() < 0.6:
                self.emit(
                    "fire",
                    hz.pos + V(random.uniform(-14, 14), random.uniform(-14, 14)),
                    1,
                    (10, 50),
                    (0.3, 0.6),
                    (4, 9),
                    (255, 160, 70),
                    drag=2,
                    glow=True,
                )
            if p.alive and p.pos.distance_to(hz.pos) < hz.r:
                if hz.kind == "acid":
                    p.slow = min(p.slow, 0.6)
                    self.hurt_player(10 * dt, raw=True)
                else:
                    self.hurt_player(20 * dt, raw=True)
            for m in self.mutants:
                if not m.dead and m.pos.distance_to(hz.pos) < hz.r + m.r:
                    self.damage_mutant(
                        m, (12 if hz.kind == "acid" else 40) * dt, V(), 0, quiet=True
                    )
            keep.append(hz)
        self.hazards = keep

    def update_hotspots(self, dt):
        p = self.player
        self.rad_rate = 0.0
        if not p.alive or dt <= 0:
            return
        for pos, r, strength in self.world.hotspots:
            d = p.pos.distance_to(pos)
            if d < r:
                self.rad_rate += strength * (1 - d / r) + 1.5
        for an in self.anomalies:
            d = p.pos.distance_to(an.pos)
            if d < an.r * 1.4:
                self.rad_rate += 2.5 * (1 - d / (an.r * 1.4))
        p.rad = clamp(
            p.rad + self.rad_rate * dt - (0 if self.rad_rate > 0 else 1.2 * dt), 0, 100
        )
        if p.rad > 70:
            self.hurt_player((p.rad - 70) * 0.06 * dt, raw=True)
        if self.rad_rate > 0 and random.random() < self.rad_rate * 1.6 * dt:
            self.sfx.play("click", random.uniform(0.3, 0.8))
            if random.random() < 0.4:
                self.sfx.play("click", random.uniform(0.2, 0.6))

    def update_barrels(self, dt):
        if dt <= 0:
            return
        for s in self.world.solids:
            if s.kind != "barrel" or not s.alive or s.fuse < 0:
                continue
            s.fuse -= dt
            self.emit(
                "fire",
                s.pos,
                2,
                (20, 80),
                (0.2, 0.4),
                (4, 8),
                (255, 170, 80),
                drag=2,
                glow=True,
            )
            if s.fuse <= 0:
                s.alive = False
                self.explode(s.pos, 160, 150)
                self.ftext(s.pos + V(0, -30), "БА-БАХ!", (255, 160, 60), 24, 1.0)

    def update_items(self, dt):
        if dt <= 0:
            return
        p = self.player
        # артефакты
        best = None
        for art in self.artifacts[:]:
            art.t += dt
            if not p.alive:
                continue
            d = art.pos.distance_to(p.pos)
            if best is None or d < best[0]:
                best = (d, art)
            if d < 24:
                self.collect_artifact(art)
        self.det_info = best
        self.det_led = max(0.0, self.det_led - dt)
        if best is not None and best[0] < 520:
            self.det_t -= dt
            if self.det_t <= 0:
                self.det_t = 0.07 + best[0] / 520 * 1.0
                self.det_led = 0.07
                self.sfx.play("beep", 0.25 + 0.3 * (1 - best[0] / 520))
        # подбираемые предметы
        keep = []
        for pk in self.pickups:
            pk.life -= dt
            pk.t += dt
            if pk.life <= 0:
                continue
            if p.alive:
                dv = p.pos - pk.pos
                d = dv.length()
                if d < 95 and d > 1:
                    pk.pos += dv / d * min(d, 520 * dt)
                if d < 20:
                    self.collect_pickup(pk)
                    continue
            keep.append(pk)
        self.pickups = keep

    def collect_artifact(self, art):
        p = self.player
        spec = ARTIFACTS[art.kind]
        self.artifacts.remove(art)
        self.arts_found += 1
        self.score += spec["score"]
        k = art.kind
        if k == "kaplya":
            p.hp = min(100.0, p.hp + 40)
        elif k == "svetlyak":
            p.rad = 0.0
        elif k == "ezh":
            p.buffs["damage"] = 20.0
        elif k == "vihr":
            p.buffs["speed"] = 20.0
        elif k == "serdce":
            p.hp = 100.0
            p.rad = 0.0
            p.buffs["shield"] = 6.0
        self.sfx.play("artifact", 0.8)
        self.emit(
            "flash",
            art.pos,
            30,
            (60, 320),
            (0.4, 1.0),
            (3, 7),
            spec["color"],
            drag=3,
            glow=True,
        )
        self.light(art.pos, 420, spec["color"], 0.5)
        self.rings.append(
            Obj(
                pos=V(art.pos),
                r0=10,
                r1=140,
                life=0.5,
                max=0.5,
                color=spec["color"],
                dmg=0,
                hit=True,
                width=3,
            )
        )
        self.show_banner(f"АРТЕФАКТ «{spec['name']}»", spec["color"], 2.2, 44)
        self.add_feed(
            f"{spec['name']}: {spec['text']}  +{spec['score']}", spec["color"]
        )

    def collect_pickup(self, pk):
        p = self.player
        k = pk.kind
        if k == "ammo":
            p.guns[1].reserve += 6
            p.guns[2].reserve += 30
        elif k == "med":
            p.hp = min(100.0, p.hp + 35)
        elif k == "gren":
            p.grenades = min(6, p.grenades + 1)
        elif k == "antirad":
            p.rad = max(0.0, p.rad - 50)
        color, label = PICKUPS[k]
        self.ftext(pk.pos + V(0, -14), label, color, 16, 1.0)
        self.sfx.play("pickup", 0.5)

    def update_emission(self, dt):
        if dt <= 0:
            return
        p = self.player
        self.em_timer -= dt
        st = self.em_state
        if st == "calm":
            if self.em_timer <= 0 and p.alive:
                self.em_state, self.em_timer = "warn", 25.0
                self.show_banner("ВНИМАНИЕ! ПРИБЛИЖАЕТСЯ ВЫБРОС", RED, 3.0, 38)
                self.add_feed("Найди укрытие — зелёные метки на карте", GREEN)
        elif st == "warn":
            k = 1 - self.em_timer / 25.0
            self.add_shake(0.004 + 0.012 * k)
            if random.random() < dt * (0.15 + k * 0.8):
                self.lightning_strike(dmg=False, far=True)
            if self.em_timer <= 0:
                self.em_state, self.em_timer = "surge", 9.0
                self.show_banner("ВЫБРОС!", (255, 70, 50), 2.5, 96)
                self.sfx.play("boom", 1.0)
                self.sfx.play("thunder", 1.0)
                self.flash_t = 0.35
                self.glitch = 0.6
                self.add_shake(0.8)
        elif st == "surge":
            self.add_shake(0.06)
            if random.random() < dt * 3.2:
                self.lightning_strike()
            if random.random() < dt * 1.5:
                self.glitch = max(self.glitch, 0.2)
            if p.alive and not p.in_shelter:
                self.hurt_player(26 * dt, raw=True)
                p.rad = min(100.0, p.rad + 20 * dt)
            for m in self.mutants:
                if not m.dead and not self.in_shelter(m.pos):
                    self.damage_mutant(
                        m, (25 if m.kind == "boss" else 75) * dt, V(), 0, quiet=True
                    )
            if self.em_timer <= 0:
                self.em_state, self.em_timer = "calm", 105.0
                self.cycle += 1
                if p.alive:
                    self.surges_survived += 1
                    self.score += 1000
                    self.show_banner("ВЫ ПЕРЕЖИЛИ ВЫБРОС  +1000", GREEN, 3.0, 46)
                    self.add_feed("Выброс породил новые артефакты", CYAN)
                for _ in range(4):
                    if len(self.artifacts) < 14:
                        self.spawn_artifact()
                if self.boss is None:
                    self.schedule(5.0, self.spawn_boss)

    def lightning_strike(self, dmg=True, far=False):
        tl = self.cam_topleft()
        if far:
            pos = tl + V(random.uniform(-200, W + 200), random.uniform(-200, H + 200))
        else:
            pos = tl + V(random.uniform(60, W - 60), random.uniform(60, H - 60))
        top = pos + V(random.uniform(-260, 260), -900)
        self.bolts.append(
            Obj(
                pts=make_bolt(top, pos, 6, 90),
                life=0.22,
                max=0.22,
                color=(255, 170, 150),
                width=3,
            )
        )
        self.flash_t = max(self.flash_t, 0.12)
        self.light(pos, 600, (255, 170, 150), 0.3)
        self.sfx.play("thunder", 0.9 if not far else 0.5, cd=0.3)
        if not far:
            self.emit(
                "spark",
                pos,
                20,
                (200, 600),
                (0.2, 0.5),
                (1, 2),
                (255, 200, 180),
                drag=3,
                glow=True,
            )
            self.bake_scorch(pos.x, pos.y, 34)
            self.add_shake(0.25)
        if dmg:
            p = self.player
            if p.alive and not p.in_shelter and p.pos.distance_to(pos) < 90:
                self.hurt_player(25, norm(p.pos - pos))
            for m in self.mutants:
                if not m.dead and m.pos.distance_to(pos) < 100 and m.kind != "boss":
                    self.kill_mutant(m, norm(m.pos - pos))

    def update_weather(self, dt):
        for d in self.rain:
            d[1] += d[2] * dt
            d[0] += d[2] * 0.22 * dt
            if d[1] > H + 20:
                d[1] = random.uniform(-60, -10)
                d[0] = random.uniform(-100, W)
        for f in self.fog:
            f[0] += f[2] * dt
        self.next_lightning -= dt
        if self.next_lightning <= 0 and self.em_state == "calm":
            self.next_lightning = random.uniform(9, 22)
            self.flash_t = 0.12
            self.schedule(0.18, lambda: setattr(self, "flash_t", 0.08))
            self.schedule(
                random.uniform(0.5, 1.5), lambda: self.sfx.play("thunder", 0.6)
            )

    def update_fx(self, dt):
        self.trauma = max(0.0, self.trauma - dt * 1.5)
        self.glitch = max(0.0, self.glitch - dt)
        self.hurt_flash = max(0.0, self.hurt_flash - dt * 1.6)
        self.flash_t = max(0.0, self.flash_t - dt)
        self.hitmarker = max(0.0, self.hitmarker - dt)
        self.killmarker = max(0.0, self.killmarker - dt)
        self.muzzle_t = max(0.0, getattr(self, "muzzle_t", 0.0) - dt)
        self.mm_sweep = (self.mm_sweep + dt * 2.2) % TAU
        if self.banner:
            self.banner[2] -= dt
            if self.banner[2] <= 0:
                self.banner = None
        for f in self.feed:
            f[2] -= dt
        self.feed = [f for f in self.feed if f[2] > 0]
        for t in self.ftexts:
            t.life -= dt
            t.pos += t.vel * dt
            t.vel *= math.exp(-3 * dt)
        self.ftexts = [t for t in self.ftexts if t.life > 0]
        for lt in self.tlights:
            lt[4] -= dt
        self.tlights = [lt for lt in self.tlights if lt[4] > 0]
        for b in self.bolts:
            b.life -= dt
        self.bolts = [b for b in self.bolts if b.life > 0]
        p = self.player
        keep = []
        for rg in self.rings:
            rg.life -= dt
            if rg.life <= 0:
                continue
            r = lerp(rg.r0, rg.r1, 1 - rg.life / rg.max)
            if not rg.hit and p.alive and p.dash_t <= 0:
                if abs(p.pos.distance_to(rg.pos) - r) < 24:
                    rg.hit = True
                    self.hurt_player(rg.dmg, norm(p.pos - rg.pos))
                    p.kb += norm(p.pos - rg.pos) * 500
            keep.append(rg)
        self.rings = keep

    def update_particles(self, dt):
        if dt <= 0:
            return
        terrain = self.world.terrain
        keep = []
        exp = math.exp
        for q in self.parts:
            q.life -= dt
            if q.life <= 0:
                continue
            q.x += q.vx * dt
            q.y += q.vy * dt
            if q.drag:
                dr = exp(-q.drag * dt)
                q.vx *= dr
                q.vy *= dr
            if q.grow:
                q.size += q.grow * dt
            k = q.kind
            if k in ("blood", "chunk", "casing", "debris"):
                q.vz -= 900 * dt
                q.z += q.vz * dt
                if q.z <= 0:
                    q.z = 0
                    if q.vz < -160 and k != "blood":
                        q.vz = -q.vz * 0.35
                        q.vx *= 0.6
                        q.vy *= 0.6
                    else:
                        ix, iy = int(q.x), int(q.y)
                        if 0 <= ix < WORLD and 0 <= iy < WORLD:
                            if k == "blood":
                                pygame.draw.circle(
                                    terrain,
                                    scale_col(q.color, 0.62),
                                    (ix, iy),
                                    max(1, int(q.size)),
                                )
                            elif k == "chunk":
                                pygame.draw.circle(
                                    terrain, (70, 12, 10), (ix, iy), int(q.size) + 1
                                )
                                pygame.draw.circle(
                                    terrain, q.color, (ix, iy), int(q.size)
                                )
                            elif k == "casing":
                                terrain.fill((150, 118, 50), (ix, iy, 3, 2))
                            else:
                                pygame.draw.circle(
                                    terrain, q.color, (ix, iy), int(q.size)
                                )
                        continue
            keep.append(q)
        self.parts = keep

    # ---------------------------------------------------------------- audio
    def update_audio(self, dt):
        s = self.sfx
        if not s.ok:
            return
        s.loop(Sfx.LOOP_WIND, "wind", 0.5)
        playing = self.state in ("play", "dying")
        if playing and self.em_state == "warn":
            s.loop(Sfx.LOOP_SIREN, "siren", 0.55)
        else:
            s.stop(Sfx.LOOP_SIREN)
        if playing and self.em_state == "surge":
            s.loop(Sfx.LOOP_RUMBLE, "rumble", 0.9)
        elif playing and self.em_state == "warn":
            s.loop(Sfx.LOOP_RUMBLE, "rumble", 0.25 * (1 - self.em_timer / 25.0))
        else:
            s.stop(Sfx.LOOP_RUMBLE)
        p = self.player
        if self.state == "play" and p.alive and p.hp < 35:
            s.loop(Sfx.LOOP_HEART, "heart", 0.3 + 0.7 * (35 - p.hp) / 35)
        else:
            s.stop(Sfx.LOOP_HEART)

    # ================================================================ drawing
    def draw(self, inp):
        s = self.screen
        self.frame_lights.clear()
        self.frame_glows.clear()
        self.frame_dots.clear()
        self.frame_lines.clear()
        tl = self.cam_topleft()
        shake = self.trauma**2
        if shake > 0:
            t = self.real_time
            tl.x += (math.sin(t * 47.3) + math.sin(t * 91.7) * 0.5) * 22 * shake
            tl.y += (math.cos(t * 53.1) + math.sin(t * 77.9) * 0.5) * 22 * shake
        tl.x = clamp(tl.x, 0, WORLD - W)
        tl.y = clamp(tl.y, 0, WORLD - H)
        cx, cy = int(tl.x), int(tl.y)
        self.view = (cx, cy)
        s.blit(self.world.terrain, (0, 0), pygame.Rect(cx, cy, W, H))

        self.draw_anomalies(s, cx, cy)
        self.draw_hazards(s, cx, cy)
        self.draw_items(s, cx, cy)
        self.draw_barrels(s, cx, cy)
        for m in self.mutants:
            self.draw_mutant(s, m, cx, cy)
        self.draw_player(s, cx, cy)
        self.draw_grenades(s, cx, cy)
        self.draw_obstacles(s, cx, cy)
        self.draw_particles(s, cx, cy)
        self.draw_fog_rain(s, cx, cy)
        self.render_lighting(s, cx, cy)
        self.draw_emissive(s, cx, cy)
        self.draw_post(s)
        if self.state in ("play", "pause", "dying"):
            self.draw_hud(s, inp)
        if self.state == "title":
            self.draw_title(s)
        elif self.state == "pause":
            self.draw_pause(s)
        elif self.state in ("dead",):
            self.draw_dead(s)
        if self.state != "dead" or True:
            self.draw_crosshair(s, inp)
        if self.show_fps:
            s.blit(
                self.fonts.text(
                    f"{self.clock.get_fps():.0f} fps  parts {len(self.parts)}",
                    14,
                    (200, 255, 200),
                ),
                (8, H - 20),
            )

    def visible(self, x, y, m=100):
        return -m < x < W + m and -m < y < H + m

    # ---------------------------------------------------------------- world layers
    def draw_anomalies(self, s, cx, cy):
        for an in self.anomalies:
            x, y = an.pos.x - cx, an.pos.y - cy
            if not self.visible(x, y, an.r + 60):
                continue
            k = an.kind
            t = an.t
            if k == "vortex":
                for i in range(3):
                    rr = an.r * (0.3 + 0.25 * i) + math.sin(t * 3 + i * 2) * 5
                    pygame.draw.circle(s, (66, 58, 78), (x, y), int(rr), 1)
                for ang, rad, _spd in an.debris:
                    px, py = x + math.cos(ang) * rad, y + math.sin(ang) * rad
                    tx, ty = -math.sin(ang) * 5, math.cos(ang) * 5
                    pygame.draw.line(
                        s, (120, 110, 100), (px - tx, py - ty), (px + tx, py + ty), 2
                    )
                pygame.draw.circle(s, (12, 6, 18), (x, y), 12)
                pulse = 0.6 + 0.4 * math.sin(t * 4)
                self.frame_glows.append((x, y, 36 + 10 * pulse, (130, 70, 230)))
                self.frame_dots.append((x, y, 3, (230, 200, 255)))
                self.frame_lights.append(
                    (an.pos.x, an.pos.y, 240, (130, 80, 220), 0.45 + 0.2 * pulse)
                )
            elif k == "spark":
                flick = random.uniform(0.25, 0.5) if random.random() < 0.3 else 0.3
                self.frame_lights.append(
                    (an.pos.x, an.pos.y, 220, (90, 160, 255), flick)
                )
                self.frame_glows.append((x, y, 16, (110, 190, 255)))
            elif k == "fire":
                if an.state == "armed":
                    pygame.draw.circle(s, (255, 140, 60), (x, y), an.r, 2)
                    self.frame_glows.append((x, y, an.r, (255, 120, 40)))
                if an.state == "active":
                    self.frame_lights.append(
                        (
                            an.pos.x,
                            an.pos.y,
                            380,
                            (255, 140, 60),
                            random.uniform(0.75, 1.0),
                        )
                    )
                else:
                    self.frame_lights.append(
                        (an.pos.x, an.pos.y, 120, (255, 120, 50), 0.3)
                    )
                    self.frame_glows.append((x, y, 10, (180, 70, 20)))
            else:
                ps = an.pool
                s.blit(ps, (x - ps.get_width() / 2, y - ps.get_height() / 2))
                self.frame_lights.append((an.pos.x, an.pos.y, 170, (90, 220, 80), 0.4))
                self.frame_glows.append((x, y, 30, (40, 110, 30)))

    def draw_hazards(self, s, cx, cy):
        for hz in self.hazards:
            x, y = hz.pos.x - cx, hz.pos.y - cy
            if not self.visible(x, y):
                continue
            k = hz.life / hz.max
            if hz.kind == "acid":
                spr = soft_sprite(hz.r, (110, 220, 70), 150, 0.6)
                spr.set_alpha(int(255 * min(1, k * 2)))
                s.blit(spr, (x - hz.r, y - hz.r))
                spr.set_alpha(255)
                self.frame_glows.append((x, y, hz.r * 0.8, (40, 100, 20)))
            else:
                self.frame_lights.append(
                    (hz.pos.x, hz.pos.y, 150, (255, 130, 50), 0.6 * min(1, k * 2))
                )

    def draw_items(self, s, cx, cy):
        p = self.player
        for art in self.artifacts:
            x, y = art.pos.x - cx, art.pos.y - cy
            if not self.visible(x, y):
                continue
            spec = ARTIFACTS[art.kind]
            col = spec["color"]
            d = art.pos.distance_to(p.pos) if p.alive else 9999
            vis = clamp((300 - d) / 130, 0.0, 1.0)
            bob = math.sin(art.t * 3) * 3
            y2 = y + bob
            if vis > 0:
                rot = art.t * 1.5
                if art.kind == "ezh":
                    pts = [
                        (
                            x + math.cos(rot + i * TAU / 12) * (9 if i % 2 else 4),
                            y2 + math.sin(rot + i * TAU / 12) * (9 if i % 2 else 4),
                        )
                        for i in range(12)
                    ]
                elif art.kind == "serdce":
                    pts = [
                        (
                            x + 16 * math.sin(a) ** 3 * 0.5,
                            y2
                            - (
                                13 * math.cos(a)
                                - 5 * math.cos(2 * a)
                                - 2 * math.cos(3 * a)
                            )
                            * 0.5,
                        )
                        for a in [i * TAU / 20 for i in range(20)]
                    ]
                else:
                    n = 4 if art.kind == "kaplya" else 6
                    pts = [
                        (
                            x + math.cos(rot + i * TAU / n) * 7,
                            y2 + math.sin(rot + i * TAU / n) * 7,
                        )
                        for i in range(n)
                    ]
                pygame.draw.polygon(s, scale_col(col, 0.5 + 0.5 * vis), pts)
                pygame.draw.polygon(s, scale_col(col, 1.2), pts, 1)
                self.frame_glows.append(
                    (
                        x,
                        y2,
                        20 + 6 * math.sin(art.t * 5),
                        scale_col(col, 0.4 + 0.6 * vis),
                    )
                )
                self.frame_dots.append((x, y2, 2, (255, 255, 255)))
                if random.random() < 0.08 * vis:
                    self.parts.append(
                        P(
                            "flash",
                            art.pos.x + random.uniform(-10, 10),
                            art.pos.y + random.uniform(-10, 10),
                            0,
                            -20,
                            0.5,
                            2,
                            col,
                            0,
                            glow=True,
                        )
                    )
            self.frame_lights.append(
                (art.pos.x, art.pos.y, 150, col, 0.12 + 0.45 * vis)
            )
        for pk in self.pickups:
            x, y = pk.pos.x - cx, pk.pos.y - cy
            if not self.visible(x, y):
                continue
            if pk.life < 5 and int(pk.life * 6) % 2 == 0:
                continue
            col, _label = PICKUPS[pk.kind]
            y += math.sin(pk.t * 4) * 2
            s.blit(shadow_sprite(7), (x - 9 + 2, y - 6 + 4))
            if pk.kind == "ammo":
                pygame.draw.rect(
                    s, (70, 64, 40), (x - 8, y - 6, 16, 12), border_radius=2
                )
                for i in range(3):
                    pygame.draw.rect(s, col, (x - 6 + i * 5, y - 4, 3, 8))
            elif pk.kind == "med":
                pygame.draw.rect(s, col, (x - 8, y - 7, 16, 14), border_radius=3)
                pygame.draw.rect(s, (210, 30, 30), (x - 2, y - 5, 4, 10))
                pygame.draw.rect(s, (210, 30, 30), (x - 5, y - 2, 10, 4))
            elif pk.kind == "gren":
                pygame.draw.circle(s, (60, 80, 50), (x, y), 7)
                pygame.draw.circle(s, col, (x, y), 7, 2)
                pygame.draw.rect(s, (160, 160, 150), (x - 2, y - 10, 4, 4))
            else:
                pygame.draw.rect(s, col, (x - 7, y - 7, 14, 14), border_radius=3)
                pygame.draw.circle(s, (30, 30, 20), (x, y), 4)
            self.frame_glows.append((x, y, 14, scale_col(col, 0.35)))

    def draw_barrels(self, s, cx, cy):
        for b in self.world.solids:
            if b.kind != "barrel" or not b.alive:
                continue
            x, y = b.pos.x - cx, b.pos.y - cy
            if not self.visible(x, y):
                continue
            s.blit(shadow_sprite(b.r), (x - b.r * 1.3 + 4, y - b.r * 0.85 + 6))
            col = (160, 44, 32) if b.fuse < 0 else (255, 120, 60)
            pygame.draw.circle(s, col, (x, y), b.r)
            pygame.draw.circle(s, (90, 24, 18), (x, y), b.r, 2)
            pygame.draw.circle(s, (110, 32, 24), (x, y), b.r - 5, 1)
            pygame.draw.circle(s, (40, 40, 40), (x + 4, y - 4), 3)
            pygame.draw.polygon(
                s, (230, 200, 60), [(x - 4, y + 4), (x + 1, y - 3), (x + 4, y + 4)]
            )
            if b.fuse >= 0:
                self.frame_lights.append((b.pos.x, b.pos.y, 160, (255, 140, 60), 0.8))

    def draw_player(self, s, cx, cy):
        p = self.player
        if not p.alive or self.state == "title":
            return
        x, y = p.pos.x - cx, p.pos.y - cy
        c = V(x, y)
        sh = shadow_sprite(p.r)
        s.blit(sh, (x - sh.get_width() / 2 + 4, y - sh.get_height() / 2 + 6))
        f = from_angle(p.angle)
        rv = V(-f.y, f.x)
        sw = math.sin(p.walk) * 7 * min(1.0, p.vel.length() / 150)
        mv = norm(p.vel) if p.vel.length_squared() > 100 else f
        for side in (-1, 1):
            pygame.draw.circle(
                s, (38, 42, 34), c + V(-mv.y, mv.x) * side * 6 + mv * (sw * side), 5
            )
        hurt = p.invuln > 0.18
        body = (255, 255, 255) if hurt else (78, 92, 64)
        bp = c - f * 9
        pygame.draw.circle(s, (62, 58, 44), bp, 9)
        pygame.draw.circle(s, (44, 42, 32), bp, 9, 2)
        pygame.draw.circle(s, body, c, 13)
        pygame.draw.circle(s, (48, 58, 40), c, 13, 2)
        spec = p.gun.spec
        g0 = c + f * 6 + rv * 5
        g1 = g0 + f * spec["gun"]
        pygame.draw.line(s, (22, 22, 22), g0, g1, 6)
        pygame.draw.line(s, (90, 90, 88), g0, g1, 2)
        pygame.draw.circle(s, (70, 80, 58), g0 + f * 3, 4)
        pygame.draw.circle(s, (70, 80, 58), g0 + f * (spec["gun"] * 0.6) - rv * 2, 4)
        hp_ = c + f * 2
        pygame.draw.circle(s, (56, 68, 48), hp_, 8)
        pygame.draw.circle(s, (104, 108, 100), hp_ + f * 6, 4)
        pygame.draw.circle(s, (36, 36, 36), hp_ + f * 6, 4, 1)
        for side in (-1, 1):
            self.frame_dots.append(
                (
                    hp_.x + f.x * 4 + rv.x * side * 3,
                    hp_.y + f.y * 4 + rv.y * side * 3,
                    1,
                    (120, 255, 160),
                )
            )
        if p.buffs["shield"] > 0:
            pygame.draw.circle(
                s, (255, 90, 160), c, 22 + int(math.sin(self.time * 10) * 2), 2
            )
            self.frame_glows.append((x, y, 34, (120, 30, 70)))
        self.frame_lights.append((p.pos.x, p.pos.y, 110, (90, 100, 90), 0.5))

    def draw_mutant(self, s, m, cx, cy):
        x, y = m.pos.x - cx, m.pos.y - cy
        if not self.visible(x, y, 120):
            return
        k = m.kind
        r = m.r
        c = V(x, y)
        if k == "brute" and m.state == "windup":
            c += V(random.uniform(-2, 2), random.uniform(-2, 2))
        f = from_angle(m.facing)
        rv = V(-f.y, f.x)
        col = m.sp["color"]
        if m.flash > 0:
            col = (255, 255, 255)
        dark = scale_col(col, 0.6)
        if k != "phantom":
            sh = shadow_sprite(r)
            s.blit(sh, (x - sh.get_width() / 2 + 3, y - sh.get_height() / 2 + 5))
        eye_col = (255, 40, 30)
        eye_r = 6
        head = c + f * r * 0.9
        if k == "runner":
            for i, off in enumerate((0.7, 1.6, 2.4)):
                for side in (-1, 1):
                    ph = math.sin(m.anim * 16 + i * 2.1 + (side > 0) * 3.14)
                    ang = m.facing + side * (off + ph * 0.25)
                    knee = c + from_angle(ang, r * 1.35)
                    foot = knee + from_angle(ang + side * 0.6, r * 0.9)
                    pygame.draw.line(s, dark, c, knee, 3)
                    pygame.draw.line(s, dark, knee, foot, 2)
            pygame.draw.circle(s, col, c, r)
            pygame.draw.circle(s, scale_col(col, 0.75), c - f * 3, r - 3)
            pygame.draw.circle(s, scale_col(col, 1.15), head, int(r * 0.62))
            eyes = [head + f * 3 + rv * 3, head + f * 3 - rv * 3]
        elif k == "brute":
            for side in (-1, 1):
                pygame.draw.circle(
                    s, dark, c + rv * side * r * 0.9 + f * r * 0.4, int(r * 0.45)
                )
            pygame.draw.circle(s, col, c, r)
            for i in range(4):
                pc = c - f * (i * 6 - 4) + rv * ((i % 2) * 2 - 1) * 4
                pygame.draw.circle(s, scale_col(col, 0.72), pc, int(r * 0.5))
                pygame.draw.circle(s, scale_col(col, 0.5), pc, int(r * 0.5), 2)
            head = c + f * r * 0.75
            pygame.draw.circle(s, scale_col(col, 1.1), head, int(r * 0.4))
            eyes = [head + f * 5 + rv * 5, head + f * 5 - rv * 5]
            eye_r = 8
            if m.state == "windup":
                eye_col, eye_r = (255, 230, 80), 14
            if m.state == "stun":
                for i in range(3):
                    a = self.time * 6 + i * TAU / 3
                    self.frame_dots.append(
                        (
                            x + math.cos(a) * 20,
                            y - r - 6 + math.sin(a) * 6,
                            2,
                            (255, 240, 120),
                        )
                    )
        elif k == "spitter":
            for side in (-1, 1):
                for off in (0.9, 2.2):
                    ang = m.facing + side * off + math.sin(m.anim * 10 + off) * 0.2
                    pygame.draw.line(s, dark, c, c + from_angle(ang, r * 1.4), 4)
            pygame.draw.circle(s, col, c, r)
            for i in (-1, 0, 1):
                sp_ = c - f * r * 0.35 + rv * i * r * 0.5
                pr = 5 + math.sin(m.anim * 6 + i) * 1.5
                pygame.draw.circle(s, (130, 220, 70), sp_, int(pr))
                self.frame_glows.append((sp_.x, sp_.y, 12, (60, 140, 30)))
            pygame.draw.circle(s, (40, 30, 20), head, 5)
            eyes = [head + rv * 5, head - rv * 5]
            eye_col = (200, 255, 80)
            if m.cd < 0.5:
                self.frame_glows.append((head.x, head.y, 16, (90, 200, 40)))
        elif k == "phantom":
            surf = m.surf
            surf.fill((0, 0, 0, 0))
            sc = V(surf.get_width() / 2, surf.get_height() / 2)
            for i in range(5):
                tail = sc - f * (i * 5) + rv * math.sin(m.anim * 8 + i) * 4
                pygame.draw.circle(
                    surf, (40, 30, 60, 200 - i * 35), tail, int(r * (1 - i * 0.15))
                )
            pygame.draw.circle(
                surf, (*col, 230) if m.flash <= 0 else (255, 255, 255, 255), sc, r
            )
            surf.set_alpha(int(25 + 230 * m.vis))
            s.blit(surf, (x - sc.x, y - sc.y))
            eyes = [head + rv * 4, head - rv * 4]
            eye_col = (190, 110, 255)
            if m.vis < 0.3:
                eye_r = 4
        else:  # boss
            spikes = []
            for i in range(16):
                a = m.anim * 0.4 + i * TAU / 16
                rr = r * (1.28 if i % 2 == 0 else 0.92)
                spikes.append(c + from_angle(a, rr))
            pygame.draw.polygon(s, scale_col(col, 0.55), spikes)
            for side in (-1, 1):
                pygame.draw.circle(
                    s, dark, c + rv * side * r * 0.95 + f * r * 0.35, int(r * 0.42)
                )
            pygame.draw.circle(s, col, c, r)
            for i in range(5):
                pc = c - f * (i * 9 - 10) + rv * ((i % 2) * 2 - 1) * 8
                pygame.draw.circle(s, scale_col(col, 0.7), pc, int(r * 0.45))
                pygame.draw.circle(s, scale_col(col, 0.45), pc, int(r * 0.45), 3)
            head = c + f * r * 0.7
            pygame.draw.circle(s, scale_col(col, 1.1), head, int(r * 0.42))
            eyes = [head + f * 9 + rv * o for o in (-12, -5, 5, 12)] + [
                head + f * 2 + rv * o for o in (-8, 8)
            ]
            eye_col = (255, 140, 40) if not m.rage else (255, 40, 30)
            eye_r = 8
            if m.rage:
                self.frame_glows.append((x, y, r * 1.6, (90, 10, 10)))
            if m.state == "windup":
                prog = 1 - max(0.0, m.st) / 0.85
                pygame.draw.circle(s, (180, 40, 30), c, int(280 * prog), 2)
                self.frame_lines.append(("circle", (255, 80, 50), (x, y), 280, 1))
            self.frame_lights.append((m.pos.x, m.pos.y, 220, (255, 90, 60), 0.35))
        for e in eyes:
            self.frame_glows.append((e.x, e.y, eye_r, eye_col))
            self.frame_dots.append(
                (e.x, e.y, 1.6 if k != "boss" else 2.4, (255, 240, 220))
            )
        if k not in ("runner", "boss") and m.hp < m.maxhp:
            w = r * 2
            pygame.draw.rect(s, (20, 10, 10), (x - w / 2, y - r - 12, w, 4))
            pygame.draw.rect(
                s, (220, 50, 40), (x - w / 2, y - r - 12, w * max(0, m.hp) / m.maxhp, 4)
            )

    def draw_grenades(self, s, cx, cy):
        for g in self.grenades:
            x, y = g.pos.x - cx, g.pos.y - cy
            s.blit(shadow_sprite(5), (x - 6, y - 3))
            gy = y - g.z * 0.5
            pygame.draw.circle(s, (54, 70, 46), (x, gy), 5 + int(g.z / 60))
            pygame.draw.circle(s, (30, 36, 26), (x, gy), 5 + int(g.z / 60), 1)
            if g.blink < 0.05:
                self.frame_glows.append((x, gy, 14, (255, 40, 30)))
                self.frame_dots.append((x, gy, 2, (255, 200, 200)))
        for gl in self.globs:
            x, y = gl.pos.x - cx, gl.pos.y - cy
            self.frame_glows.append((x, y, 18, (90, 220, 50)))
            self.frame_dots.append((x, y, 4, (200, 255, 150)))
            self.frame_lights.append((gl.pos.x, gl.pos.y, 120, (100, 230, 70), 0.4))

    def draw_obstacles(self, s, cx, cy):
        view = pygame.Rect(cx - 60, cy - 60, W + 120, H + 120)
        p = self.player
        for ob in self.world.solids:
            if ob.rect is not None:
                if view.colliderect(ob.rect):
                    s.blit(ob.surf, (ob.rect.x - cx, ob.rect.y - cy))
            elif ob.kind == "tree":
                x, y = ob.pos.x - cx, ob.pos.y - cy
                if not self.visible(x, y, 60):
                    continue
                cr = ob.surf.get_width() / 2
                near = p.alive and p.pos.distance_to(ob.pos) < cr + 12
                ob.surf.set_alpha(110 if near else 255)
                s.blit(ob.surf, (x - cr, y - cr))

    def draw_particles(self, s, cx, cy):
        for q in self.parts:
            if q.glow:
                continue
            x = q.x - cx
            y = q.y - cy - q.z * 0.5
            if x < -40 or x > W + 40 or y < -40 or y > H + 40:
                continue
            k = q.kind
            t = q.life / q.max
            if k == "smoke":
                spr = soft_sprite(int(q.size) // 3 * 3 + 3, q.color, 110)
                spr.set_alpha(int(255 * t))
                r_ = spr.get_width() / 2
                s.blit(spr, (x - r_, y - r_))
                spr.set_alpha(255)
            elif k in ("blood", "chunk", "debris"):
                pygame.draw.circle(s, q.color, (x, y), max(1, int(q.size)))
            elif k == "casing":
                pygame.draw.line(s, q.color, (x, y), (x + 3, y + 1), 2)
            elif k == "dust":
                pygame.draw.circle(
                    s,
                    scale_col(q.color, 0.5 + 0.5 * t),
                    (x, y),
                    max(1, int(q.size * (1.5 - t * 0.5))),
                )
            elif k == "ghost":
                spr = soft_sprite(14, q.color, 120)
                spr.set_alpha(int(200 * t))
                s.blit(spr, (x - 14, y - 14))
                spr.set_alpha(255)
            elif k == "bubble":
                pygame.draw.circle(
                    s, q.color, (x, y), max(1, int(q.size * (1.4 - t))), 1
                )

    def draw_fog_rain(self, s, cx, cy):
        span_x, span_y = W + 600, H + 600
        for f in self.fog:
            r = f[3]
            fx = (f[0] - cx * 0.85) % span_x - 300
            fy = (f[1] - cy * 0.85) % span_y - 300
            s.blit(soft_sprite(r, (150, 160, 152), 46, 1.2), (fx - r, fy - r))
        col = (150, 160, 190)
        for d in self.rain:
            x, y, _sp, ln = d
            pygame.draw.line(s, col, (x, y), (x - ln * 0.22, y - ln), 1)
        for _ in range(7):
            pygame.draw.circle(
                s, (130, 140, 170), (random.randrange(W), random.randrange(H)), 2, 1
            )

    # ---------------------------------------------------------------- lighting
    def ambient(self):
        if self.state == "title":
            base = (48, 52, 68)
        else:
            base = (34, 38, 54)
        st = self.em_state if self.state != "title" else "calm"
        if st == "warn":
            k = 1 - self.em_timer / 25.0
            base = lerp_col(base, (80, 22, 24), k)
            if random.random() < 0.04 * k:
                base = (130, 40, 36)
        elif st == "surge":
            fl = random.random()
            base = (int(120 + 110 * fl), int(30 + 40 * fl), int(26 + 20 * fl))
        if self.flash_t > 0:
            k = min(1.0, self.flash_t * 8)
            base = lerp_col(
                base, (210, 205, 235) if st == "calm" else (255, 160, 150), k
            )
        return base

    def render_lighting(self, s, cx, cy):
        lm = self.lightmap
        lm.fill(self.ambient())
        add = pygame.BLEND_RGB_ADD
        for lt in self.tlights:
            self.frame_lights.append((lt[0], lt[1], lt[2], lt[3], lt[4] / lt[5]))
        for x, y, r, color, inten in self.frame_lights:
            lx = (x - cx) / LS
            ly = (y - cy) / LS
            rr = r / LS
            if lx < -rr or lx > LW + rr or ly < -rr or ly > LH + rr:
                continue
            tex = light_tex(r, color, inten)
            hw = tex.get_width() / 2
            lm.blit(tex, (lx - hw, ly - hw), special_flags=add)
        p = self.player
        if p.alive and p.flashlight and self.state != "title":
            fm = self.flashmap
            fm.fill((0, 0, 0))
            px = (p.pos.x - cx) / LS
            py = (p.pos.y - cy) / LS
            flick = 1.0
            if self.em_state == "surge" and random.random() < 0.25:
                flick = random.uniform(0.2, 0.7)
            rot = pygame.transform.rotate(self.cone, -math.degrees(p.angle))
            rect = rot.get_rect(center=(px, py))
            fm.blit(rot, rect)
            if flick < 1.0:
                self.tint_small.fill((int(255 * flick),) * 3)
                fm.blit(self.tint_small, (0, 0), special_flags=pygame.BLEND_RGB_MULT)
            self.cast_shadows(fm, px, py, cx, cy)
            lm.blit(fm, (0, 0), special_flags=add)
        pygame.transform.smoothscale(lm, (W, H), self.lm_big)
        s.blit(self.lm_big, (0, 0), special_flags=pygame.BLEND_RGB_MULT)

    def cast_shadows(self, fm, px, py, cx, cy):
        far = 900
        wx = px * LS + cx
        wy = py * LS + cy
        aim = self.player.angle
        for ob in self.world.solids:
            if ob.rect is not None:
                rc = ob.rect
                ddx, ddy = rc.centerx - wx, rc.centery - wy
                if abs(ddx) > 640 + rc.w / 2 or abs(ddy) > 640 + rc.h / 2:
                    continue
                half = math.hypot(rc.w, rc.h) / 2
                dist = math.hypot(ddx, ddy)
                if dist > half and abs(
                    angle_diff(math.atan2(ddy, ddx), aim)
                ) > 0.55 + math.asin(min(1.0, half / dist)):
                    continue
                x0, y0 = (rc.left - cx) / LS, (rc.top - cy) / LS
                x1, y1 = (rc.right - cx) / LS, (rc.bottom - cy) / LS
                corners = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
                normals = ((0, -1), (1, 0), (0, 1), (-1, 0))
                for i in range(4):
                    a = corners[i]
                    b = corners[(i + 1) % 4]
                    nx, ny = normals[i]
                    if (px - a[0]) * nx + (py - a[1]) * ny < 0:
                        ax, ay = a[0] - px, a[1] - py
                        bx, by = b[0] - px, b[1] - py
                        la = math.hypot(ax, ay) or 1
                        lb = math.hypot(bx, by) or 1
                        pygame.draw.polygon(
                            fm,
                            (0, 0, 0),
                            (
                                a,
                                b,
                                (b[0] + bx / lb * far, b[1] + by / lb * far),
                                (a[0] + ax / la * far, a[1] + ay / la * far),
                            ),
                        )
            elif ob.alive and ob.kind in ("tree", "barrel"):
                ox, oy = (ob.pos.x - cx) / LS, (ob.pos.y - cy) / LS
                dx, dy = ox - px, oy - py
                d = math.hypot(dx, dy)
                rr = ob.r / LS
                if (
                    d < rr + 1
                    or d > 310
                    or abs(angle_diff(math.atan2(dy, dx), aim)) > 0.65
                ):
                    continue
                ux, uy = dx / d, dy / d
                a = (ox - uy * rr, oy + ux * rr)
                b = (ox + uy * rr, oy - ux * rr)
                pygame.draw.polygon(
                    fm,
                    (0, 0, 0),
                    (
                        a,
                        b,
                        (b[0] + (b[0] - px) * 4, b[1] + (b[1] - py) * 4),
                        (a[0] + (a[0] - px) * 4, a[1] + (a[1] - py) * 4),
                    ),
                )

    # ---------------------------------------------------------------- emissive pass
    def draw_emissive(self, s, cx, cy):
        add = pygame.BLEND_RGB_ADD
        p = self.player
        # пули
        for b in self.bullets:
            x, y = b.pos.x - cx, b.pos.y - cy
            tail = (x - b.vel.x * 0.022, y - b.vel.y * 0.022)
            pygame.draw.line(s, scale_col(b.color, 0.6), tail, (x, y), 3)
            pygame.draw.line(
                s, (255, 250, 230), ((x + tail[0]) / 2, (y + tail[1]) / 2), (x, y), 1
            )
            self.frame_glows.append((x, y, 9, scale_col(b.color, 0.5)))
        # вспышка выстрела
        if self.muzzle_t > 0 and p.alive and hasattr(self, "flash_gun"):
            mz, ang, big = self.flash_gun
            x, y = mz.x - cx, mz.y - cy
            n = 7
            rr = 22 if big else 14
            pts = []
            for i in range(n * 2):
                a = ang + i * math.pi / n
                ln = rr * (1.0 if i % 2 == 0 else 0.35) * (1.6 if i == 0 else 1.0)
                pts.append((x + math.cos(a) * ln, y + math.sin(a) * ln))
            pygame.draw.polygon(s, (255, 220, 140), pts)
            self.frame_glows.append((x, y, 46 if big else 32, (255, 170, 80)))
        # частицы-свечения
        for q in self.parts:
            if not q.glow:
                continue
            x, y = q.x - cx, q.y - cy
            if x < -40 or x > W + 40 or y < -40 or y > H + 40:
                continue
            t = q.life / q.max
            k = q.kind
            if k == "fire":
                if t > 0.6:
                    col = (255, 220, 140)
                elif t > 0.3:
                    col = (255, 130, 40)
                else:
                    col = (150, 40, 10)
                if q.color[2] > 200:
                    col = (col[2], col[1] // 2, col[0])
                self.frame_glows.append((x, y, q.size * (0.6 + t), col))
            elif k == "spark":
                pygame.draw.line(
                    s,
                    q.color,
                    (x, y),
                    (x - q.vx * 0.025, y - q.vy * 0.025),
                    2 if q.size > 1.5 else 1,
                )
            elif k in ("ember", "flash", "drip"):
                self.frame_glows.append(
                    (x, y, q.size * 2.5 * (0.4 + t), scale_col(q.color, 0.3 + 0.7 * t))
                )
                self.frame_dots.append(
                    (x, y, max(1, q.size * 0.5), scale_col(q.color, 0.6 + 0.4 * t))
                )
        for x, y, r, col in self.frame_glows:
            tex = glow_tex(r, col)
            hw = tex.get_width() / 2
            s.blit(tex, (x - hw, y - hw), special_flags=add)
        for x, y, r, col in self.frame_dots:
            pygame.draw.circle(s, col, (x, y), max(1, int(r)))
        for item in self.frame_lines:
            if item[0] == "circle":
                _k, col, c, r, w = item
                pygame.draw.circle(s, col, c, int(r), w)
        # молнии
        for b in self.bolts:
            k = b.life / b.max
            pts = [(q.x - cx, q.y - cy) for q in b.pts]
            col = scale_col(b.color, 0.4 + 0.6 * k)
            if b.width > 1:
                pygame.draw.lines(s, scale_col(col, 0.5), False, pts, b.width + 3)
            pygame.draw.lines(s, col, False, pts, b.width)
            pygame.draw.lines(s, (255, 255, 255), False, pts, 1)
            end = pts[-1]
            tex = glow_tex(26 if b.width > 1 else 8, col)
            s.blit(
                tex,
                (end[0] - tex.get_width() / 2, end[1] - tex.get_height() / 2),
                special_flags=add,
            )
        # ударные волны
        for rg in self.rings:
            k = rg.life / rg.max
            r = lerp(rg.r0, rg.r1, 1 - k)
            pygame.draw.circle(
                s,
                scale_col(rg.color, k),
                (rg.pos.x - cx, rg.pos.y - cy),
                int(r),
                max(1, int(rg.width * k)),
            )
        # укрытия во время выброса
        if self.state in ("play", "dying") and self.em_state in ("warn", "surge"):
            pulse = 0.5 + 0.5 * math.sin(self.time * 6)
            for sh in self.world.shelters:
                r = sh.move(-cx, -cy)
                if r.colliderect(s.get_rect().inflate(100, 100)):
                    pygame.draw.rect(
                        s, scale_col(GREEN, 0.4 + 0.6 * pulse), r.inflate(8, 8), 3
                    )
                    self.frame_lights.append(
                        (sh.centerx, sh.centery, 260, (60, 220, 90), 0.4)
                    )
        # текст урона
        for t in self.ftexts:
            k = t.life / t.max
            surf = self.fonts.text(t.text, t.size, t.color, True)
            surf.set_alpha(int(255 * min(1, k * 2.5)))
            s.blit(
                surf,
                (
                    t.pos.x - cx - surf.get_width() / 2,
                    t.pos.y - cy - surf.get_height() / 2,
                ),
            )
            surf.set_alpha(255)

    # ---------------------------------------------------------------- post
    def overlay(self, target, color, flags):
        """Полноэкранный fill с blend-флагом через blit: в SDL это в разы быстрее."""
        self.tint.fill(color)
        target.blit(self.tint, (0, 0), special_flags=flags)

    def draw_post(self, s):
        p = self.player
        if self.em_state == "warn" and self.state in ("play", "dying"):
            k = 1 - self.em_timer / 25.0
            self.overlay(s, (int(30 * k), 0, 0), pygame.BLEND_RGB_ADD)
        elif self.em_state == "surge" and self.state in ("play", "dying"):
            self.overlay(s, (random.randint(30, 70), 0, 0), pygame.BLEND_RGB_ADD)
        if self.glitch > 0:
            shift = int(self.glitch * 16) + 2
            red = s.copy()
            self.overlay(red, (255, 0, 0), pygame.BLEND_RGB_MULT)
            self.overlay(s, (0, 255, 255), pygame.BLEND_RGB_MULT)
            s.blit(red, (shift, 0), special_flags=pygame.BLEND_RGB_ADD)
            for _ in range(int(self.glitch * 10)):
                hh = random.randint(4, 30)
                yy = random.randint(0, H - hh)
                band = s.subsurface((0, yy, W, hh)).copy()
                s.blit(band, (random.randint(-30, 30), yy))
        s.blit(self.vignette, (0, 0))
        if p.alive and p.rad > 40 and self.state != "title":
            self.add_vignette(s, "green", (p.rad - 40) / 60 * 0.8)
        red_a = self.hurt_flash
        if p.alive and p.hp < 35 and self.state == "play":
            red_a = max(
                red_a,
                (0.35 + 0.25 * math.sin(self.real_time * 6)) * (35 - p.hp) / 35 + 0.15,
            )
        if not p.alive and self.state != "title":
            red_a = max(red_a, 0.8)
        if red_a > 0:
            self.add_vignette(s, "red", red_a)
        area = pygame.Rect(random.randint(0, 255), random.randint(0, 255), W, H)
        s.blit(self.grain[0], (0, 0), area)
        if p.alive and self.state != "title" and p.rad > 25:
            area.topleft = (random.randint(0, 255), random.randint(0, 255))
            s.blit(self.grain[1], (0, 0), area)

    def add_vignette(self, s, name, k):
        """Аддитивная виньетка заданной силы; уровни яркости готовятся лениво и кэшируются."""
        lvl = int(clamp(k, 0.0, 1.0) * 8 + 0.5)
        if lvl <= 0:
            return
        key = (name, lvl)
        surf = self.vig_levels.get(key)
        if surf is None:
            surf = self.vig_add[name].copy()
            self.overlay(surf, (lvl * 255 // 8,) * 3, pygame.BLEND_RGB_MULT)
            self.vig_levels[key] = surf
        s.blit(surf, (0, 0), special_flags=pygame.BLEND_RGB_ADD)

    def shade(self, s, color, alpha):
        key = ("shade", color, alpha)
        surf = TEX.get(key)
        if surf is None:
            surf = pygame.Surface((W, H), pygame.SRCALPHA)
            surf.fill((color[0], color[1], color[2], alpha))
            surf = surf.convert_alpha()
            TEX[key] = surf
        s.blit(surf, (0, 0))

    # ---------------------------------------------------------------- HUD
    def panel(self, s, rect, alpha=150):
        key = ("panel", rect.w, rect.h, alpha)
        surf = TEX.get(key)
        if surf is None:
            surf = pygame.Surface(rect.size, pygame.SRCALPHA)
            surf.fill((10, 13, 10, alpha))
            pygame.draw.rect(surf, (90, 104, 84, 200), surf.get_rect(), 1)
            pygame.draw.line(surf, (160, 180, 150, 220), (0, 0), (18, 0), 2)
            pygame.draw.line(surf, (160, 180, 150, 220), (0, 0), (0, 12), 2)
            TEX[key] = surf
        s.blit(surf, rect.topleft)

    def bar(self, s, x, y, w, h, frac, col, ghost=None, bg=(30, 30, 28)):
        pygame.draw.rect(s, bg, (x, y, w, h))
        if ghost is not None and ghost > frac:
            pygame.draw.rect(s, (255, 240, 210), (x, y, int(w * clamp(ghost, 0, 1)), h))
        pygame.draw.rect(s, col, (x, y, int(w * clamp(frac, 0, 1)), h))
        pygame.draw.rect(
            s, scale_col(col, 1.3), (x, y, int(w * clamp(frac, 0, 1)), max(1, h // 3))
        )
        for k in range(1, 10):
            pygame.draw.line(
                s, (10, 12, 10), (x + w * k / 10, y), (x + w * k / 10, y + h - 1), 1
            )

    def draw_hud(self, s, inp):
        p = self.player
        T = self.fonts.text
        # --- состояние (низ слева)
        r = pygame.Rect(18, H - 112, 340, 94)
        self.panel(s, r)
        s.blit(T("ЗДОРОВЬЕ", 13, HUD_DIM), (r.x + 12, r.y + 8))
        hp_col = RED if p.hp > 30 or int(self.real_time * 6) % 2 else (255, 120, 100)
        self.bar(s, r.x + 12, r.y + 24, 260, 14, p.hp / 100, hp_col, p.hp_ghost / 100)
        s.blit(T(f"{max(0, int(p.hp)):3d}", 20, HUD_FG, True), (r.x + 282, r.y + 20))
        s.blit(T("РАДИАЦИЯ", 13, HUD_DIM), (r.x + 12, r.y + 44))
        rad_col = RADC if p.rad < 70 or int(self.real_time * 6) % 2 else (255, 255, 120)
        self.bar(s, r.x + 12, r.y + 60, 260, 10, p.rad / 100, rad_col)
        s.blit(T(f"{int(p.rad):3d}", 18, rad_col, True), (r.x + 282, r.y + 54))
        self.bar(s, r.x + 12, r.y + 78, 260, 5, p.stamina / 100, (150, 190, 230))
        if getattr(self, "rad_rate", 0) > 0:
            self.draw_trefoil(s, r.x + 226, r.y + 14, 7, (255, 230, 80))
            s.blit(T("ФОН", 14, (255, 230, 80), True), (r.x + 238, r.y + 6))
        if p.in_shelter:
            s.blit(T("В УКРЫТИИ", 14, GREEN, True), (r.x + 110, r.y + 6))
        # --- оружие (низ справа)
        r = pygame.Rect(W - 318, H - 112, 300, 94)
        self.panel(s, r)
        g = p.gun
        s.blit(T(g.spec["name"], 24, AMBER, True), (r.x + 12, r.y + 8))
        ammo_col = HUD_FG if g.ammo > 0 else RED
        a_s = T(str(g.ammo), 46, ammo_col, True)
        s.blit(a_s, (r.x + 12, r.y + 36))
        res = "∞" if g.reserve is None else str(g.reserve)
        s.blit(T(f"/ {res}", 22, HUD_DIM, True), (r.x + 20 + a_s.get_width(), r.y + 56))
        if g.reload_t > 0:
            k = 1 - g.reload_t / g.spec["reload"]
            pygame.draw.rect(s, (40, 40, 36), (r.x + 12, r.y + 84, 140, 4))
            pygame.draw.rect(s, AMBER, (r.x + 12, r.y + 84, int(140 * k), 4))
            s.blit(T("ПЕРЕЗАРЯДКА", 13, AMBER), (r.x + 160, r.y + 78))
        s.blit(T("ГРАНАТЫ", 13, HUD_DIM), (r.x + 190, r.y + 14))
        for i in range(p.grenades):
            pygame.draw.circle(s, (120, 170, 90), (r.x + 198 + i * 16, r.y + 42), 6)
            pygame.draw.circle(s, (40, 60, 30), (r.x + 198 + i * 16, r.y + 42), 6, 1)
        for i, gun in enumerate(p.guns):
            sr = pygame.Rect(r.x + 12 + i * 58, r.y - 30, 52, 24)
            active = i == p.wi
            pygame.draw.rect(s, (40, 46, 36) if active else (16, 18, 14), sr)
            pygame.draw.rect(s, AMBER if active else (70, 76, 66), sr, 1)
            s.blit(
                T(f"{i + 1}", 12, AMBER if active else HUD_DIM, True),
                (sr.x + 4, sr.y + 4),
            )
            s.blit(
                T(gun.spec["name"][:4], 12, HUD_FG if active else HUD_DIM),
                (sr.x + 16, sr.y + 5),
            )
        if not p.flashlight:
            s.blit(T("ФОНАРЬ ВЫКЛ [F]", 13, HUD_DIM), (r.x + 160, r.y - 24))
        # --- счёт (верх слева)
        s.blit(T("СЧЁТ", 14, HUD_DIM), (22, 16))
        s.blit(T(f"{self.score:,}".replace(",", " "), 34, HUD_FG, True), (22, 32))
        mins, secs = divmod(int(self.time), 60)
        s.blit(
            T(
                f"ВРЕМЯ {mins:02d}:{secs:02d}   УБИТО {self.kills}   АРТЕФАКТЫ {self.arts_found}",
                14,
                HUD_DIM,
            ),
            (22, 74),
        )
        if self.combo >= 2:
            mult = min(5, 1 + self.combo // 5)
            pop = 1 + max(0.0, self.combo_t - 2.3) * 1.5
            cs = T(
                f"КОМБО {self.combo}" + (f"  x{mult}" if mult > 1 else ""),
                int(22 * pop),
                (255, 140, 60),
                True,
            )
            s.blit(cs, (22, 94))
            pygame.draw.rect(
                s,
                (255, 140, 60),
                (22, 94 + cs.get_height(), int(140 * self.combo_t / 2.6), 3),
            )
        by = 130
        for key, label, col in (
            ("damage", "ЁЖ: УРОН", (255, 120, 50)),
            ("speed", "ВИХРЬ: СКОРОСТЬ", (90, 255, 220)),
            ("shield", "СЕРДЦЕ: ЩИТ", (255, 70, 150)),
        ):
            if p.buffs[key] > 0:
                s.blit(T(f"{label}  {p.buffs[key]:.0f}с", 15, col, True), (22, by))
                by += 20
        # --- миникарта
        self.draw_minimap(s)
        # --- выброс
        T_ = self.fonts
        if self.em_state == "warn":
            blink = int(self.real_time * 3) % 2
            txt = T(
                f"ВЫБРОС ЧЕРЕЗ {int(self.em_timer) + 1}",
                30,
                RED if blink else (255, 140, 120),
                True,
            )
            s.blit(txt, (W // 2 - txt.get_width() // 2, 18))
            if not p.in_shelter:
                sub = T("НАЙДИ УКРЫТИЕ!", 18, HUD_FG, True)
                s.blit(sub, (W // 2 - sub.get_width() // 2, 54))
        elif self.em_state == "surge":
            txt = T("ВЫБРОС", 40, (255, 80, 60), True)
            s.blit(
                txt,
                (
                    W // 2 - txt.get_width() // 2 + random.randint(-3, 3),
                    14 + random.randint(-2, 2),
                ),
            )
        else:
            calm = T(
                f"фон спокойный · до выброса ~{int(self.em_timer) + 1} с", 13, HUD_DIM
            )
            s.blit(calm, (W // 2 - calm.get_width() // 2, 14))
        if self.em_state in ("warn", "surge") and p.alive and not p.in_shelter:
            sh = self.nearest_shelter(p.pos)
            self.draw_pointer(
                s,
                V(sh.center),
                GREEN,
                f"УКРЫТИЕ {int(p.pos.distance_to(V(sh.center)) / 10)} м",
            )
        if self.boss is not None and not self.boss.dead:
            b = self.boss
            bw = 520
            bx = W // 2 - bw // 2
            byy = 84
            s.blit(T("КОЛОСС", 16, (255, 120, 90), True), (bx, byy - 20))
            self.bar(s, bx, byy, bw, 12, b.hp / b.maxhp, (200, 40, 40))
            self.draw_pointer(s, b.pos, (255, 90, 60), "КОЛОСС", only_offscreen=True)
        # --- детектор
        if self.det_info is not None and self.det_info[0] < 520:
            d, art = self.det_info
            col = ARTIFACTS[art.kind]["color"]
            r = pygame.Rect(W // 2 - 110, H - 64, 220, 46)
            self.panel(s, r, 130)
            s.blit(T("ДЕТЕКТОР", 13, HUD_DIM), (r.x + 10, r.y + 6))
            led = col if self.det_led > 0 else scale_col(col, 0.25)
            pygame.draw.circle(s, led, (r.right - 18, r.y + 14), 6)
            strength = 1 - d / 520
            for i in range(10):
                on = i < int(strength * 10) + 1
                pygame.draw.rect(
                    s,
                    col if on else (40, 44, 38),
                    (r.x + 10 + i * 19, r.y + 26, 15, 10),
                )
            s.blit(T(f"{int(d / 10)} м", 13, HUD_FG), (r.x + 100, r.y + 6))
        # --- лента сообщений
        y = H - 150
        for text, col, t in reversed(self.feed):
            surf = T(text, 16, col)
            surf.set_alpha(int(255 * min(1, t)))
            s.blit(surf, (W // 2 - surf.get_width() // 2, y))
            surf.set_alpha(255)
            y -= 22
        # --- баннер
        if self.banner:
            text, col, t, dur, size = self.banner
            age = dur - t
            pop = 1.0 + max(0.0, 0.25 - age) * 2.4
            alpha = int(255 * min(1, t * 2))
            surf = T_.text(text, size, col, False, DISPLAY)
            if pop > 1.01:
                surf = pygame.transform.smoothscale(
                    surf, (int(surf.get_width() * pop), int(surf.get_height() * pop))
                )
            sh = T_.text(text, size, (0, 0, 0), False, DISPLAY)
            if pop > 1.01:
                sh = pygame.transform.smoothscale(sh, surf.get_size())
            sh.set_alpha(alpha // 2)
            surf.set_alpha(alpha)
            bx = W // 2 - surf.get_width() // 2
            byy = int(H * 0.28) - surf.get_height() // 2
            s.blit(sh, (bx + 4, byy + 4))
            s.blit(surf, (bx, byy))
            sh.set_alpha(255)
            surf.set_alpha(255)

    def draw_trefoil(self, s, x, y, r, col):
        """Знак радиации: три сектора и точка в центре."""
        spin = self.real_time * 1.5
        for k in range(3):
            a0 = spin + k * TAU / 3
            pts = [
                (
                    x + math.cos(a0 + i * 0.1) * r * 0.38,
                    y + math.sin(a0 + i * 0.1) * r * 0.38,
                )
                for i in range(11)
            ]
            pts += [
                (x + math.cos(a0 + i * 0.1) * r, y + math.sin(a0 + i * 0.1) * r)
                for i in range(10, -1, -1)
            ]
            pygame.draw.polygon(s, col, pts)
        pygame.draw.circle(s, col, (x, y), max(1, int(r * 0.22)))

    def draw_pointer(self, s, target, col, label, only_offscreen=False):
        cx, cy = self.view
        sx, sy = target.x - cx, target.y - cy
        onscreen = 30 < sx < W - 30 and 30 < sy < H - 30
        if only_offscreen and onscreen:
            return
        p = self.player
        px, py = p.pos.x - cx, p.pos.y - cy
        ang = math.atan2(sy - py, sx - px)
        if onscreen:
            ax, ay = sx, sy - 40
            ang = math.pi / 2
        else:
            ax = clamp(px + math.cos(ang) * 1000, 40, W - 40)
            ay = clamp(py + math.sin(ang) * 1000, 110, H - 130)
        pulse = 0.6 + 0.4 * math.sin(self.real_time * 8)
        c2 = scale_col(col, pulse)
        tip = (ax + math.cos(ang) * 16, ay + math.sin(ang) * 16)
        l_ = (ax + math.cos(ang + 2.5) * 12, ay + math.sin(ang + 2.5) * 12)
        r_ = (ax + math.cos(ang - 2.5) * 12, ay + math.sin(ang - 2.5) * 12)
        pygame.draw.polygon(s, c2, (tip, l_, r_))
        t = self.fonts.text(label, 14, col, True)
        s.blit(
            t,
            (
                clamp(ax - t.get_width() / 2, 4, W - t.get_width() - 4),
                ay + (18 if ay < H / 2 else -34),
            ),
        )

    def draw_minimap(self, s):
        p = self.player
        x0, y0 = W - MM - 18, 18
        frame = pygame.Rect(x0 - 6, y0 - 6, MM + 12, MM + 12)
        self.panel(s, frame, 170)
        s.blit(self.world.minimap, (x0, y0))
        k = MM / WORLD
        pulse = 0.5 + 0.5 * math.sin(self.real_time * 6)
        if self.em_state in ("warn", "surge"):
            for sh in self.world.shelters:
                pygame.draw.rect(
                    s,
                    scale_col(GREEN, 0.5 + 0.5 * pulse),
                    (x0 + sh.x * k, y0 + sh.y * k, sh.w * k, sh.h * k),
                    2,
                )
        for an in self.anomalies:
            col = {
                "vortex": (160, 110, 255),
                "spark": (120, 190, 255),
                "fire": (255, 130, 60),
                "acid": (120, 220, 80),
            }[an.kind]
            pygame.draw.circle(
                s, scale_col(col, 0.7), (x0 + an.pos.x * k, y0 + an.pos.y * k), 2
            )
        for m in self.mutants:
            if m.kind == "phantom" and m.vis < 0.3:
                continue
            if m.pos.distance_to(p.pos) < 1000 or m.kind == "boss":
                pygame.draw.circle(
                    s,
                    (255, 60, 50),
                    (x0 + m.pos.x * k, y0 + m.pos.y * k),
                    4 if m.kind == "boss" else 1,
                )
        for art in self.artifacts:
            if art.pos.distance_to(p.pos) < 520 and self.det_led > 0:
                pygame.draw.circle(
                    s,
                    ARTIFACTS[art.kind]["color"],
                    (x0 + art.pos.x * k, y0 + art.pos.y * k),
                    2,
                )
        ppos = (x0 + p.pos.x * k, y0 + p.pos.y * k)
        f = from_angle(p.angle)
        pygame.draw.polygon(
            s,
            (255, 255, 255),
            (
                (ppos[0] + f.x * 6, ppos[1] + f.y * 6),
                (ppos[0] - f.x * 3 - f.y * 3, ppos[1] - f.y * 3 + f.x * 3),
                (ppos[0] - f.x * 3 + f.y * 3, ppos[1] - f.y * 3 - f.x * 3),
            ),
        )
        sw = from_angle(self.mm_sweep, 60)
        pygame.draw.line(s, (60, 140, 70), ppos, (ppos[0] + sw.x, ppos[1] + sw.y), 1)
        s.blit(self.fonts.text("РАДАР", 11, HUD_DIM), (x0, y0 + MM + 8))

    def draw_crosshair(self, s, inp):
        x, y = inp.aim
        if self.state != "play":
            pygame.draw.circle(s, AMBER, (x, y), 4, 1)
            return
        p = self.player
        gap = 7 + p.spread * 120 + (p.gun.spec["spread"] * 80)
        col = (230, 240, 225)
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            pygame.draw.line(
                s,
                (0, 0, 0),
                (x + dx * gap, y + dy * gap),
                (x + dx * (gap + 9), y + dy * (gap + 9)),
                4,
            )
            pygame.draw.line(
                s,
                col,
                (x + dx * gap, y + dy * gap),
                (x + dx * (gap + 9), y + dy * (gap + 9)),
                2,
            )
        pygame.draw.circle(s, (255, 70, 60), (x, y), 2)
        if self.hitmarker > 0 or self.killmarker > 0:
            kill = self.killmarker > 0
            c2 = (255, 60, 50) if kill else (255, 255, 255)
            k = 10 if kill else 7
            for sx, sy in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
                pygame.draw.line(
                    s,
                    c2,
                    (x + sx * 4, y + sy * 4),
                    (x + sx * (4 + k), y + sy * (4 + k)),
                    2,
                )
        g = p.gun
        if g.reload_t > 0:
            k = 1 - g.reload_t / g.spec["reload"]
            pygame.draw.arc(
                s,
                AMBER,
                (x - 20, y - 20, 40, 40),
                math.pi / 2,
                math.pi / 2 + TAU * k,
                3,
            )

    # ---------------------------------------------------------------- screens
    def glitch_title(self, s, text, size, y, col):
        main = self.fonts.text(text, size, col, False, DISPLAY)
        red = self.fonts.text(text, size, (200, 20, 20), False, DISPLAY, (0, 0, 0))
        cyan = self.fonts.text(text, size, (20, 150, 210), False, DISPLAY, (0, 0, 0))
        x = W // 2 - main.get_width() // 2
        j = 3 + (8 if random.random() < 0.06 else 0)
        s.blit(red, (x - j, y), special_flags=pygame.BLEND_RGB_ADD)
        s.blit(cyan, (x + j, y + 1), special_flags=pygame.BLEND_RGB_ADD)
        s.blit(main, (x, y))
        if random.random() < 0.15:
            hh = random.randint(6, 20)
            yy = random.randint(y, y + main.get_height() - hh)
            band = s.subsurface((0, yy, W, hh)).copy()
            s.blit(band, (random.randint(-25, 25), yy))

    def draw_title(self, s):
        T = self.fonts.text
        self.shade(s, (0, 0, 0), 90)
        self.glitch_title(s, "З О Н А", 150, 120, (230, 228, 214))
        sub = T("В  Ы  Б  Р  О  С", 34, (255, 90, 70), True)
        s.blit(sub, (W // 2 - sub.get_width() // 2, 300))
        tag = T("выживи · найди артефакты · переживи выброс", 18, HUD_DIM)
        s.blit(tag, (W // 2 - tag.get_width() // 2, 352))
        if int(self.real_time * 2) % 2 == 0:
            go = T("[ ЛКМ / ENTER ]  —  ВОЙТИ В ЗОНУ", 26, AMBER, True)
            s.blit(go, (W // 2 - go.get_width() // 2, 430))
        lines = [
            "WASD — движение   SHIFT — бег   ПРОБЕЛ — рывок   МЫШЬ — прицел   ЛКМ — огонь",
            "ПКМ/G — граната   1-3/колесо — оружие   R — перезарядка   F — фонарь   M — звук   F11 — экран",
        ]
        for i, ln in enumerate(lines):
            t = T(ln, 15, HUD_DIM)
            s.blit(t, (W // 2 - t.get_width() // 2, H - 90 + i * 22))
        if self.record:
            rec = T(f"РЕКОРД: {self.record}", 18, HUD_FG, True)
            s.blit(rec, (W // 2 - rec.get_width() // 2, 486))

    def draw_pause(self, s):
        self.shade(s, (0, 0, 0), 150)
        T = self.fonts.text
        t = T("ПАУЗА", 64, HUD_FG, False, DISPLAY)
        s.blit(t, (W // 2 - t.get_width() // 2, 200))
        for i, ln in enumerate(
            (
                "ESC / ЛКМ — продолжить",
                "Q — выйти в меню",
                "M — звук   F11 — полный экран",
            )
        ):
            tt = T(ln, 20, HUD_DIM)
            s.blit(tt, (W // 2 - tt.get_width() // 2, 310 + i * 32))

    def draw_dead(self, s):
        self.shade(s, (10, 0, 0), 160)
        T = self.fonts.text
        self.glitch_title(s, "ВЫ ПОГИБЛИ В ЗОНЕ", 78, 130, (235, 70, 60))
        mins, secs = divmod(int(self.time), 60)
        rows = [
            ("Время в Зоне", f"{mins:02d}:{secs:02d}"),
            ("Убито мутантов", str(self.kills)),
            ("Найдено артефактов", str(self.arts_found)),
            ("Пережито выбросов", str(self.surges_survived)),
            ("СЧЁТ", str(self.score)),
            ("Рекорд", str(self.record)),
        ]
        for i, (a, b) in enumerate(rows):
            big = a == "СЧЁТ"
            ta = T(a, 24 if big else 20, AMBER if big else HUD_DIM, big)
            tb = T(b, 24 if big else 20, AMBER if big else HUD_FG, True)
            y = 260 + i * 34
            s.blit(ta, (W // 2 - 220, y))
            s.blit(tb, (W // 2 + 220 - tb.get_width(), y))
        if self.new_record and int(self.real_time * 3) % 2 == 0:
            nr = T("НОВЫЙ РЕКОРД!", 28, (255, 200, 80), True)
            s.blit(nr, (W // 2 - nr.get_width() // 2, 480))
        hint = T("R — снова в Зону      ESC — в меню", 22, HUD_FG, True)
        s.blit(hint, (W // 2 - hint.get_width() // 2, 540))


# ============================================================ entry point
def main():
    pygame.mixer.pre_init(22050, -16, 2, 512)
    pygame.init()
    pygame.display.set_caption("ЗОНА: ВЫБРОС")
    try:
        screen = pygame.display.set_mode((W, H), pygame.SCALED, vsync=1)
    except pygame.error:
        screen = pygame.display.set_mode((W, H))
    pygame.mouse.set_visible(False)
    game = Game(screen)
    game.run()
    pygame.quit()


if __name__ == "__main__":
    main()
