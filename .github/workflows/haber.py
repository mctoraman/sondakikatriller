#!/usr/bin/env python3
"""81 il için Sabah'ın il RSS yayınlarını çeker, 01.json ... 81.json yazar.
Yayın adresi (sabah.com.tr/rss-bilgi sayfasında "Yerel Haberler" başlığı altında):
    https://www.sabah.com.tr/rss/<il-adı-küçük-harf-ascii>.xml
Yalnızca standart kütüphane. Sadece başlık + bağlantı + tarih + kaynak adı saklanır
(haber metni, özet ve görsel alınmaz)."""
import html, json, os, re, sys, time, urllib.error, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

KOK   = Path(__file__).resolve().parents[2]          # depo kökü
ILLER = Path(__file__).with_name('iller.txt')        # KOD|Ad
API   = 'https://www.sabah.com.tr/rss/{slug}.xml'
KAYNAK_ADI = 'Sabah'

TOPLAM  = int(os.getenv('TOPLAM', '20'))             # JSON'da tutulan en çok haber
SAKLA   = int(os.getenv('SAKLA_SAAT', '72'))         # eski haberler kaç saat saklansın
BEKLEME = float(os.getenv('BEKLEME', '1.5'))         # istekler arası saniye (sunucuyu yormamak için)
ZAMAN_ASIMI = int(os.getenv('ZAMAN_ASIMI', '20'))    # tek istek için en çok saniye
ART_ARDA_HATA = int(os.getenv('ART_ARDA_HATA', '5')) # bu kadar il üst üste hata verirse durur

_TR = str.maketrans('çğıöşüâîû', 'cgiosuaiu')

def slug(ad):
    """İstanbul -> istanbul, Iğdır -> igdir, Şanlıurfa -> sanliurfa, Hakkâri -> hakkari"""
    return ad.replace('I', 'ı').replace('İ', 'i').lower().translate(_TR)

def simdi():
    return datetime.now(timezone.utc)

def iso(d):
    return d.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')

def iso_coz(s):
    try:
        d = datetime.fromisoformat(str(s).replace('Z', '+00:00'))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None

def tarih_coz(s):
    """RFC 822 ('Thu, 10 Dec 2026 12:15:00 +0300') ya da ISO 8601; çözülemezse None."""
    s = (s or '').strip()
    if not s:
        return None
    try:
        d = parsedate_to_datetime(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return iso_coz(s)

def iller_oku():
    sonuc = []
    for satir in ILLER.read_text(encoding='utf-8').splitlines():
        satir = satir.strip()
        if not satir or satir.startswith('#'):
            continue
        p = [x.strip() for x in satir.split('|')] + ['', '']
        kod, ad = p[0], p[1]
        if not re.fullmatch(r'(0[1-9]|[1-7][0-9]|8[01])', kod) or not ad:
            print('Geçersiz satır atlandı:', satir, file=sys.stderr)
            continue
        sonuc.append((kod, ad))
    return sonuc

def rss_coz(ham):
    """RSS baytlarını [{'baslik','url','dt'}] listesine çevirir (dt yoksa None)."""
    kok = ET.fromstring(ham)
    sonuc = []
    for it in kok.iter('item'):
        baslik = re.sub(r'\s+', ' ', html.unescape(it.findtext('title') or '')).strip()[:220]
        url = (it.findtext('link') or '').strip()
        if not baslik or not re.match(r'https?://', url, re.I):
            continue
        sonuc.append({'baslik': baslik, 'url': url, 'dt': tarih_coz(it.findtext('pubDate'))})
    return sonuc

def getir(ad):
    """Başarılıysa öğe listesi, başarısızsa None. Süreyi günlüğe yazar."""
    url = API.format(slug=slug(ad))
    for deneme in range(2):
        t0 = time.time()
        ham = b''
        try:
            req = urllib.request.Request(url, headers={
                'User-Agent': 'Mozilla/5.0 (compatible; sondakikatriller/1.0; +https://github.com/mctoraman/sondakikatriller)',
                'Accept': 'application/rss+xml, application/xml;q=0.9, */*;q=0.5'})
            with urllib.request.urlopen(req, timeout=ZAMAN_ASIMI) as r:
                ham = r.read(5_000_000)
            a = rss_coz(ham)
            print(f'  tamam ({time.time() - t0:.1f} sn, {len(a)} öğe)')
            return a
        except urllib.error.HTTPError as h:
            print(f'  HTTP {h.code} ({time.time() - t0:.1f} sn)')
            time.sleep(20 if h.code in (429, 503) else 3)
        except ET.ParseError:
            print(f'  RSS değil: {ham[:120]!r}')
            time.sleep(3)
        except (urllib.error.URLError, OSError) as x:
            print(f'  {type(x).__name__}: {x} ({time.time() - t0:.1f} sn)')
            time.sleep(3)
    return None

def birlestir(yeni, dosya):
    """Yeni haberleri önceki dosyadaki yeterince yeni Sabah haberleriyle birleştirir."""
    eski = []
    try:
        eski = json.loads(dosya.read_text(encoding='utf-8')).get('haberler', [])
    except (OSError, ValueError, AttributeError):
        pass
    # yalnızca bu kaynağın eski kayıtları korunur (önceki denemelerden kalanlar atılır)
    eski = [x for x in eski if isinstance(x, dict) and x.get('url') and x.get('baslik')
            and x.get('alan') == KAYNAK_ADI]
    eski_tarih = {x['url']: x.get('tarih') for x in eski}
    sinir = simdi() - timedelta(hours=SAKLA)
    adaylar = []
    for m in yeni:
        # RSS'te tarih yoksa: daha önce görüldüğü tarih, o da yoksa şimdi
        t = iso(m['dt']) if m['dt'] else (eski_tarih.get(m['url']) or iso(simdi()))
        adaylar.append({'baslik': m['baslik'], 'url': m['url'], 'alan': KAYNAK_ADI, 'tarih': t})
    kayit, urller = [], set()
    for h in adaylar + eski:
        t = iso_coz(h.get('tarih'))
        if h['url'] in urller or t is None or t < sinir:
            continue
        urller.add(h['url'])
        kayit.append(h)
    kayit.sort(key=lambda h: h['tarih'], reverse=True)
    return kayit[:TOPLAM]

def yaz(dosya, veri):
    gecici = dosya.with_suffix('.tmp')
    gecici.write_text(json.dumps(veri, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    gecici.replace(dosya)

def main():
    iller = iller_oku()
    basarisiz = arda = 0
    for i, (kod, ad) in enumerate(iller):
        if i:
            time.sleep(BEKLEME)
        print(f'[{kod}] {ad}', end='')
        m = getir(ad)
        if m is None:
            basarisiz += 1
            arda += 1
            print(f'[{kod}] {ad}: hata, eski dosya korundu', file=sys.stderr)
            if arda >= ART_ARDA_HATA:
                print('Üst üste çok hata: kaynak engelliyor olabilir, duruldu.', file=sys.stderr)
                break
            continue
        arda = 0
        dosya = KOK / f'{kod}.json'
        haberler = birlestir(m, dosya)
        yaz(dosya, {'il': kod, 'ad': ad, 'kaynak': KAYNAK_ADI, 'guncelleme': iso(simdi()), 'haberler': haberler})
        print(f'  -> {len(m)} ham, {len(haberler)} kayıt')
    print(f'Bitti. Başarısız: {basarisiz}/{len(iller)}')
    if iller and basarisiz > len(iller) // 2:
        sys.exit(1)

if __name__ == '__main__':
    main()
