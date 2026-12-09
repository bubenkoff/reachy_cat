# Regenerate: python3 docs/make_drawings.py docs
"""Mounting drawings (SVG) for the laser on Reachy Mini's head. Units: mm, drawn at S px/mm.
Head frame (from the SDK model): x forward, y left, z up; front face at x=41.5, shell z 5.5..99,
camera / eye centres at z=52.5, sides at y=+-75. Laser unit 32 x 24 x 8 mm."""
import sys

S = 3.2
INK, MUTED, RED, HEAD, UNIT = "#2b2118", "#7a6d5d", "#e0322b", "#f3ede4", "#3d6fb6"
FRONT, ZB, ZT, ZEYE, BACK, HW = 41.5, 5.5, 99.0, 52.5, -62.0, 75.0


def svg(w, h, body, title):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
            f'font-family="-apple-system, Segoe UI, Roboto, sans-serif" font-size="13">\n'
            f'<rect width="{w}" height="{h}" fill="#fffdf9"/>\n'
            f'<defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
            f'<path d="M0 0L10 5L0 10z" fill="{INK}"/></marker>'
            f'<marker id="r" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto">'
            f'<path d="M0 0L10 5L0 10z" fill="{RED}"/></marker></defs>\n'
            f'<text x="20" y="30" font-size="18" font-weight="700" fill="{INK}">{title}</text>\n{body}</svg>\n')


def dim(x1, y1, x2, y2, label, off=(0, -8), anchor="middle"):
    mx, my = (x1 + x2) / 2 + off[0], (y1 + y2) / 2 + off[1]
    return (f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{INK}" stroke-width="1" '
            f'marker-start="url(#a)" marker-end="url(#a)"/>'
            f'<text x="{mx:.1f}" y="{my:.1f}" text-anchor="{anchor}" fill="{INK}">{label}</text>\n')


def ext(x1, y1, x2, y2):
    return f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{MUTED}" stroke-width="0.8" stroke-dasharray="3 3"/>\n'


def label(x, y, text, color=MUTED, anchor="start", weight="400"):
    return f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}" fill="{color}" font-weight="{weight}">{text}</text>\n'


def side_view(ox, oy, unit):
    """Robot's left side; robot looks right. ox, oy: page position of head point (x=0, z=0)."""
    X = lambda x: ox + x * S
    Z = lambda z: oy - z * S
    b = f'<rect x="{X(BACK):.1f}" y="{Z(ZT):.1f}" width="{(FRONT - BACK) * S:.1f}" height="{(ZT - ZB) * S:.1f}" rx="{28 * S:.1f}" fill="{HEAD}" stroke="{INK}" stroke-width="1.5"/>\n'
    b += f'<rect x="{X(FRONT) - 6:.1f}" y="{Z(ZEYE + 14):.1f}" width="6" height="{28 * S:.1f}" fill="{INK}" opacity="0.8"/>\n'
    b += label(X(FRONT) + 8, Z(ZEYE + 16), "glasses + camera")
    b += ext(X(FRONT), Z(ZEYE), X(FRONT) + 150, Z(ZEYE))
    b += label(X(FRONT) + 150, Z(ZEYE) + 16, "camera looks this way", anchor="end")
    if unit == "top":
        x0, x1, z0, z1 = 0.0, 32.0, ZT, ZT + 8
    else:
        x0, x1, z0, z1 = FRONT - 13.5 - 32, FRONT - 13.5, ZEYE - 12, ZEYE + 12
    b += f'<rect x="{X(x0):.1f}" y="{Z(z1):.1f}" width="{(x1 - x0) * S:.1f}" height="{(z1 - z0) * S:.1f}" rx="3" fill="{UNIT}" opacity="0.92"/>\n'
    b += label((X(x0) + X(x1)) / 2, (Z(z0) + Z(z1)) / 2 + 5, "LASER", "#fff", "middle", "700")
    zc = (z0 + z1) / 2
    b += f'<circle cx="{X(x1) - 4:.1f}" cy="{Z(zc):.1f}" r="3.5" fill="#fff"/>\n'
    b += f'<line x1="{X(x1):.1f}" y1="{Z(zc):.1f}" x2="{X(FRONT) + 140:.1f}" y2="{Z(zc):.1f}" stroke="{RED}" stroke-width="2" marker-end="url(#r)"/>\n'
    b += label(X(FRONT) + 140, Z(zc) - 8, "beam", RED, "end", "700")
    if unit == "top":
        b += ext(X(x1), Z(z1), X(x1), Z(z1) - 34) + ext(X(FRONT), Z(ZT), X(FRONT), Z(z1) - 34)
        b += dim(X(x1), Z(z1) - 28, X(FRONT), Z(z1) - 28, "9.5")
        b += ext(X(x0), Z(z1), X(x0), Z(z1) - 34)
        b += dim(X(x0), Z(z1) - 28, X(x1), Z(z1) - 28, "32 mm")
        b += dim(X(x0) - 14, Z(z0), X(x0) - 14, Z(z1), "8", off=(-8, 4), anchor="end")
        b += ext(X(0), Z(ZT), X(0), Z(ZB) - 2)
        b += label(X(0) + 4, Z(ZB) - 6, "head centre: the back end goes here")
        b += label(X(-26), Z(ZT) + 22, "microphone grille under the back half (fine: the app doesn't listen)")
    else:
        b += ext(X(x1), Z(z0), X(x1), Z(ZB) + 30) + ext(X(FRONT), Z(ZB), X(FRONT), Z(ZB) + 30)
        b += dim(X(x1), Z(ZB) + 24, X(FRONT), Z(ZB) + 24, "13.5", off=(0, 16))
        b += ext(X(x0), Z(z0), X(x0), Z(ZB) + 30)
        b += dim(X(x0), Z(ZB) + 24, X(x1), Z(ZB) + 24, "32 mm", off=(0, 16))
        b += ext(X(x0), Z(zc), X(BACK) + 10, Z(zc))
        b += dim(X(BACK) + 24, Z(ZT), X(BACK) + 24, Z(zc), "46.5", off=(6, 4), anchor="start")
        b += dim(X(BACK) + 24, Z(zc), X(BACK) + 24, Z(ZB), "47", off=(6, 4), anchor="start")
        b += dim(X(x0) - 12, Z(z1), X(x0) - 12, Z(z0), "24", off=(-6, 4), anchor="end")
    return b


