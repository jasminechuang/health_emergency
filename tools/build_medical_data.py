#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把衛福部中央健康保險署「健保特約醫事機構」開放資料（CSV），轉成網站使用的小型 JSON（依縣市分檔）。

用法：
  1. 到 https://data.gov.tw 搜尋並下載下列資料集的 CSV，放進專案的 data-src/ 資料夾：
       健保特約醫事機構-醫學中心、-區域醫院、-地區醫院、-診所（藥局可選）
     （也可使用單一檔案「健保特約醫療院所名冊」）
  2. 在專案根目錄執行：
       python tools/build_medical_data.py
     可選參數：
       --src data-src         CSV 來源資料夾（預設 data-src）
       --out data/medical     輸出資料夾（預設 data/medical）
       --with-pharmacy        一併收錄藥局
  3. 把產生的 data/medical/ 資料夾上傳到 GitHub 並部署。

資料來源：衛生福利部中央健康保險署，政府資料開放授權條款第 1 版。
本程式只收錄「仍在營業」的機構（有終止合約或歇業日期且早於今天者會被排除）。
只使用 Python 標準函式庫。
"""
import argparse, csv, datetime, glob, json, os, re, sys

CITIES = ['臺北市', '新北市', '桃園市', '臺中市', '臺南市', '高雄市', '基隆市', '新竹市', '嘉義市',
          '新竹縣', '苗栗縣', '彰化縣', '南投縣', '雲林縣', '嘉義縣', '屏東縣', '宜蘭縣', '花蓮縣',
          '臺東縣', '澎湖縣', '金門縣', '連江縣']
TYPES = ['醫學中心', '區域醫院', '地區醫院', '西醫診所', '牙醫診所', '中醫診所', '藥局']
CITY_RE = re.compile('^(' + '|'.join(CITIES) + ')(.{1,3}?[區鄉鎮市])')


def norm_key(k):
    return re.sub(r'\s+', '', (k or '').replace('\ufeff', ''))


def read_rows(path):
    last = None
    for enc in ('utf-8-sig', 'utf-8', 'cp950', 'big5'):
        try:
            with open(path, encoding=enc, newline='') as f:
                reader = csv.DictReader(f)
                rows = []
                for r in reader:
                    rows.append({norm_key(k): (v or '').strip() for k, v in r.items() if k is not None})
                return rows
        except (UnicodeDecodeError, UnicodeError) as e:
            last = e
    raise last


def first(row, *keys):
    for k in keys:
        v = row.get(k, '')
        if v and v.lower() not in ('nan', 'null', 'none'):
            return v
    return ''


def parse_date(v):
    v = v.strip()
    if not v or set(v) <= {'0'}:
        return None
    m = re.match(r'^(\d{4})[-/.]?(\d{1,2})[-/.]?(\d{1,2})', v)
    try:
        if m:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        m = re.match(r'^(\d{2,3})(\d{2})(\d{2})$', v)       # 民國年，如 1130101
        if m:
            return datetime.date(int(m.group(1)) + 1911, int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None
    return None


def type_index(row, name, with_pharmacy):
    code = first(row, '特約類別')
    kind = first(row, '醫事機構種類')
    label = code + ' ' + kind
    if '醫學中心' in label or code == '1':
        return 0
    if '區域醫院' in label or code == '2':
        return 1
    if '地區醫院' in label or code == '3':
        return 2
    if code in ('4', '基層院所') or '診所' in label or '診所' in name:
        if '牙醫' in name or '牙科' in name or '牙醫' in kind:
            return 4
        if '中醫' in name or '中醫' in kind:
            return 5
        return 3
    if with_pharmacy and (code == '5' or '藥局' in label or '藥局' in name):
        return 6
    return None


def clean_phone(row):
    p = first(row, '電話')
    if not p:
        area = re.sub(r'\D', '', first(row, '電話區域號碼'))
        num = first(row, '電話號碼')
        p = (area + '-' + num) if area and num else num
    p = re.sub(r'[^\d#\-()（）]', '', p)
    return p


def split_addr(addr):
    addr = re.sub(r'^\d{3,6}', '', addr.strip()).replace('台', '臺').replace(' ', '')
    m = CITY_RE.match(addr)
    if m:
        return m.group(1), m.group(2), addr
    for c in CITIES:
        if addr.startswith(c):
            return c, '', addr
    return '其他', '', addr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', default='data-src')
    ap.add_argument('--out', default='data/medical')
    ap.add_argument('--with-pharmacy', action='store_true')
    a = ap.parse_args()

    files = sorted(glob.glob(os.path.join(a.src, '*.csv')))
    if not files:
        sys.exit('在 %s 找不到任何 .csv 檔，請先下載健保特約醫事機構的 CSV。' % a.src)

    today = datetime.date.today()
    seen, by_city = set(), {}
    stats = {'讀入': 0, '已歇業排除': 0, '非醫院診所排除': 0, '重複排除': 0, '日期無法判讀': 0}
    for path in files:
        rows = read_rows(path)
        print('讀取 %s：%d 筆' % (os.path.basename(path), len(rows)))
        for r in rows:
            stats['讀入'] += 1
            name = first(r, '醫事機構名稱', '機構名稱')
            if not name:
                continue
            t = type_index(r, name, a.with_pharmacy)
            if t is None:
                stats['非醫院診所排除'] += 1
                continue
            end = first(r, '終止合約或歇業日期')
            if end and not set(end) <= {'0'}:
                d = parse_date(end)
                if d is None:
                    stats['日期無法判讀'] += 1
                elif d <= today:
                    stats['已歇業排除'] += 1
                    continue
            code = first(r, '醫事機構代碼') or name
            if code in seen:
                stats['重複排除'] += 1
                continue
            seen.add(code)
            city, district, addr = split_addr(first(r, '地址', '機構地址'))
            dept = first(r, '診療科別')[:60]
            by_city.setdefault(city, []).append([name, t, district, addr, clean_phone(r), dept])

    os.makedirs(a.out, exist_ok=True)
    for old in glob.glob(os.path.join(a.out, '*.json')):
        os.remove(old)
    index = {
        'updated': today.isoformat(),
        'source': '衛生福利部中央健康保險署 健保特約醫事機構（政府資料開放授權條款第1版）',
        'types': TYPES,
        'cities': {}
    }
    total = 0
    for city, recs in by_city.items():
        recs.sort(key=lambda x: (x[1], x[2], x[0]))
        districts = sorted({r[2] for r in recs if r[2]})
        with open(os.path.join(a.out, city + '.json'), 'w', encoding='utf-8') as f:
            json.dump({'city': city, 'updated': today.isoformat(), 'records': recs}, f, ensure_ascii=False, separators=(',', ':'))
        index['cities'][city] = {'count': len(recs), 'districts': districts}
        total += len(recs)
    ordered = {c: index['cities'][c] for c in CITIES if c in index['cities']}
    if '其他' in index['cities']:
        ordered['其他'] = index['cities']['其他']
    index['cities'] = ordered
    with open(os.path.join(a.out, 'index.json'), 'w', encoding='utf-8') as f:
        json.dump(index, f, ensure_ascii=False, separators=(',', ':'))

    print('\n完成：共收錄 %d 家，輸出到 %s' % (total, a.out))
    for k, v in stats.items():
        print('  %s：%d' % (k, v))
    for c, v in ordered.items():
        print('  %s：%d 家' % (c, v['count']))
    if '其他' in ordered:
        print('注意：有 %d 筆地址無法判斷縣市，已歸入「其他」，請檢查 CSV 欄位。' % ordered['其他']['count'])


if __name__ == '__main__':
    main()
