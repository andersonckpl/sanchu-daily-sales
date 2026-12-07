"""Build the requested Coimbatore sales image from verified Runo-free billing exports."""
from collections import defaultdict
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from PIL import Image

import coimbatore_sales_pilot as pilot
import daily_sales_dashboard as dashboard
import daily_sales_rules as rules
import gofrugal_download as gf
import service_self_check
import vetbuddy_download as vb
from cloud_master_config import decrypt_bundle
from daily_sales_image import render

REPORT_DAY = date(2026, 12, 6)
CURRENT_TARGET = 2_800_000
PREVIOUS_TARGET = 3_000_000


def main():
    target = Path(os.environ['RUNNER_TEMP']) / f'Coimbatore Daily Sales {REPORT_DAY}.png'
    with TemporaryDirectory(prefix='coimbatore-preview-') as tmp:
        root = Path(tmp)
        decrypt_bundle(Path('encrypted/cloud-masters.fernet'), os.environ['SANCHU_CLOUD_MASTER_KEY'], root)
        dashboard.ROOT = root
        dashboard.MASTERS = root / 'Masters'
        item_master = rules.read_master(dashboard.MASTERS / 'item_master.csv')
        role_master = rules.roles_file(dashboard.MASTERS / 'doctor_master.csv')
        first = REPORT_DAY.replace(day=1)
        previous_end = first - timedelta(days=1)
        regular, excluded, provenance = [], [], []
        covered = set()
        original_configure = vb.configure
        for start, end in ((previous_end.replace(day=1), previous_end), (first, REPORT_DAY)):
            print(f'Checking Coimbatore trading period {start} to {end}.', flush=True)
            gf.AUTH_SUBMITTED = False
            vb.AUTH_SUBMITTED = False
            vb.configure = original_configure
            download_root = root / start.isoformat()
            rows, vow = pilot.download(download_root, start, end)
            regular.extend(rows)
            excluded.extend(vow)
            covered.update(dashboard.coverage_days(start, end))
            for source, found in [('Vetbuddy', next(vb.OUT.glob('*.xls'))),
                                  ('GoFrugal', next(gf.OUT.glob('*.csv')))]:
                provenance.append({'source': source, 'from': str(start), 'to': str(end),
                                   'downloaded_at_IST': dashboard.download_time(found, source, start, end)})
        if {row['source'] for row in regular + excluded if row['date'] == REPORT_DAY} != {'Vetbuddy', 'GoFrugal'}:
            raise ValueError('One source has no verified Coimbatore billing on 6 December.')
        for row in regular:
            if row['source'] == 'GoFrugal':
                row['category'] = item_master.get(row['item'], (None, 'Unmapped', None))[1] or 'Unmapped'
            else:
                name = row['raw_doctor']
                row['doctor'], row['role'] = role_master.get(name, (
                    name or 'Unassigned', 'Doctor' if re.match(r'^Dr[.]?\s', name, re.I)
                    else 'Staff' if name else 'Unassigned'))
        flags = []
        rules.enrich(regular, dashboard.MASTERS / 'service_master.csv', flags)
        service_self_check.resolve(regular, flags)
        retail_vow = defaultdict(list)
        for row in excluded:
            if row['source'] == 'GoFrugal':
                retail_vow[row['date'], row['bill']].append(row)
        vow = [{'date': day, 'bill': bill, 'revenue': rules.total(rows)}
               for (day, bill), rows in retail_vow.items()]
        data = dashboard.build(regular, {'Vetbuddy': covered, 'GoFrugal': covered},
                               REPORT_DAY, flags, provenance, retail_vow=vow)
        (root / 'scorecard_targets.json').write_text(json.dumps({'monthly_revenue_targets': {
            str(first)[:7]: CURRENT_TARGET, str(previous_end)[:7]: PREVIOUS_TARGET,
        }}))
        data['targets'] = dashboard.target_data(REPORT_DAY)
        data['targets'].update(dashboard.required_ads(REPORT_DAY, CURRENT_TARGET, data['mtd']['revenue']))
        data['unit_label'] = 'COIMBATORE'
        data['retail_vow_note'] = ('Coimbatore unit sales exclude VOW bills using the existing Vetbuddy '
                                   'service and GoFrugal code/phone rules.')
        render(data, target)
        with Image.open(target) as preview:
            assert preview.format == 'PNG'
            preview.verify()
        print(json.dumps({'date': str(REPORT_DAY), 'daily': data['daily'], 'mtd': data['mtd'],
                          'prior_mtd': data['aligned_previous'],
                          'target': CURRENT_TARGET, 'issues': len(data['issues'])}), flush=True)


if __name__ == '__main__':
    main()
