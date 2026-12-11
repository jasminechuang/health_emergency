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
（選用）醫院評鑑：到 https://data.gov.tw/dataset/6271 下載「衛生福利部評鑑合格之醫院名單」CSV，
       同樣放進 data-src/。程式會自動辨識（欄位含「醫院評鑑評鑑結果」），並比對到醫院卡片上，
       顯示「醫院評鑑合格」「教學醫院」與效期；只比對醫院（醫學中心、區域醫院、地區醫院），診所沒有此資料。
（選用）看診時段：到 https://data.gov.tw/dataset/39291 下載「全民健康保險特約院所固定服務時段」CSV，
       同樣放進 data-src/（CSV 或 JSON 皆可）。程式會自動辨識（欄位含「看診星期」），把每家院所
       「週一到週日 × 上午／下午／晚上」的開診情形與院所備註存進卡片資料。此為院所自行登載，只有時段（上午／下午／晚上），沒有確切鐘點。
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


def read_json_rows(path):
    import json
    for enc in ('utf-8-sig', 'utf-8', 'cp950'):
        try:
            with open(path, encoding=enc) as f:
                data = json.load(f)
            break
        except (UnicodeDecodeError, UnicodeError):
            continue
    else:
        raise ValueError('無法讀取 JSON：' + path)
    if isinstance(data, dict):
        data = next((v for v in data.values() if isinstance(v, list)), [])
    rows = []
    for item in data:
        if isinstance(item, dict):
            rows.append({norm_key(k): ('' if v is None else str(v)).strip() for k, v in item.items()})
    return rows


def read_rows(path):
    if path.lower().endswith('.json'):
        return read_json_rows(path)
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
    """支援西元（2024-01-31、20240131）與民國（113/1/31、1130131）格式；無法判讀回傳 None。"""
    v = (v or '').strip()
    if not v or set(v) <= {'0'}:
        return None
    try:
        if re.fullmatch(r'\d{8}', v):
            return datetime.date(int(v[:4]), int(v[4:6]), int(v[6:8]))
        if re.fullmatch(r'\d{6,7}', v):
            return datetime.date(int(v[:-4]) + 1911, int(v[-4:-2]), int(v[-2:]))
        m = re.match(r'^(\d{2,4})[-/.](\d{1,2})[-/.](\d{1,2})', v)
        if m:
            y = int(m.group(1))
            return datetime.date(y if len(m.group(1)) == 4 else y + 1911, int(m.group(2)), int(m.group(3)))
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


def norm_name(v):
    v = re.sub(r'[\s（）()\-－─_、,，.．]', '', (v or ''))
    return v.replace('台', '臺')


def digits(v):
    return re.sub(r'\D', '', v or '')


def parse_until(row):
    """回傳醫院評鑑效期的結束日（ISO 字串）或 None。"""
    end = first(row, '醫院評鑑合格效期訖日(民國年月日)', '醫院評鑑合格效期訖日', '醫院評鑑效期訖日')
    if not end:
        rng = first(row, '醫院評鑑效期', '醫院評鑑合格效期')
        m = re.search(r'[-~－～至]\s*(\d{2,3})[/.\-](\d{1,2})[/.\-](\d{1,2})\s*$', rng or '')
        if m:
            try:
                return datetime.date(int(m.group(1)) + 1911, int(m.group(2)), int(m.group(3))).isoformat()
            except ValueError:
                return None
        return None
    d = parse_date(end)
    return d.isoformat() if d else None


def is_accreditation(rows):
    if not rows:
        return False
    return any('醫院評鑑' in k and '結果' in k for k in rows[0].keys())


def is_hours(rows):
    return bool(rows) and '看診星期' in rows[0]


