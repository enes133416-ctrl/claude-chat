# SOXLB/USDT kısa vadeli tahmin paneli (sadece analiz)

Binance spot **SOXLB/USDT** sayfasında çalışan bir Tampermonkey paneli ve onu besleyen, her gün kendini yeniden eğiten bir model.

- 1, 5, 10 ve 20 dakika için: yukarı / yatay / aşağı olasılığı, beklenen en düşük–en yüksek ve ufuk sonu fiyat aralığı, yatay bant, kırılım kutusu, "önce hangi seviyeye değer" olasılığı ve güven skoru.
- **Emir göndermez, API anahtarı istemez, hesabınıza erişmez.** Yalnızca herkese açık piyasa verisini okur.
- Avantaj yoksa, veri eskiyse veya bağlantı koptuysa **"SİNYAL YOK"** yazar; tahmin uydurmaz.
- Yatırım tavsiyesi değildir.

## Sonuçlar (dürüst özet)

Tam rapor: [docs/rapor/report.md](docs/rapor/report.md). Test dönemi (2026-11-20 → 2026-12-03, 20.160 dakika) model geliştirilirken **hiç kullanılmadı**.

| Ne | Sonuç |
|---|---|
| Yön, vadeli verisiyle | 1 dk: gerçek avantaj (test AUC 0,594; sinyal verdiği dakikalarda %57 isabet). 5 dk ve 10 dk: küçük avantaj (0,532 / 0,525). **20 dk: avantaj yok → panelde SİNYAL YOK.** |
| Yön, sadece spot (vadeli verisi alınamazsa) | **Avantaj yok** (AUC ≈ 0,51) → yön için SİNYAL YOK. |
| Fiyat aralığı (%10–%90) | Tüm ufuklarda kapsama %78–82 (hedef %80); referanstan biraz daha dar ve isabetli. |
| Kırılım ve "önce hangi seviye" | Tüm ufuklarda referansı açıkça geçiyor (çoğunlukla "hareket olacak mı" bilgisinden). |
| İşlem simülasyonu | %0,1 komisyon + spread + kayma sonrası **kârlı olduğu kanıtlanan bir strateji yok.** |

En güçlü bilgi kaynağı SOXLUSDT vadeli ile spot arasındaki fiyat farkı: spot dakikalık hacmi ~$1.350, vadeli ~$500.000; spot fiyat vadeliyi takip ediyor.

![yön AUC](docs/rapor/direction_auc.png)

## Kurulum — sizin yapmanız gerekenler

1. **Bu çalışmayı ana dala (main) alın.** GitHub'da bu dal için açılan Pull Request'te "Merge" düğmesine basın. (Günlük otomatik eğitim ve eklentinin otomatik güncellemesi ana dalda çalışır.)
2. **Tampermonkey'i kurun:** Chrome Web Mağazası'nda "Tampermonkey" aratıp "Chrome'a ekle". Chrome'da *Uzantılar → Tampermonkey → Ayrıntılar* bölümünde **"Kullanıcı komut dosyalarına izin ver"** anahtarını açın (yeni Chrome sürümlerinde gerekli).
3. **Eklentiyi kurun:** şu bağlantıyı açıp "Yükle"ye basın:
   https://raw.githubusercontent.com/enes133416-ctrl/claude-chat/main/userscript/soxlb-predictor.user.js
4. Binance'te SOXLB/USDT sayfasını açın. Panel sağ üstte belirir. İlk açılışta Tampermonkey "bir web sitesine bağlanma izni" sorarsa **"Her zaman izin ver"** deyin.

İsteğe bağlı — **emir defteri toplayıcı** (geçmiş emir defteri indirilemediği için bugünden itibaren kaydeder):

5. GitHub sayfasında *Code → Download ZIP*, ZIP'i açın, `collector` klasöründeki **`start_collector.bat`** dosyasına çift tıklayın. İlk seferde gerekli paketleri kurar (bilgisayarda Python 3 yoksa kurulum bağlantısını gösterir). Pencere açık kaldıkça kaydeder, bağlantı koparsa kendisi yeniden bağlanır. Veriler `collector\data\SOXLBUSDT\` klasörüne gider.

## Panel nasıl okunur

