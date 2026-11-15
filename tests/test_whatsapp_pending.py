import unittest
from unittest.mock import Mock, patch
import daily_delivery as d


class TransmissionChecks(unittest.TestCase):
    def test_pending_does_not_end_wait_before_sent(self):
        pending = {'id': 'new', 'receipt': 'pending'}
        sent = {'id': 'new', 'receipt': 'sent'}
        page = Mock()
        with patch.object(d.time, 'monotonic', side_effect=[0, 0, 1]), \
                patch.object(d, 'ensure_header'), \
                patch.object(d, 'outgoing', side_effect=[[pending], [sent]]) as outgoing:
            self.assertEqual(d.wait_transmitted_image(page, {'old'}, 'dated caption', 'recipient'), (sent, True))
            self.assertEqual(outgoing.call_count, 2)
            outgoing.assert_called_with(page, 'dated caption')

    def test_pending_timeout_is_unconfirmed(self):
        pending = {'id': 'new', 'receipt': 'pending'}
        with patch.object(d.time, 'monotonic', side_effect=[0, 0, 181]), \
                patch.object(d, 'ensure_header'), patch.object(d, 'outgoing', return_value=[pending]):
            self.assertEqual(d.wait_transmitted_image(Mock(), set(), 'caption', 'recipient'), (pending, False))

    def test_old_image_cannot_confirm_new_send(self):
        with patch.object(d.time, 'monotonic', side_effect=[0, 0, 181]), \
                patch.object(d, 'ensure_header'), patch.object(d, 'outgoing', return_value=[{'id': 'old', 'receipt': 'read'}]):
            self.assertEqual(d.wait_transmitted_image(Mock(), {'old'}, 'caption', 'recipient'), (None, False))


if __name__ == '__main__':
    unittest.main()
