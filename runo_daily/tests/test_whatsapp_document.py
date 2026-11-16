from datetime import date, datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from runo_daily import whatsapp_document as d
from runo_daily.mac_download import save, deliver_if_enabled
from runo_daily.tests import test_mac_download as fixtures


class DocumentDeliveryChecks(unittest.TestCase):
    def test_requires_download_checksum_before_selecting_workbook(self):
        day = date(2026, 11, 13)
        _, files, meta = fixtures.MacDownloadChecks().payload(day)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaises(RuntimeError):
                d.workbook(root, day)
            save(root, day, files, meta, 1)
            path, digest = d.workbook(root, day)
            self.assertEqual(path.suffix, '.xlsx')
            self.assertEqual(digest, meta['files'][path.name]['sha256'])
            path.write_bytes(b'changed')
            with self.assertRaises(RuntimeError):
                d.workbook(root, day)

    def test_pending_must_wait_for_sent(self):
        pending = {'id': 'new', 'receipt': 'pending'}
        sent = {'id': 'new', 'receipt': 'sent'}
        with patch.object(d.time, 'monotonic', side_effect=[0, 0, 1]), \
                patch.object(d, 'checked_header'), patch.object(d, 'message_rows', side_effect=[[pending], [sent]]):
            self.assertEqual(d.wait_document(Mock(), 'report.xlsx', set(), 'Sample'), (sent, True))

    def test_failed_or_pending_is_never_success(self):
        for receipt, times in [('failed', [0, 0]), ('pending', [0, 0, 181])]:
            row = {'id': 'new', 'receipt': receipt}
            with patch.object(d.time, 'monotonic', side_effect=times), \
                    patch.object(d, 'checked_header'), patch.object(d, 'message_rows', return_value=[row]):
                self.assertEqual(d.wait_document(Mock(), 'report.xlsx', set(), 'Sample'), (row, False))

    def test_old_or_ambiguous_messages_do_not_confirm(self):
        self.assertIsNone(d.new_document([{'id': 'old'}], {'old'}))
        self.assertIsNone(d.new_document([{'id': 'one'}, {'id': 'two'}], set()))

    def test_prior_attempt_blocks_before_opening_browser(self):
        moment = datetime(2026, 11, 16, 9, tzinfo=d.IST)
        day = date(2026, 11, 15)
        config = {'phone': '919000000001', 'name': 'Sample'}
        with patch.object(d, 'datetime') as clock, patch.object(d, 'workbook', return_value=(Path('/report.xlsx'), 'digest')), \
                patch.object(d, 'read', return_value={str(day) + ':' + config['phone']: {'status': 'outcome_uncertain'}}):
            clock.now.return_value = moment
            self.assertFalse(d.send(day, config))

    def test_backlog_or_unconfigured_recipient_never_sends(self):
        with patch.object(d, 'datetime') as clock, patch.object(d, 'workbook') as workbook:
            clock.now.return_value = datetime(2026, 11, 16, 9, tzinfo=d.IST)
            with self.assertRaises(RuntimeError):
                d.send(date(2026, 11, 13), {})
            workbook.assert_not_called()
        with patch.object(d, 'read', return_value={}), patch.object(d, 'send') as send:
            d.send_if_configured(date(2026, 11, 15))
            send.assert_not_called()

    def test_download_only_and_explicit_date_do_not_send(self):
        day = date(2026, 11, 15)
        with patch.object(d, 'send_if_configured') as send:
            deliver_if_enabled(day, manual=True)
            deliver_if_enabled(day, download_only=True)
            send.assert_not_called()
            deliver_if_enabled(day)
            send.assert_called_once_with(day)

    def test_visual_send_rejects_moved_arrow_or_lost_preview(self):
        page = Mock()
        size = {'width': 1000, 'height': 700}
        with patch.object(d, 'visual_arrow', side_effect=[(size, (950, 650)), (size, (960, 650))]), \
                patch.object(d, 'document_preview_visible', return_value=True):
            action = d.VisualDocumentSend(page, 'report.xlsx')
            with self.assertRaises(RuntimeError):
                action.click()
        page.mouse.click.assert_not_called()
        with patch.object(d, 'visual_arrow', return_value=(size, (950, 650))), \
                patch.object(d, 'document_preview_visible', return_value=False):
            action = d.VisualDocumentSend(page, 'report.xlsx')
            with self.assertRaises(RuntimeError):
                action.click()
        page.mouse.click.assert_not_called()

    def test_stable_verified_visual_arrow_is_clicked_once(self):
        page = Mock()
        with patch.object(d, 'visual_arrow', return_value=({'width': 1000, 'height': 700}, (950, 650))), \
                patch.object(d, 'document_preview_visible', return_value=True):
            action = d.VisualDocumentSend(page, 'report.xlsx')
            page.mouse.click.assert_not_called()
            action.click()
            page.mouse.click.assert_called_once_with(950, 650)


if __name__ == '__main__':
    unittest.main()