def top_view(ox, oy, unit, s=2.0):
    """Seen from above; robot looks right. ox, oy: page position of head point (x=0, y=0)."""
    X = lambda x: ox + x * s
    Y = lambda y: oy - y * s
    b = f'<rect x="{X(BACK):.1f}" y="{Y(HW):.1f}" width="{(FRONT - BACK) * s:.1f}" height="{2 * HW * s:.1f}" rx="{40 * s:.1f}" fill="{HEAD}" stroke="{INK}" stroke-width="1.5"/>\n'
    b += f'<rect x="{X(FRONT) - 6:.1f}" y="{Y(48):.1f}" width="6" height="{96 * s:.1f}" fill="{INK}" opacity="0.8"/>\n'
    b += label(X(FRONT) + 8, Y(50), "front (glasses)")
    b += ext(X(BACK) - 10, Y(0), X(FRONT) + 150, Y(0))
    b += label(X(BACK) - 12, Y(0) + 4, "centre line", anchor="end")
    if unit == "top":
        x0, x1, y0, y1 = 0.0, 32.0, -12.0, 12.0
    else:
        x0, x1, y0, y1 = FRONT - 13.5 - 32, FRONT - 13.5, HW, HW + 8
    b += f'<rect x="{X(x0):.1f}" y="{Y(y1):.1f}" width="{(x1 - x0) * s:.1f}" height="{(y1 - y0) * s:.1f}" rx="3" fill="{UNIT}" opacity="0.92"/>\n'
    yc = (y0 + y1) / 2
    b += f'<line x1="{X(x1):.1f}" y1="{Y(yc):.1f}" x2="{X(FRONT) + 140:.1f}" y2="{Y(yc):.1f}" stroke="{RED}" stroke-width="2" marker-end="url(#r)"/>\n'
    b += label((X(x0) + X(x1)) / 2, Y(yc) + 5, "LASER", "#fff", "middle", "700") if unit == "top" else ""
    b += dim(X(BACK) + 30, Y(HW), X(BACK) + 30, Y(-HW), "150 mm", off=(6, -40), anchor="start")
    if unit == "top":
        b += dim(X(x0) - 10, Y(y1), X(x0) - 10, Y(y0), "24", off=(-6, 4), anchor="end")
        b += label(X(FRONT) + 8, Y(-12) + 4, "centred left-right")
    else:
        b += dim(X(x0) - 10, Y(y0), X(x0) - 10, Y(y1), "8", off=(-6, 4), anchor="end")
        b += label(X(FRONT) + 8, Y(yc) - 10, "robot's left side (your right when facing it)")
    return b


def page(unit):
    if unit == "top":
        title = "Laser on top of the head (as in the video)"
        notes = ["Lens end forward, flat 32 × 24 mm face down, Grove socket to the back.",
                 "The top slopes down a little towards the front: if the beam points too low, put a thin",
                 "shim under the front end. The mounting helper and calibration take care of the rest."]
    else:
        title = "Laser on the side of the head"
        notes = ["Flat 32 × 24 mm face against the head, lens end forward, Grove socket to the back.",
                 "Centre line at the height of the eye centres. Either side works; set which in the app.",
                 "The mounting helper and calibration take care of the last millimetres."]
    w, h = 780, 960
    body = label(20, 62, "SIDE VIEW (robot looks to the right)", INK, weight="700")
    body += side_view(270, 420, unit)
    body += label(20, 520, "TOP VIEW", INK, weight="700")
    body += top_view(300, 700, unit)
    for i, n in enumerate(notes):
        body += label(20, 880 + 18 * i, n, INK)
    body += label(20, 942, "Dimensions in mm, from Reachy Mini's 3D model. The back of the head is simplified.", MUTED)
    return svg(w, h, body, title)


for unit in ("top", "side"):
    open(f"{sys.argv[1]}/mounting-{unit}.svg", "w").write(page(unit))
