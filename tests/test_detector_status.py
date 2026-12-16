"""Verify status frames on the real diagram without contacting any nodes."""

import os
from pathlib import Path
import sys
import unittest

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'package'))

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QPolygonF
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from detector_map import DetectorMapWidget, STATUS_COLORS, STATUS_LABELS


class DetectorStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        configs = [
            dict(directory='FMF2_PLSCI', node_name='Shared', host_name='PC-1.example',
                 aliases=['FMF3_PLSCI', 'FHF1_PLSCI']),
            dict(directory='FPF4_PLSCI', node_name='Planned', host_name='pc-2',
                 aliases=['FMF1_PLSCI'], active=False),
            dict(directory='FHF1_MUSIC', node_name='Other', host_name='pc-3'),
        ]
        self.diagram = DetectorMapWidget(ROOT / 'images/SuperFRS.svg', configs)
        self.addCleanup(self.diagram.close)
        self.diagram.resize(1400, 540)
        self.diagram.show()
        self.app.processEvents()

    def frame_colors(self, image, region):
        polygon = self.diagram.element_polygon(region)
        bounds = polygon.boundingRect().toAlignedRect()
        return {image.pixelColor(x, y).name()
                for x in range(bounds.left(), bounds.right() + 1)
                for y in range(bounds.top(), bounds.bottom() + 1)
                if polygon.containsPoint(QPointF(x, y), Qt.FillRule.OddEvenFill)}

    def test_shared_pc_updates_every_alias_and_respects_inactive_nodes(self):
        self.diagram.set_node_status('pc-1', 'healthy')
        self.diagram.set_node_status('PC-2.example', 'healthy')
        for size in ((1400, 540), (800, 600)):
            self.diagram.resize(*size)
            image = self.diagram.grab().toImage().scaled(self.diagram.size())
            for region in ('FMF2_PLSCI', 'FMF3_PLSCI', 'FHF1_PLSCI'):
                self.assertIn(STATUS_COLORS['healthy'], self.frame_colors(image, region))
            for region in ('FPF4_PLSCI', 'FMF1_PLSCI'):
                self.assertIn(STATUS_COLORS['inactive'], self.frame_colors(image, region))
                self.assertIn('inactive', self.diagram._node_tooltip(region))
            self.assertNotIn(STATUS_COLORS['healthy'], self.frame_colors(image, 'FHF1_MUSIC'))

    def test_frame_follows_all_four_rotated_edges_and_keeps_center_clear(self):
        region = 'FHF1_MUSIC'
        self.diagram.set_node_status('pc-3', 'offline')
        for width in (800, 1400):
            self.diagram.resize(width, 600)
            image = self.diagram.grab().toImage().scaled(self.diagram.size())
            polygon = self.diagram.element_polygon(region)
            for i in range(4):
                middle = (polygon[i] + polygon[(i + 1) % 4]) * 0.5
                # Antialiasing can blend the exact midpoint of a slanted edge.
                colors = {image.pixelColor(int(middle.x()) + dx, int(middle.y()) + dy).name()
                          for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
                self.assertIn(STATUS_COLORS['offline'], colors)
            center = polygon.boundingRect().center().toPoint()
            self.assertNotEqual(image.pixelColor(center).name(), STATUS_COLORS['offline'])

    def test_status_border_is_two_pixels_wide_even_on_hover(self):
        region = 'FHF1_MUSIC'
        self.diagram.set_node_status('pc-3', 'healthy')
        # An aligned edge lets us measure the stroke without subpixel rounding.
        polygon = QPolygonF([QPointF(30, 30), QPointF(90, 30), QPointF(90, 90), QPointF(30, 90)])
        self.diagram.hotspots = {region: self.diagram._svg_transform().inverted()[0].map(polygon)}
        for self.diagram.hovered_id in (None, region):
            image = self.diagram.grab().toImage().scaled(self.diagram.size())
            pixels = [x for x in range(25, 36) if image.pixelColor(x, 60).name() == STATUS_COLORS['healthy']]
            self.assertEqual(pixels, [29, 30])

    def test_status_changes_update_hovered_alias_without_pointer_motion(self):
        region = 'FHF1_PLSCI'
        point = self.diagram.element_polygon(region).boundingRect().center().toPoint()
        QTest.mouseMove(self.diagram, point)
        for state in ('checking', 'unavailable', 'offline', 'healthy'):
            self.diagram.set_node_status('Pc-1.example', state, f'Detail for {state}')
            self.assertIn(STATUS_LABELS[state], self.diagram.toolTip())
            self.assertIn(f'Detail for {state}', self.diagram.toolTip())
            self.assertIn('PC-1.example', self.diagram.toolTip())
            image = self.diagram.grab().toImage().scaled(self.diagram.size())
            self.assertIn(STATUS_COLORS[state], self.frame_colors(image, region))
