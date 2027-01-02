"""Scale the fixed-size ArkAxis cooldown OCR without stretching portraits horizontally."""


def install(cooldown):
    if getattr(cooldown, "_scaled_cards", False):
        return
    from arkdot.operators.cards import image_scale

    native_timers = cooldown.timers
    native_appearance = cooldown.appearance

    def views(image, scale):
        h, w = image.shape[:2]
        width, height = round(w * scale), round(h * scale)
        # Two overlapping bottom-aligned crops cover cards at both edges. Keep
        # the public (decimal position, tenths) format on the 1920-wide axis.
        for x in (w - width, 0):
            yield image[h - height :, x : x + width], x * 1920 / w, width / w

    def timers(image):
        scale = image_scale(image)
        if scale == 1:
            return native_timers(image)
        found = []
        conflicts = set()
        for band, origin, ratio in views(image, scale):
            for dot, value in native_timers(band):
                middle = cooldown.center(dot, value)
                if middle < 53 or middle > 1867:
                    continue
                cx = round(origin + middle * ratio)
                near = next(((a, b) for a, b in found if abs(a - cx) < 7), None)
                if near:
                    if near[1] != value:
                        conflicts.add(near)
                else:
                    found.append((cx, value))
        return sorted(
            (cx + (10 if value >= 100 else 0), value) for cx, value in found if (cx, value) not in conflicts
        )

    def appearance(image, dot, value):
        scale = image_scale(image)
        if scale == 1:
            return native_appearance(image, dot, value)
        cx = cooldown.center(dot, value)
        for band, origin, ratio in views(image, scale):
            middle = round((cx - origin) / ratio)
            if 62 <= middle <= 1858:
                return native_appearance(band, middle + dot - cx, value)
        return None

    cooldown.timers = timers
    cooldown.appearance = appearance
    cooldown._scaled_cards = True