def detect_open_char(hours_rows, type_by_code):
    """官方說明：N=開診、Y=休診（與直覺相反）。這裡用醫院「週一到週五上午」多數情況為開診來自動校正。"""
    cnt = {'N': 0, 'Y': 0}
    for code, wk in hours_rows:
        if type_by_code.get(code) in (0, 1, 2):
            for ch in wk[:5]:
                if ch in cnt:
                    cnt[ch] += 1
    if cnt['N'] == 0 and cnt['Y'] == 0:
        return 'N', cnt, False
    guess = 'N' if cnt['N'] >= cnt['Y'] else 'Y'
    return guess, cnt, guess != 'N'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', default='data-src')
    ap.add_argument('--out', default='data/medical')
    ap.add_argument('--with-pharmacy', action='store_true')
    a = ap.parse_args()

    files = sorted(glob.glob(os.path.join(a.src, '*.csv')) + glob.glob(os.path.join(a.src, '*.json')))
    if not files:
        sys.exit('在 %s 找不到任何 .csv 或 .json 檔，請先下載健保特約醫事機構的資料。' % a.src)

    today = datetime.date.today()
    seen, by_city = set(), {}
    stats = {'讀入': 0, '已歇業排除': 0, '非醫院診所排除': 0, '重複排除': 0, '日期無法判讀': 0}
    acc_rows = []
    hours_rows_raw = []
    code_map = {}
    for path in files:
        rows = read_rows(path)
        if is_hours(rows):
            print('讀取 %s：%d 筆（固定看診時段）' % (os.path.basename(path), len(rows)))
            hours_rows_raw.extend(rows)
            continue
        if is_accreditation(rows):
            print('讀取 %s：%d 筆（醫院評鑑名單）' % (os.path.basename(path), len(rows)))
            acc_rows.extend(rows)
            continue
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
            owner = first(r, '權屬別名稱')[:8]
            rec = [name, t, district, addr, clean_phone(r), dept, owner]
            by_city.setdefault(city, []).append(rec)
            code_map[code] = rec

    # ---- 醫院評鑑比對 ----
    acc_stats = {'評鑑名單筆數': len(acc_rows), '已過期略過': 0, '以代碼比對': 0, '以電話比對': 0, '以名稱比對': 0, '未能比對': 0}
    unmatched = []
    if acc_rows:
        hospitals = [rec for recs in by_city.values() for rec in recs if rec[1] in (0, 1, 2)]
        by_phone, by_name = {}, {}
        for rec in hospitals:
            d = digits(rec[4])
            if len(d) >= 7:
                by_phone.setdefault(d[-8:], []).append(rec)
            by_name.setdefault(norm_name(rec[0]), []).append(rec)
        today_iso = today.isoformat()
        for r in acc_rows:
            result = first(r, '醫院評鑑評鑑結果', '醫院評鑑結果')
            level = '優等' if '優等' in result else ('合格' if '合格' in result else '')
            if not level:
                continue
            until = parse_until(r)
            if until and until < today_iso:
                acc_stats['已過期略過'] += 1
                continue
            teach_txt = first(r, '教學醫院評鑑結果', '教學醫院評鑑評鑑結果')
            teaching = 1 if (teach_txt and '非教學' not in teach_txt and '教學' in teach_txt) else 0
            name = first(r, '醫院名稱', '機構名稱')
            city_acc = norm_key(first(r, '所在縣市')).replace('台', '臺')
            code = first(r, '醫療機構代碼', '醫事機構代碼')
            target, how = None, ''
            if code and code in code_map and code_map[code][1] in (0, 1, 2):
                target, how = code_map[code], '以代碼比對'
            if target is None:
                ph = digits(first(r, '醫院電話', '機構電話', '電話'))
                cands = by_phone.get(ph[-8:], []) if len(ph) >= 7 else []
                if len(cands) == 1:
                    target, how = cands[0], '以電話比對'
            if target is None:
                n = norm_name(name)
                cands = by_name.get(n, [])
                if not cands and len(n) >= 6:
                    cands = [rec for k, v in by_name.items() if (n in k or k in n) and len(k) >= 6 for rec in v
                             if not city_acc or rec[3].startswith(city_acc)]
                if len(cands) == 1:
                    target, how = cands[0], '以名稱比對'
            if target is None:
                acc_stats['未能比對'] += 1
                unmatched.append(name)
                continue
            acc_stats[how] += 1
            while len(target) < 7:
                target.append('')
            target[7:] = [[level, until or '', teaching]]

    # ---- 固定看診時段 ----
    hours_stats = {}
    if hours_rows_raw:
        latest = {}
        for r in hours_rows_raw:
            code = first(r, '醫事機構代碼', '醫事機構代號')
            wk = re.sub(r'\s', '', first(r, '看診星期')).upper()
            status = first(r, '開業狀況')
            if not code or len(wk) < 21 or (status and status not in ('0', '')):
                continue
            year = first(r, '看診年度')
            note = first(r, '看診備註')
            if note in ('-', '－', '無', 'None'):
                note = ''
            if code not in latest or year >= latest[code][0]:
                latest[code] = (year, wk[:21], note[:80])
        type_by_code = {c: rec[1] for c, rec in code_map.items()}
        open_char, cnt, flipped = detect_open_char([(c, v[1]) for c, v in latest.items()], type_by_code)
        n_note = 0
        n_ok = 0
        for code, (year, wk, note) in latest.items():
            rec = code_map.get(code)
            if rec is None:
                continue
            bits = ''.join('1' if ch == open_char else '0' for ch in wk)
            while len(rec) < 8:
                rec.append('')
            rec[8:] = [bits]
            if note:
                rec.append(note)
                n_note += 1
            n_ok += 1
        hours_stats = {'時段資料筆數': len(latest), '成功比對到院所': n_ok, '無法比對': len(latest) - n_ok,
                       '含院所備註': n_note, '開診代號判定': open_char + ('（與官方說明相反，請確認）' if flipped else '（與官方說明相同）'),
                       '醫院週一至五上午 N/Y 次數': '%d / %d' % (cnt['N'], cnt['Y'])}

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
    if acc_rows:
        print('\n醫院評鑑比對：')
        for k, v in acc_stats.items():
            print('  %s：%d' % (k, v))
        if unmatched:
            print('  未能比對的醫院（前 15 筆）：' + '、'.join(unmatched[:15]))
    if hours_stats:
        print('\n固定看診時段比對：')
        for k, v in hours_stats.items():
            print('  %s：%s' % (k, v))
    for c, v in ordered.items():
        print('  %s：%d 家' % (c, v['count']))
    if '其他' in ordered:
        print('注意：有 %d 筆地址無法判斷縣市，已歸入「其他」，請檢查 CSV 欄位。' % ordered['其他']['count'])


if __name__ == '__main__':
    main()
