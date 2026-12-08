"""Collection color tokens shared by the workspace and publication renderers."""
import re

HEX = re.compile(r"#[0-9a-fA-F]{6}")
WHITE = "#ffffff"


def color(value, fallback):
    return value if isinstance(value, str) and HEX.fullmatch(value) else fallback


def rgb(value):
    return tuple(int(value[index:index + 2], 16) for index in (1, 3, 5))


def blend(base, tint, amount):
    return "#" + "".join(f"{round(a + (b - a) * amount):02x}" for a, b in zip(rgb(base), rgb(tint)))


def luminance(value):
    red, green, blue = (channel / 255 for channel in rgb(value))
    def linear(channel):
        return channel / 12.92 if channel <= .04045 else ((channel + .055) / 1.055) ** 2.4
    return .2126 * linear(red) + .7152 * linear(green) + .0722 * linear(blue)


def contrast(first, second):
    low, high = sorted((luminance(first), luminance(second)))
    return (high + .05) / (low + .05)


def foreground(background):
    return max((WHITE, "#000000"), key=lambda ink: contrast(ink, background))


def readable(preferred, background, ratio=4.5):
    ink = foreground(background)
    return next((sample for step in range(11)
                 if contrast(sample := blend(preferred, ink, step / 10), background) >= ratio), ink)


def surface_tokens(primary, background, surface):
    dark = foreground(background) == WHITE
    against = (max if dark else min)((background, surface), key=luminance)
    ink = readable(blend(foreground(against), primary, .14), against)
    action = readable(primary, against, 3)
    tint = blend(surface, primary, .15 if dark else .07)
    return {
        "workspace-accent": primary,
        "accent": readable(primary, against),
        "accent-action": action,
        "accent-on": foreground(action),
        "focus": readable(primary, against, 3.6),
        "workspace-background": background,
        "ui-scheme": "dark" if dark else "light",
        "danger-text": "#ffb4aa" if dark else "#942d29",
        "surface": surface,
        "ink": ink,
        "muted": readable(blend(ink, surface, .35), against),
        "line": blend(surface, ink, .19),
        "control-edge": readable(blend(surface, ink, .48), surface, 3),
        "tint": tint,
        "raised": blend(surface, ink, .05),
        "table-fill": blend(surface, primary, .11),
    }


def css(values):
    return ";".join(f"--{key}:{value}" for key, value in values.items())


def workspace_palette(workspace, branding=None):
    brand = color((branding or {}).get("color"), "#16564c")
    primary = color(workspace.get("accent"), brand)
    background = color(workspace.get("background"), "#f5f7f6")
    surface = WHITE
    if foreground(background) == WHITE:
        raised = blend(background, WHITE, .075)
        surface = raised if contrast(WHITE, raised) >= 4.5 else blend(background, "#000000", .055)
    navigation = color(workspace.get("navigation"), blend(primary, "#101010", .45))
    return css({**surface_tokens(primary, background, surface),
                "workspace-navigation": navigation, "nav-ink": foreground(navigation),
                "nav-focus": readable(primary, navigation, 3.6)})


def paper_palette(branding):
    brand = color(branding.get("color"), "#245450")
    tokens = surface_tokens(brand, WHITE, WHITE)
    return {**tokens, "brand": tokens["accent"], "quote": blend(WHITE, brand, .085),
            "code-fill": blend(WHITE, brand, .045)}
