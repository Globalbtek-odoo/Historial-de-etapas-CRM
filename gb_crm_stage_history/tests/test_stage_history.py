from datetime import datetime
from unittest import TestCase

from ..utils.crm_stage_history import build_stage_history, render_stage_history


class TestStageHistory(TestCase):
    def test_order_returns_and_unknown_first_date(self):
        d1, d2 = datetime(2026, 1, 1), datetime(2026, 1, 2)
        changes = [
            {'date': d2, 'message_id': 2, 'tracking_id': 2, 'old_stage': 'B', 'new_stage': 'A'},
            {'date': d1, 'message_id': 1, 'tracking_id': 1, 'old_stage': 'A', 'new_stage': 'B'},
        ]
        self.assertEqual(build_stage_history(changes), [(None, 'A'), (d1, 'B'), (d2, 'A')])

    def test_same_timestamp_sort(self):
        d = datetime(2026, 1, 1)
        changes = [
            {'date': d, 'message_id': 12, 'tracking_id': 2, 'old_stage': 'B', 'new_stage': 'C'},
            {'date': d, 'message_id': 11, 'tracking_id': 1, 'old_stage': 'A', 'new_stage': 'B'},
        ]
        self.assertEqual(build_stage_history(changes), [(None, 'A'), (d, 'B'), (d, 'C')])

    def test_empty(self):
        self.assertEqual(build_stage_history([]), [])

    def test_escape(self):
        html = render_stage_history([(None, '<script>')], format_date=str,
            date_label='Fecha', stage_label='Etapa', unknown_date='Sin fecha', empty_message='Sin datos')
        self.assertIn('&lt;script&gt;', html)
        self.assertNotIn('<script>', html)
        self.assertIn('Sin fecha', html)
