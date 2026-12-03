"""Operating window for the GoFrugal month-end workflow and Mac sync."""
from datetime import datetime, time
import os
import sys
from zoneinfo import ZoneInfo

IST = ZoneInfo('Asia/Kolkata')
DAYS = (2, 3, 4, 5)
OPENS = time(11)
CLOSES = time(13)


def active(now):
    return now.day in DAYS and OPENS <= now.time() < CLOSES


def remaining_seconds(now):
    cutoff = datetime.combine(now.date(), CLOSES, tzinfo=IST)
    return (cutoff - now).total_seconds()


def main():
    now = datetime.now(IST)
    if now.day not in DAYS:
        sys.exit('Run on the 2nd through the 5th IST.')
    args = sys.argv[1:]
    event = os.environ.get('GITHUB_EVENT_NAME')
    recovery = os.environ.get('CLOSING_STOCK_RECOVERY_DATE', '')
    if recovery and (event != 'workflow_dispatch' or recovery != str(now.date())):
        sys.exit('The GoFrugal catch-up date must match today in IST.')
    if event == 'schedule' or recovery:
        seconds = int(remaining_seconds(now))
        if seconds < 1 or (event == 'schedule' and not active(now)):
            sys.exit('Scheduled GoFrugal exports run between 11:00 and 13:00 IST.')
        if args:
            args = ['timeout', '--kill-after=5s', f'{seconds}s', *args]
    if args:
        os.execvp(args[0], args)


if __name__ == '__main__':
    main()
