"""Clickable detector regions from the SuperFRS SVG's named rectangles."""

__author__ = 'Irakli Keshelashvili'
__email__ = 'i.keshelashvili@gsi.de'

from pathlib import Path
from xml.dom import minidom

from PyQt6.QtCore import QByteArray, QEvent, QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF, QTransform
from PyQt6.QtSvgWidgets import QSvgWidget
from PyQt6.QtWidgets import QToolTip

from node_groups import DETECTOR_GROUPS, node_group
from node_aliases import node_config_lookup

SVG_NAMESPACE = 'http://www.w3.org/2000/svg'
INKSCAPE_NAMESPACE = 'http://www.inkscape.org/namespaces/inkscape'
STATUS_BORDER_WIDTH = 2
STATUS_COLORS = {'healthy': '#148449', 'unavailable': '#db8500', 'offline': '#ce303b',
                 'inactive': '#757d89', 'checking': '#2573c6'}
STATUS_LABELS = {'healthy': 'IOC healthy', 'unavailable': 'IOC unavailable',
                 'offline': 'Unreachable', 'inactive': 'Inactive', 'checking': 'Checking'}


def _host_key(host):
    return host.split('.', 1)[0].lower()


class DetectorMapWidget(QSvgWidget):
    node_clicked = pyqtSignal(str)

    def __init__(self, filename, node_configs, parent=None):
        super().__init__(parent)
        self.node_configs = node_config_lookup(node_configs)
        self._statuses = {}
        self.hovered_id = None
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips)

        with minidom.parseString(Path(filename).read_bytes()) as document:
            targets = []
            for rectangle in document.getElementsByTagNameNS(SVG_NAMESPACE, 'rect'):
                element_id = rectangle.getAttribute('id')
                detector_id = element_id
                # Inkscape's Objects panel can name a label while leaving a generated ID.
                if node_group({'directory': detector_id}) not in DETECTOR_GROUPS:
                    detector_id = rectangle.getAttributeNS(INKSCAPE_NAMESPACE, 'label').strip()
                if not element_id or node_group({'directory': detector_id}) not in DETECTOR_GROUPS:
                    continue
                targets.append((element_id, detector_id))
                # Put local transforms on a parent so Qt exposes the exact rotated
                # hit polygon, rather than an oversized axis-aligned bounding box.
                if rectangle.hasAttribute('transform'):
                    wrapper = document.createElementNS(SVG_NAMESPACE, 'g')
                    wrapper.setAttribute('transform', rectangle.getAttribute('transform'))
                    rectangle.removeAttribute('transform')
                    rectangle.parentNode.replaceChild(wrapper, rectangle)
                    wrapper.appendChild(rectangle)
            self.load(QByteArray(document.toxml(encoding='utf-8')))

        renderer = self.renderer()
        renderer.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
        self.hotspots = {
            detector_id: renderer.transformForElement(element_id).map(
                QPolygonF(renderer.boundsOnElement(element_id))
            ) for element_id, detector_id in targets if renderer.elementExists(element_id)
        }

    def _svg_transform(self):
        view_box = self.renderer().viewBoxF()
        area = QRectF(self.contentsRect())
        if view_box.isEmpty() or area.isEmpty():
            return QTransform()
        scale = min(area.width() / view_box.width(), area.height() / view_box.height())
        return QTransform(scale, 0, 0, scale,
                          area.center().x() - scale * view_box.center().x(),
                          area.center().y() - scale * view_box.center().y())

    def element_polygon(self, element_id):
        return self._svg_transform().map(self.hotspots[element_id])

    def element_at(self, position):
        for element_id in reversed(self.hotspots):
            if self.element_polygon(element_id).containsPoint(position, Qt.FillRule.OddEvenFill):
                return element_id
        return None

    def set_node_status(self, host, state, detail=''):
        if state not in STATUS_COLORS:
            raise ValueError(f'Unknown node status: {state}')
        key = _host_key(host)
        if self._statuses.get(key) == (state, detail):
            return
        self._statuses[key] = (state, detail)
        if self.hovered_id:
            self.setToolTip(self._node_tooltip(self.hovered_id))
        self.update()

    def _status(self, config):
        if not config.get('active', True):
            return 'inactive', ''
        return self._statuses.get(_host_key(config['host_name']), (None, ''))

    def _node_tooltip(self, element_id):
        if not element_id:
            return ''
        config = self.node_configs.get(element_id.upper())
        if config is None:
            return f'{element_id}\nNo MBS PC assigned'
        text = f"{config['node_name']}\nMBS PC: {config['host_name']}"
        state, detail = self._status(config)
        if state == 'inactive':
            text += '\nStatus: inactive (planned node)'
        elif state:
            text += f'\nStatus: {STATUS_LABELS[state]}'
            if detail:
                text += f'\n{detail}'
        return text

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            # Resolve the current pointer position, including shared-PC detector aliases.
            element_id = self.element_at(QPointF(event.pos()))
            text = self._node_tooltip(element_id)
            if text:
                bounds = self.element_polygon(element_id).boundingRect().toAlignedRect()
                QToolTip.showText(event.globalPos(), text, self, bounds)
                event.accept()
            else:
                QToolTip.hideText()
                event.ignore()
            return True
        return super().event(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.white)
        bounds = self._svg_transform().mapRect(self.renderer().viewBoxF())
        self.renderer().render(painter, bounds)
        if self.hovered_id is not None:
            config = self.node_configs.get(self.hovered_id.upper())
            active = config is not None and config.get('active', True)
            color = QColor('#1976d2') if active else QColor('#777777')
            # Hover shades the interior without changing the status border.
            painter.setPen(Qt.PenStyle.NoPen)
            color.setAlpha(45)
            painter.setBrush(color)
            painter.drawPolygon(self.element_polygon(self.hovered_id))

        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for element_id in self.hotspots:
            config = self.node_configs.get(element_id.upper())
            if config is None:
                continue
            state, _ = self._status(config)
            if state:
                # Widget coordinates keep the border width constant as the map scales.
                pen = QPen(QColor(STATUS_COLORS[state]), STATUS_BORDER_WIDTH)
                pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
                painter.setPen(pen)
                painter.drawPolygon(self.element_polygon(element_id))

    def mouseMoveEvent(self, event):
        element_id = self.element_at(event.position())
        if element_id != self.hovered_id:
            QToolTip.hideText()
            self.hovered_id = element_id
            config = self.node_configs.get(element_id.upper()) if element_id else None
            if config is not None and config.get('active', True):
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            elif element_id:
                self.setCursor(Qt.CursorShape.ForbiddenCursor)
            else:
                self.unsetCursor()
            self.setToolTip(self._node_tooltip(element_id))
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        QToolTip.hideText()
        self.hovered_id = None
        self.unsetCursor()
        self.setToolTip('')
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            element_id = self.element_at(event.position())
            if element_id is not None:
                self.node_clicked.emit(element_id)
                event.accept()
                return
        super().mousePressEvent(event)

    def resizeEvent(self, event):
        QToolTip.hideText()
        super().resizeEvent(event)
        self.update()