- **Üst satır:** veri yaşı, vadeli verisi (✓ / ✗), canlı akış durumu, model tarihi, kullanılan varyant (*tam* = vadeli ile, *sadece spot*), ABD seansı (AÇIK / PRE-MARKET / AFTER-HOURS / KAPALI / HAFTA SONU / TATİL, yaz-kış saati dahil).
- **Ufuk satırları (1/5/10/20 dk):** yön ve olasılığı, kırmızı-gri-yeşil olasılık çubuğu (aşağı/yatay/yukarı), olası en düşük–en yüksek, güven (0–100). Bir satıra tıklayınca detayı açılır: ufuk sonu fiyat (kötümser–olası–iyimser), en düşük/en yüksek, önce hangi seviyeye değme olasılığı.
- **Yatay bant:** son 30 dakikanın en düşüğü–en yükseği ve bu bantta kalma olasılığı.
- **Kırılım kutusu:** olasılık, yön, tetik fiyatı, zaman penceresi (ör. 4–15 dk), hedef 1 / hedef 2, sahte kırılım olasılığı, geçersiz kılan seviye.
- **Emir defteri:** alış/satış, spread, ±%0,5 ve ±%1 dengesizlik, büyük emir duvarları, son 10 sn eklenen ve (tahmini) iptal edilen likidite. Bu bilgiler şimdilik modele girmez.
- **Mini grafik:** son 90 dakika, bant, tetik, hedefler ve tahmin konisi. (Binance'in kendi grafiği çizime izin vermediği için seviyeler panel içindeki grafikte gösterilir.)
- **Canlı karne:** son 100 tahminde yön isabeti (yalnız sinyal verilenler), aralık kapsama ve ortalama hata. Her tahmin tarih-saatiyle tarayıcıda saklanır, süresi dolunca gerçekleşenle karşılaştırılır.
- **Uyarılar:** kırılım olasılığı eşiği (varsayılan %60) aşılınca veya fiyat tetiği geçince sesli + masaüstü bildirimi (10 dk'da bir en fazla).
- **⚙ Ayarlar:** sembol, vadeli sembol, model adresi, uyarı eşiği, ses/bildirim, WebSocket. Başka bir sembol için model yoksa panel "SİNYAL YOK — bu sembol için model yok" der ama emir defteri bilgisini göstermeye devam eder.

## Veri kaynakları ve erişilebilirlik

| Kaynak | Durum |
|---|---|
| SOXLBUSDT 1s / 1m mum, aggTrades | ✓ 2026-07-07'den (listeleme) bugüne; arşiv: data.binance.vision, son günler: data-api.binance.vision |
| SOXLUSDT vadeli 1m mum, OI metrikleri | ✓ arşivde var. **Canlı (fapi.binance.com) bazı ülkelerden ve GitHub sunucularından HTTP 451 ile engelli.** Türkiye'den tarayıcınızda çalışması beklenir; çalışmazsa panel "sadece spot" varyanta geçer (yön sinyali yok). OI/funding modele alınmadı. |
| BTCUSDT | ✓ |
| SOXXBUSDT | ✗ modele alınmadı: 2026-11-25'te listelendi (~11 gün), arşivde yok. |
| Spot emir defteri geçmişi | ✗ Binance yayınlamıyor → `collector/` bugünden itibaren kaydeder. |

Veri kontrolleri (her eğitimde): zaman damgası birimi (spot arşivi mikrosaniye, vadeli milisaniye — otomatik çevrilir), eksik dakika, tekrar eden kayıt, anormal sıçrama, split adayı. İlk raporda eksik/tekrar yok, split yok, 1 anormal sıçrama (2026-11-23 13:55 UTC, +%5,7, vadelide de var → gerçek). Ayrıntı: [docs/rapor/veri_kalite_raporu.json](docs/rapor/veri_kalite_raporu.json).

## Nasıl çalışır (teknik)

```
quant/download.py   arşiv + REST indirme, 1s mum ve aggTrades -> dakika özetleri
quant/dataset.py    birleştirme + kalite kontrolü
quant/sessions.py   ABD seans takvimi (yaz/kış saati, NYSE tatilleri ve yarım günler)
quant/features.py   ~66 özellik (çoklu zaman dilimi, volatilite, VWAP, destek/direnç, hacim anomalisi,
                    emir akışı ve büyük işlem dengesizliği, vadeli baz, BTC, seans); hepsi sabit pencereli
quant/labels.py     yön, quantile, önce-dokunma (triple barrier), kırılım, sahte kırılım hedefleri
quant/models.py     referanslar (fiyat değişmez, momentum, sabit quantile), lojistik regresyon, LightGBM, izotonik kalibrasyon
quant/train.py      walk-forward (5 katman) + dokunulmamış test + model.json
quant/engine.py     JSON model motoru (userscript/core.js ile birebir aynı)
quant/report.py     rapor + grafikler
quant/publish.py    yeni model eskisinden iyiyse yayınla kapısı
userscript/         core.js (mantık) + ui.js (panel) -> soxlb-predictor.user.js
collector/          Windows emir defteri toplayıcı
tests/              sızıntı, seans, Python=JS eşdeğerlik, JS birim testleri
```

- **Geleceğe bakma testi:** t anındaki özellikler, t sonrası veri değiştirilince değişmiyor; etiketler yalnız t+1…t+h'yi kullanıyor; walk-forward katmanlarında eğitim etiketleri test başlangıcından önce bitiyor (20 dk embargo). Ayrıca son 1.446 mumla hesaplanan özellik tüm geçmişle hesaplananla aynı — yani tarayıcıdaki hesap eğitimdekiyle aynı.
- **Python = JavaScript:** gerçek veri + gerçek modelde en büyük olasılık farkı ~5e-15.
- **Model seçimi** yalnızca walk-forward sonuçlarıyla; yön sinyali ancak hem walk-forward hem testte "fiyat değişmez" referansını geçen ufuklarda gösterilir.
- **Günlük otomasyon** (`.github/workflows/retrain.yml`, her gün 09:23 UTC): veri → eğitim → test → rapor → eşdeğerlik testi → yeni model eskisinden test döneminde daha iyiyse `model-SOXLBUSDT` Release'ine yüklenir, değilse eskisi kalır. Actions canlı veri veya anlık tahmin için kullanılmaz. Büyük ham veri git'e girmez (Actions önbelleği / yerel disk).

Geliştirici komutları:

```bash
pip install -r requirements.txt
```

```bash
python -m quant.download && python -m quant.dataset && python -m quant.train && python -m quant.report
```

```bash
python -m pytest -q
```

Eklentiyi düzenledikten sonra: `python tools/build_userscript.py`.
