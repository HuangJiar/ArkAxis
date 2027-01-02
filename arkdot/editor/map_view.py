"""A projected map and the interactive 16:9 battle picture share the same coordinate space."""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from arkdot.desktop.theme import MINT, MUTED, TEXT, WARN, WELL, font


def qt_image(image):
    if image is None:
        return QImage()
    height, width = image.shape[:2]
    fmt = QImage.Format_Grayscale8 if image.ndim == 2 else QImage.Format_BGR888
    return QImage(image.data, width, height, image.strides[0], fmt).copy()


class BattleMap(QWidget):
    picked = Signal(object, bool)
    card = Signal(object, bool)

    def __init__(self, engine):
        super().__init__()
        self.engine = engine
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(340, 200)
        self.setMouseTracking(True)
        self.setAccessibleName("地图选格与底栏绑定")
        self.tiles = []
        self.stage = self.selected = self.hover = None
        self.focus_tile = self.binding = None
        self.image = QImage()
        self.matches = ()
        self.grid = True
        self.direction = "N"

    def set_picture(self, image, matches=()):
        self.image = qt_image(image)
        self.matches = tuple(matches)
        self.setToolTip("")
        self.update()

    def card_at(self, point):
        if point is None or not self.matches:
            return None
        hit = min(self.matches, key=lambda m: abs(m.point[0] - point[0]))
        return hit if abs(hit.point[0] - point[0]) < 0.038 else None

    def set_level(self, stage):
        if stage is self.stage:
            return
        self.hover = None
        self.stage = stage
        self.tiles.clear()
        if stage is not None:
            for y, row in enumerate(stage["tiles"]):
                for x, tile in enumerate(row):
                    if tile["tileKey"] == "tile_forbidden":
                        continue
                    center = self.engine.plan.project(stage, x, y, False)

                    # The data stores height in discrete platform levels. Project corners
                    # with the same camera as the actual tap center, including raised tiles.
                    def corner(dx, dy, x=x, y=y, tile=tile):
                        return self.engine.plan.camera(
                            stage,
                            x + dx - (stage["width"] - 1) / 2,
                            (stage["height"] - 1) / 2 - y - dy,
                            -0.4 * tile["heightType"],
                            False,
                        )

                    corners = [
                        corner(dx, dy)
                        for dx, dy in ((-0.479, -0.479), (0.479, -0.479), (0.479, 0.479), (-0.479, 0.479))
                    ]
                    self.tiles.append(((x, y), tile, center, corners))
        self.update()

    def select(self, tile=(), face="N", binding=None):
        self.focus_tile = tuple(tile or ())
        self.direction = face
        self.binding = binding
        self.update()

    def box(self):
        w = min(self.width(), self.height() * 16 / 9)
        h = w * 9 / 16
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def point(self, pos):
        bounds = self.box()
        return QPointF(bounds.x() + bounds.width() * pos[0], bounds.y() + bounds.height() * pos[1])

    def hit(self, position):
        box = self.box()
        if not box.contains(position):
            return None, None
        norm = ((position.x() - box.x()) / box.width(), (position.y() - box.y()) / box.height())
        if norm[1] > 0.815 and not self.image.isNull():
            return "card", [round(n, 5) for n in norm]
        candidates = []
        for key, tile, center, corners in self.tiles:
            if not tile["buildableType"]:
                continue
            polygon = QPolygonF([self.point(p) for p in corners])
            if polygon.containsPoint(position, Qt.WindingFill):
                return "tile", key
            delta = self.point(center) - position
            candidates.append((delta.x() ** 2 + delta.y() ** 2, key))
        if candidates:
            distance, key = min(candidates)
            if distance <= (box.width() * 0.043) ** 2:
                return "tile", key
        return None, None

    def mouseMoveEvent(self, event):
        kind, value = self.hit(event.position())
        card = self.card_at(value) if kind == "card" else None
        hint = f"{card.label}    ·    右键新增部署" if card else ""
        if hint != self.toolTip():
            self.setToolTip(hint)
        hover = value if kind == "tile" else None
        self.setCursor(Qt.CrossCursor if kind else Qt.ArrowCursor)
        if hover != self.hover:
            self.hover = hover
            self.update()

    def leaveEvent(self, event):
        self.hover = None
        self.update()

    def mousePressEvent(self, event):
        if event.button() not in (Qt.LeftButton, Qt.RightButton):
            return
        kind, value = self.hit(event.position())
        if kind:
            signal = self.card if kind == "card" else self.picked
            signal.emit(value, event.button() == Qt.RightButton)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(self.rect()), 9, 9)
            p.setClipPath(clip)
            p.fillRect(self.rect(), QColor(WELL))
            box = self.box()
            picture = not self.image.isNull()
            if picture:
                p.drawImage(box, self.image)
            else:
                # A sparse reference grid makes the board legible without a screenshot.
                p.setPen(QPen(QColor("#222831"), 1, Qt.SolidLine, Qt.RoundCap))
                for x in range(int(box.x()) + 8, int(box.right()), 16):
                    for y in range(int(box.y()) + 8, int(box.bottom()), 16):
                        p.drawPoint(x, y)
            if not self.stage:
                p.setFont(font(13))
                p.setPen(QColor(MUTED))
                p.drawText(box, Qt.AlignCenter, "请在轴设置中选择关卡")
                return
            p.setClipRect(box, Qt.IntersectClip)
            for key, tile, center, corners in self.tiles:
                poly = QPolygonF([self.point(pt) for pt in corners])
                focus, over = key == self.focus_tile, key == self.hover
                if not picture:
                    if tile["heightType"]:
                        p.setPen(Qt.NoPen)
                        p.setBrush(QColor("#252C35"))
                        p.drawPolygon(poly.translated(0, 5))
                    fill = "#445160" if tile["heightType"] else "#252E38"
                    border = "#566371" if tile["heightType"] else "#343E49"
                    if tile["isEnd"] or tile["isStart"]:
                        fill, border = ("#263F58", "#7DAFDF") if tile["isEnd"] else ("#472D35", "#DB7F8A")
                    p.setBrush(QColor(fill))
                    p.setPen(QPen(QColor(border), 1))
                    p.drawPolygon(poly)
                    if tile["isEnd"] or tile["isStart"]:
                        p.save()
                        p.translate(self.point(center))
                        p.setPen(QPen(QColor(border), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                        direction = -1 if tile["isStart"] else 1
                        p.drawPolyline(
                            QPolygonF(
                                [
                                    QPointF(-direction * 4, -6),
                                    QPointF(direction * 3, 0),
                                    QPointF(-direction * 4, 6),
                                ]
                            )
                        )
                        p.restore()
                if focus or over:
                    p.setBrush(QColor(124, 228, 202, 55 if focus else 30))
                    p.setPen(QPen(QColor(MINT if focus else TEXT), 1.8))
                    p.drawPolygon(poly)
                if self.grid and tile["buildableType"] and not focus:
                    pt = self.point(center)
                    p.setFont(font(11 if box.width() < 670 else 12, True, True))
                    rect = QRectF(pt.x() - 14, pt.y() - 8, 28, 16)
                    if picture:
                        p.setPen(Qt.NoPen)
                        p.setBrush(QColor(14, 20, 26, 180))
                        p.drawRoundedRect(rect, 4, 4)
                    p.setPen(QColor(TEXT if picture or over else "#BDCAD6"))
                    p.drawText(rect, Qt.AlignCenter, f"{key[0]},{key[1]}")
            if self.focus_tile:
                try:
                    focus = self.point(self.engine.plan.project(self.stage, *self.focus_tile, False))
                except (ValueError, TypeError):
                    return
                p.save()
                p.translate(focus)
                r = min(14, max(9, box.width() * 0.0185))
                p.setPen(QPen(QColor("#112B26"), 2))
                p.setBrush(QColor(MINT))
                p.drawEllipse(QPointF(0, 0), r, r)
                if self.direction in ("R", "L", "U", "D"):
                    p.rotate({"U": -90, "D": 90, "L": 180, "R": 0}[self.direction])
                    p.setBrush(Qt.NoBrush)
                    p.setPen(QPen(QColor("#163D35"), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                    p.drawLine(-5, 0, 5, 0)
                    p.drawPolyline(QPolygonF([QPointF(1, -4), QPointF(5, 0), QPointF(1, 4)]))
                else:
                    p.setBrush(QColor("#163D35"))
                    p.drawEllipse(QPointF(0, 0), 3, 3)
                p.restore()
            if picture and self.matches:
                p.setFont(font(11, True))
                for i, hit in enumerate(self.matches):
                    loc = self.point(hit.point)
                    distances = [0.091]
                    if i:
                        distances.append(hit.point[0] - self.matches[i - 1].point[0])
                    if i + 1 < len(self.matches):
                        distances.append(self.matches[i + 1].point[0] - hit.point[0])
                    w = min(100, max(18, box.width() * min(distances) - 2))
                    rect = QRectF(
                        max(box.left(), min(box.right() - w, loc.x() - w / 2)), box.bottom() - 19, w, 18
                    )
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(14, 19, 24, 221))
                    p.drawRoundedRect(rect, 3, 3)
                    p.setPen(QColor(MINT if hit.name else WARN))
                    text = p.fontMetrics().elidedText(hit.name or "待确认", Qt.ElideRight, int(w - 2))
                    p.drawText(rect, Qt.AlignCenter, text)
            if self.binding and picture:
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor(MINT), 2))
                pt = self.point(self.binding)
                r = box.width() * 0.03
                p.drawRoundedRect(QRectF(pt.x() - r, pt.y() - r, 2 * r, 2 * r), 5, 5)


class CardStrip(QWidget):
    clicked = Signal(object)

    def __init__(self):
        super().__init__()
        self.picture = QImage()
        self.boxes = []
        self.setFixedHeight(85)
        self.setCursor(Qt.CrossCursor)

    def show_band(self, image, boxes=()):
        self.picture = qt_image(image[round(image.shape[0] * 0.80) :]) if image is not None else QImage()
        self.boxes = list(boxes)
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            if self.picture.isNull():
                p.fillRect(self.rect(), QColor(WELL))
                p.setPen(QColor(MUTED))
                p.drawText(self.rect(), Qt.AlignCenter, "读取游戏或打开截图后，点击底栏头像")
                return
            p.drawImage(self.rect(), self.picture)
            for x, color in self.boxes:
                p.setPen(QPen(QColor(color), 2))
                w = self.width() * 0.062
                p.drawRoundedRect(
                    QRectF(self.width() * x - w / 2, self.height() * 0.16, w, self.height() * 0.8), 3, 3
                )

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not self.picture.isNull():
            x = event.position().x() / self.width()
            y = 0.8 + event.position().y() / self.height() * 0.2
            self.clicked.emit([round(x, 5), round(y, 5)])
