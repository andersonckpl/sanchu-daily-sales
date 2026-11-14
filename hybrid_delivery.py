"""GitHub prepares; the existing Mac WhatsApp profile sends once after 10:10 IST."""
import argparse
from datetime import datetime, timedelta
import fcntl
import os
import subprocess
import sys
from zoneinfo import ZoneInfo

from automation_policy import START, END, HOUR, MINUTE
import github_scorecard as cloud


def due(moment):
    return START <= moment.date() <= END and (moment.hour, moment.minute) >= (HOUR, MINUTE)


def check_and_run(delivery, check_only=False):
    moment = delivery.now()
    if not due(moment):
        return 'NOT DUE: before 10:10 IST or outside the window ending 20 November 2026.'
    today = moment.date()
    key = delivery.delivery_key(today)
    if not check_only and key in delivery.load(delivery.LEDGER):
        return 'ALREADY ATTEMPTED: no further download or send today.'
    delivery.recipient()
    print('HYBRID: checking today\'s GitHub scorecard; no local report downloads.', flush=True)
    result = cloud.download(today, cloud.token_from_keychain())
    if result is None:
        return 'WAITING: today\'s validated cloud image is not ready. Next check in five minutes while awake.'
    image, summary, provenance = result
    if delivery.now().date() != today or not due(delivery.now()):
        raise RuntimeError('India date changed or delivery window ended during download.')
    if check_only:
        return 'HYBRID CHECK PASSED: cloud image validated in memory. No upload, send or ledger change.'
    if key in delivery.load(delivery.LEDGER):
        return 'ALREADY ATTEMPTED: existing send history retained.'
    day = today - timedelta(days=1)
    output = delivery.ROOT / 'Output'
    output.mkdir(exist_ok=True)
    stem = 'Daily Sales Madurai ' + str(day)
    image_path = output / (stem + '.png')
    temporary = image_path.with_suffix('.png.hybrid.tmp')
    temporary.write_bytes(image)
    temporary.chmod(0o600)
    os.replace(temporary, image_path)
    delivery.wa.write_json(output / (stem + '.json'), {
        'date': str(day), 'ready_for_delivery': True, 'issues': [],
        'source': 'validated_github_image', 'cloud_summary': summary, **provenance})
    delivery.wa.write_json(delivery.PREPARED, {
        'delivery_date': str(today), 'report_date': str(day),
        'image_sha256': summary['image_sha256'], 'prepared_at_IST': delivery.wa.stamp(), **provenance})
    delivery.send(day)
    return 'HYBRID COMPLETED: existing WhatsApp confirmation checks applied.'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check-only', action='store_true')
    args = parser.parse_args()
    if sys.platform != 'darwin':
        raise RuntimeError('Hybrid WhatsApp delivery runs on the existing Mac only.')
    if datetime.now(ZoneInfo('Asia/Kolkata')).date() > END:
        if not args.check_only:
            subprocess.run(['/bin/launchctl', 'disable', 'gui/' + str(os.getuid()) + '/com.sanchu.dailysales.run'], check=True)
        print('EXPIRED: no download or send after 20 November 2026 IST.' + (' LaunchAgent disabled.' if not args.check_only else ' Check-only; schedule unchanged.'))
        return
    import daily_delivery as delivery
    os.umask(0o077)
    delivery.PRIVATE.mkdir(exist_ok=True, mode=0o700)
    with (delivery.PRIVATE / 'daily-delivery.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('HELD: existing local delivery stage is running. No duplicate.'); return
        print(check_and_run(delivery, args.check_only), flush=True)


if __name__ == '__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        print('HYBRID HOLD: ' + type(exc).__name__ + '. Existing send history retained; no automatic resend after a send attempt.', file=sys.stderr)
        sys.exit(1)
