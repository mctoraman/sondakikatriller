#!/usr/bin/env python3
"""81 il için GDELT DOC 2.0 API'den son dakika haberlerini çeker, 01.json ... 81.json yazar.
Yalnızca standart kütüphane kullanır. GDELT kuralı: istekler arası en az ~5 sn."""
import html, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

KOK   = Path(__file__).resolve().parents[2]          # depo kökü
ILLER = Path(__file__).with_name('iller.txt')
API   = 'https://api.gdeltproject.org/api/v2/doc/doc'

ARALIK  = os.getenv('ZAMAN_ARALIGI', '24h')          # GDELT timespan
MAXKAYIT = int(os.getenv('MAX_KAYIT', '75'))         # GDELT'ten istenen en çok kayıt
TOPLAM  = int(os.getenv('TOPLAM', '20'))             # JSON'da tutulan en çok haber
SAKLA   = int(os.getenv('SAKLA_SAAT', '48'))         # eski haberler kaç saat saklansın
EN_AZ   = int(os.getenv('EN_AZ', '5'))               # başlıkta il geçen haber azsa tamamlanır
BEKLEME = float(os.getenv('BEKLEME', '6'))           # istekler arası saniye

_TR = str.maketrans('çğıöşüâîû', 'cgiosuaiu')

def katla(s):
    """Türkçe küçük harf + aksan düzleştirme (Ş->s, İ->i, I->i ...)."""
    return s.replace('I', 'ı').replace('İ', 'i').lower().translate(_TR)

def simdi():
    return datetime.now(timezone.utc)

def iso(d):
    return d.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')

def tarih_coz(s):
    try:
        return datetime.strptime(s, '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None

def iso_coz(s):
    try:
        return datetime.fromisoformat(str(s).replace('Z', '+00:00'))
    except ValueError:
        return None

def iller_oku():
    sonuc = []
    for satir in ILLER.read_text(encoding='utf-8').splitlines():
        satir = satir.strip()
        if not satir or satir.startswith('#'):
            continue
        p = [x.strip() for x in satir.split('|')] + ['', '', '', '']
        kod, ad, takma, ozel = p[0], p[1], p[2], p[3]
        if not re.fullmatch(r'(0[1-9]|[1-7][0-9]|8[01])', kod) or not ad:
            print('Geçersiz satır atlandı:', satir, file=sys.stderr)
            continue
        adlar = [ad] + [x.strip() for x in takma.split(',') if x.strip()]
        if ozel:
            sorgu = ozel
        elif len(adlar) == 1:
            sorgu = '"%s"' % ad
        else:
            sorgu = '(' + ' OR '.join('"%s"' % x for x in adlar) + ')'
        sonuc.append((kod, ad, adlar, sorgu))
    return sonuc

def getir(sorgu):
    """Başarılıysa makale listesi, başarısızsa None."""
    q = {'query': sorgu + ' sourcecountry:TU sourcelang:turkish', 'mode': 'ArtList',
         'format': 'json', 'maxrecords': str(MAXKAYIT), 'sort': 'DateDesc', 'timespan': ARALIK}
    url = API + '?' + urllib.parse.urlencode(q, quote_via=urllib.parse.quote)
    for deneme in range(3):
        try:
            req = urllib.request.Request(url, headers={
                'User-Agent': 'sondakikatriller/1.0 (+https://github.com/mctoraman/sondakikatriller)'})
            with urllib.request.urlopen(req, timeout=45) as r:
                ham = r.read().decode('utf-8', 'replace').strip()
            if not ham:
                return []
            veri = json.loads(ham)            # hata metni gelirse ValueError -> tekrar dene
            a = veri.get('articles', []) if isinstance(veri, dict) else []
            return a if isinstance(a, list) else []
        except urllib.error.HTTPError as h:
            time.sleep(40 if h.code == 429 else 10)
        except (urllib.error.URLError, OSError, ValueError):
            time.sleep(10)
    return None

def hazirla(makaleler, adlar):
    """Makaleleri temizler; başlığında il adı geçenleri öne alır."""
    desenler = [re.compile(r'(?<![a-z0-9])' + re.escape(katla(x))) for x in adlar]
    eslesen, diger, gorulen = [], [], set()
    for m in makaleler:
        if not isinstance(m, dict):
            continue
        baslik = re.sub(r'\s+', ' ', html.unescape(str(m.get('title', '')))).strip()[:220]
        url = str(m.get('url', '')).strip()
        t = tarih_coz(m.get('seendate'))
        if not baslik or t is None or not re.match(r'https?://', url, re.I):
            continue
        anahtar = katla(baslik)
        if anahtar in gorulen:
            continue
        gorulen.add(anahtar)
        h = {'baslik': baslik, 'url': url, 'alan': str(m.get('domain', ''))[:80], 'tarih': iso(t)}
        (eslesen if any(d.search(anahtar) for d in desenler) else diger).append(h)
    sonuc = eslesen
    if len(sonuc) < EN_AZ:
        sonuc = eslesen + diger[:EN_AZ - len(eslesen)]
    return sonuc

def birlestir(yeni, dosya):
    """Önceki dosyadaki yeterince yeni haberlerle birleştirir (kutu hiç boşalmasın)."""
    eski = []
    try:
        eski = json.loads(dosya.read_text(encoding='utf-8')).get('haberler', [])
    except (OSError, ValueError, AttributeError):
        pass
    sinir = simdi() - timedelta(hours=SAKLA)
    kayit, urller = [], set()
    for h in list(yeni) + [x for x in eski if isinstance(x, dict)]:
        u, t = h.get('url'), iso_coz(h.get('tarih'))
        if not u or u in urller or t is None or t < sinir:
            continue
        urller.add(u)
        kayit.append(h)
    kayit.sort(key=lambda h: h['tarih'], reverse=True)
    return kayit[:TOPLAM]

def yaz(dosya, veri):
    gecici = dosya.with_suffix('.tmp')
    gecici.write_text(json.dumps(veri, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    gecici.replace(dosya)

def main():
    iller = iller_oku()
    basarisiz = 0
    for i, (kod, ad, adlar, sorgu) in enumerate(iller):
        if i:
            time.sleep(BEKLEME)
        m = getir(sorgu)
        if m is None:
            basarisiz += 1
            print(f'[{kod}] {ad}: GDELT hatası, eski dosya korundu', file=sys.stderr)
            continue
        dosya = KOK / f'{kod}.json'
        haberler = birlestir(hazirla(m, adlar), dosya)
        yaz(dosya, {'il': kod, 'ad': ad, 'kaynak': 'GDELT', 'guncelleme': iso(simdi()), 'haberler': haberler})
        print(f'[{kod}] {ad}: {len(m)} ham, {len(haberler)} kayıt')
    print(f'Bitti. Başarısız: {basarisiz}/{len(iller)}')
    if iller and basarisiz > len(iller) // 2:
        sys.exit(1)

if __name__ == '__main__':
    main()
