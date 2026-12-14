#!/usr/bin/env python3
"""Download the required reports and produce the daily Madurai dashboard."""
import argparse
import fcntl
import json
import subprocess
import sys
from datetime import date,datetime,timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parent


def chunks(start,end):
    while start<=end:
        last=min(end,start+timedelta(days=29));yield start,last;start=last+timedelta(days=1)


def run(command):
    print('RUN:', ' '.join(command),flush=True)
    subprocess.run(command,cwd=str(ROOT),check=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date',type=date.fromisoformat,help='Sales date, ISO; default yesterday in India')
    parser.add_argument('--reuse-downloads',action='store_true',help='Only rebuild from already downloaded full-range reports')
    parser.add_argument('--monthly-target',help='Monthly revenue target before GST; saves for this report month')
    args=parser.parse_args()
    yesterday=datetime.now(ZoneInfo('Asia/Kolkata')).date()-timedelta(days=1)
    day=args.date or yesterday
    if day>yesterday:parser.error('Sales date must be yesterday or earlier.')
    start=(day.replace(day=1)-timedelta(days=1)).replace(day=1)
    with (ROOT/'.daily-dashboard.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('A daily dashboard run is already active.')
        if not args.reuse_downloads:
            for name in ['download_vetbuddy.sh','download_gofrugal.sh']:
                if not (ROOT/name).exists():raise FileNotFoundError('Missing '+name+' in Daily Sales WhatsApp.')
            # Vetbuddy v6 splits its range into <=30-day exports; GoFrugal v3
            # downloads the exact full range. No --login in unattended runs.
            run(['bash','download_vetbuddy.sh','--from',str(start),'--to',str(day),'--refresh'])
            run(['bash','download_gofrugal.sh','--from',str(start),'--to',str(day),'--refresh','--include-returns'])
        vb=[]
        for a,b in chunks(start,day):
            path=ROOT/'Downloads'/'Vetbuddy'/('Vetbuddy_Madurai_'+str(a)+'_to_'+str(b)+'.xls')
            if not path.exists():raise FileNotFoundError('Missing required Vetbuddy range '+str(a)+' to '+str(b))
            vb.extend(['--vb',str(path)])
        folder=ROOT/'Downloads'/'GoFrugal'
        manifest=json.loads((folder/('GoFrugal_3123_'+str(start)+'_to_'+str(day)+'.json')).read_text(encoding='utf-8'))
        name=manifest['file_name']
        if Path(name).name!=name:raise RuntimeError('Unexpected GoFrugal CSV path.')
        gf=folder/name
        if not gf.exists():raise FileNotFoundError('Referenced GoFrugal CSV is missing.')
        target_args=['--monthly-target',args.monthly_target] if args.monthly_target is not None else []
        returns = folder / f'GoFrugal_3126_{start}_to_{day}.json'
        run([sys.executable,str(ROOT/'daily_sales_dashboard.py'),'--date',str(day),*vb,'--gf',str(gf),
             '--gofrugal-returns',str(returns),*target_args])
        info=json.loads((ROOT/'Output'/('Daily Sales Madurai '+str(day)+'.json')).read_text(encoding='utf-8'))
        print('DASHBOARD IMAGE:',ROOT/'Output'/('Daily Sales Madurai '+str(day)+'.png'))
        if not info['ready_for_delivery']:
            print('REVIEW REQUIRED: '+ '; '.join(info['issues']))
            sys.exit(2)
        print('Dashboard validated. Delivery is handled separately by the daily coordinator.')


if __name__=='__main__':main()
