# SOXLBUSDT kısa vadeli tahmin — backtest raporu

Oluşturma: 2026-12-05T01:53 UTC · Veri: 2026-07-08 → 2026-12-03T23:59 · **Dokunulmamış test: 2026-11-20 → 2026-12-03** (20,160 dakika) · Geliştirme: 193,564 dakika, 5 walk-forward katmanı

Model seçimi yalnızca walk-forward sonuçlarıyla yapıldı; test dönemi seçimde kullanılmadı. Aşağıdaki **test** sayıları yayınlanan JSON modelin (tarayıcıda çalışanın) aynısına aittir.

![yön AUC](direction_auc.png)


## Varyant: TAM (spot + SOXLUSDT vadeli + BTC)

### Yön (yukarı / yatay / aşağı)

| Ufuk | Model | Test log-loss | Referans log-loss (fiyat değişmez) | Momentum log-loss | Yön AUC | Sinyal oranı | Sinyalde yön isabeti | WF AUC | Sinyal gösterilir mi |
|---|---|---|---|---|---|---|---|---|---|
| 1 dk | LightGBM | 1.0111 | 1.0703 | 1.0546 | 0.594 | %22 | %57.0 | 0.641 | evet |
| 5 dk | LightGBM | 1.0407 | 1.0666 | 1.0649 | 0.532 | %22 | %52.1 | 0.575 | evet |
| 10 dk | LightGBM | 1.0454 | 1.0679 | 1.0667 | 0.525 | %19 | %53.5 | 0.557 | evet |
| 20 dk | LightGBM | 1.0539 | 1.0644 | 1.0638 | 0.514 | %7 | %48.2 | 0.533 | **hayır → SİNYAL YOK** |

Yön AUC 0,50 = yazı-tura. 'Sinyalde yön isabeti': model yukarı/aşağı dediğinde fiyatın gerçekten o yöne gitme oranı.

### Seans bazında yön (test, yayınlanan model)

| Ufuk | AÇIK | PRE | AFTER | GECE | HAFTASONU/TATİL |
|---|---|---|---|---|---|
| 1 dk | AUC 0.561, isabet %53 (n=3,330) | AUC 0.579, isabet %57 (n=2,970) | AUC 0.593, isabet %62 (n=2,160) | AUC 0.584, isabet %59 (n=3,840) | AUC 0.622, isabet %58 (n=7,860) |
| 5 dk | AUC 0.515, isabet %52 (n=3,330) | AUC 0.531, isabet %53 (n=2,970) | AUC 0.499, isabet %53 (n=2,160) | AUC 0.530, isabet %51 (n=3,840) | AUC 0.556, isabet %52 (n=7,860) |
| 10 dk | AUC 0.506, isabet %55 (n=3,330) | AUC 0.517, isabet %52 (n=2,970) | AUC 0.462, isabet %49 (n=2,160) | AUC 0.543, isabet %54 (n=3,840) | AUC 0.546, isabet %53 (n=7,860) |
| 20 dk | AUC 0.513, isabet %48 (n=3,330) | AUC 0.488, isabet %47 (n=2,970) | AUC 0.454, isabet %38 (n=2,160) | AUC 0.532, isabet %49 (n=3,840) | AUC 0.540, isabet %49 (n=7,860) |

### Fiyat aralığı (quantile regresyon, %10–%90 = hedef kapsama %80)

| Ufuk | Hedef | Model | Kapsama (test) | Pinball model / referans | Ortalama genişlik (bps) | Ufuk sonu hata model / 'değişmez' (bps) |
|---|---|---|---|---|---|---|
| 1 dk | ufuk sonu fiyat | LightGBM | %80.9 | 6.51 / 6.81 | 65 | 20.0 / 20.2 |
| 1 dk | en yüksek | LightGBM | %79.8 | 4.35 / 4.83 | 43 | – |
| 1 dk | en düşük | LightGBM | %81.6 | 4.09 / 4.62 | 41 | – |
| 5 dk | ufuk sonu fiyat | LightGBM | %79.9 | 14.83 / 15.35 | 144 | 45.8 / 45.8 |
| 5 dk | en yüksek | LightGBM | %79.2 | 9.35 / 10.10 | 92 | – |
| 5 dk | en düşük | LightGBM | %81.5 | 9.00 / 9.91 | 91 | – |
| 10 dk | ufuk sonu fiyat | LightGBM | %80.2 | 21.20 / 21.91 | 209 | 65.1 / 65.1 |
| 10 dk | en yüksek | LightGBM | %79.4 | 13.35 / 14.29 | 132 | – |
| 10 dk | en düşük | LightGBM | %80.4 | 12.92 / 14.13 | 130 | – |
| 20 dk | ufuk sonu fiyat | LightGBM | %80.2 | 30.07 / 31.06 | 294 | 92.1 / 91.9 |
| 20 dk | en yüksek | LightGBM | %79.3 | 19.00 / 20.21 | 186 | – |
| 20 dk | en düşük | LightGBM | %78.7 | 18.63 / 20.31 | 184 | – |

Seans bazında ufuk sonu aralık kapsaması (test):

- 1 dk: AÇIK %80.5, PRE %80.1, AFTER %81.1, GECE %80.8, HAFTASONU/TATİL %81.5
- 5 dk: AÇIK %80.7, PRE %78.9, AFTER %81.6, GECE %78.8, HAFTASONU/TATİL %80.0
- 10 dk: AÇIK %81.9, PRE %78.9, AFTER %81.9, GECE %80.4, HAFTASONU/TATİL %79.5
- 20 dk: AÇIK %84.4, PRE %78.4, AFTER %81.0, GECE %78.5, HAFTASONU/TATİL %79.7

### Kırılım (son 30 dk bandının dışına çıkış) ve 'önce hangi seviye'

| Ufuk | Log-loss model / referans | Yukarı kırılım precision / recall (eşik 0,5) | Aşağı precision / recall | Herhangi kırılım AP / taban oran | Önce-dokunma log-loss model / referans |
|---|---|---|---|---|---|
| 1 dk | 0.299 / 0.563 | %65.4 / %46.2 | %69.6 / %49.3 | 0.631 / %16.5 | 0.872 / 0.997 |
| 5 dk | 0.627 / 0.962 | %70.8 / %44.9 | %73.6 / %49.8 | 0.714 / %41.0 | 0.935 / 1.037 |
| 10 dk | 0.762 / 1.079 | %70.5 / %54.3 | %70.7 / %60.1 | 0.787 / %57.1 | 0.964 / 1.041 |
| 20 dk | 0.810 / 1.085 | %73.0 / %57.5 | %72.6 / %62.8 | 0.878 / %74.3 | 0.971 / 1.046 |

![kalibrasyon](calibration_full.png)

Yön olasılıkları ECE (beklenen kalibrasyon hatası, test): 1 dk ↑1.3/↓0.7 puan, 5 dk ↑1.7/↓1.2 puan, 10 dk ↑2.1/↓0.8 puan, 20 dk ↑1.8/↓1.0 puan

### Basit işlem simülasyonu (sadece alım, spot)

Karar dakika kapanışında; giriş 1 dakika gecikmeyle sonraki barın açılışında; yarım spread 2 bps + kayma 2 bps her yönde; eşik geliştirme döneminde seçildi, testte değiştirilmedi.

| Ufuk | Senaryo | Eşik | İşlem | Net getiri (test) | Maks. düşüş | Momentum referansı | Her dakika al | Al-tut |
|---|---|---|---|---|---|---|---|---|
| 1 dk | komisyon %0,1 | 0.5 | 19 | -4.79% | 4.79% | -100.0% | -100.0% | +7.3% |
| 1 dk | komisyon %0 (maker) | 0.5 | 19 | -1.10% | 1.10% | -90.2% | -100.0% | +7.3% |
| 5 dk | komisyon %0,1 | 0.5 | 3 | -2.84% | 2.84% | -98.5% | -100.0% | +7.3% |
| 5 dk | komisyon %0 (maker) | 0.5 | 3 | -2.26% | 2.26% | -64.6% | -93.2% | +7.3% |
| 10 dk | komisyon %0,1 | 0.5 | 0 | +0.00% | 0.00% | -95.8% | -99.3% | +7.3% |
| 10 dk | komisyon %0 (maker) | 0.4 | 5 | -1.43% | 1.55% | -59.8% | -74.5% | +7.3% |
| 20 dk | komisyon %0,1 | 0.3 | 7 | +5.58% | 3.02% | -88.7% | -94.2% | +7.3% |
| 20 dk | komisyon %0 (maker) | 0.3 | 7 | +7.07% | 2.82% | -51.1% | -60.4% | +7.3% |

## Varyant: SADECE SPOT (vadeli erişilemezse)

### Yön (yukarı / yatay / aşağı)

| Ufuk | Model | Test log-loss | Referans log-loss (fiyat değişmez) | Momentum log-loss | Yön AUC | Sinyal oranı | Sinyalde yön isabeti | WF AUC | Sinyal gösterilir mi |
|---|---|---|---|---|---|---|---|---|---|
| 1 dk | LightGBM | 1.0294 | 1.0703 | 1.0546 | 0.508 | %17 | %51.1 | 0.510 | **hayır → SİNYAL YOK** |
| 5 dk | LightGBM | 1.0478 | 1.0666 | 1.0649 | 0.510 | %20 | %51.8 | 0.513 | **hayır → SİNYAL YOK** |
| 10 dk | LightGBM | 1.0518 | 1.0679 | 1.0667 | 0.505 | %12 | %51.1 | 0.512 | **hayır → SİNYAL YOK** |
| 20 dk | LightGBM | 1.0553 | 1.0644 | 1.0638 | 0.498 | %10 | %51.5 | 0.513 | **hayır → SİNYAL YOK** |

Yön AUC 0,50 = yazı-tura. 'Sinyalde yön isabeti': model yukarı/aşağı dediğinde fiyatın gerçekten o yöne gitme oranı.

### Seans bazında yön (test, yayınlanan model)

| Ufuk | AÇIK | PRE | AFTER | GECE | HAFTASONU/TATİL |
|---|---|---|---|---|---|
| 1 dk | AUC 0.515, isabet %53 (n=3,330) | AUC 0.497, isabet %50 (n=2,970) | AUC 0.508, isabet %46 (n=2,160) | AUC 0.496, isabet %51 (n=3,840) | AUC 0.519, isabet %51 (n=7,860) |
| 5 dk | AUC 0.534, isabet %55 (n=3,330) | AUC 0.511, isabet %51 (n=2,970) | AUC 0.477, isabet %57 (n=2,160) | AUC 0.500, isabet %48 (n=3,840) | AUC 0.515, isabet %52 (n=7,860) |
| 10 dk | AUC 0.498, isabet %54 (n=3,330) | AUC 0.509, isabet %48 (n=2,970) | AUC 0.473, isabet %52 (n=2,160) | AUC 0.514, isabet %53 (n=3,840) | AUC 0.517, isabet %49 (n=7,860) |
| 20 dk | AUC 0.513, isabet %48 (n=3,330) | AUC 0.487, isabet %51 (n=2,970) | AUC 0.449, isabet %55 (n=2,160) | AUC 0.525, isabet %53 (n=3,840) | AUC 0.521, isabet %54 (n=7,860) |

### Fiyat aralığı (quantile regresyon, %10–%90 = hedef kapsama %80)

| Ufuk | Hedef | Model | Kapsama (test) | Pinball model / referans | Ortalama genişlik (bps) | Ufuk sonu hata model / 'değişmez' (bps) |
|---|---|---|---|---|---|---|
| 1 dk | ufuk sonu fiyat | LightGBM | %80.4 | 6.56 / 6.81 | 65 | 20.2 / 20.2 |
| 1 dk | en yüksek | LightGBM | %80.4 | 4.45 / 4.83 | 44 | – |
| 1 dk | en düşük | LightGBM | %81.1 | 4.20 / 4.62 | 43 | – |
| 5 dk | ufuk sonu fiyat | LightGBM | %80.0 | 14.84 / 15.35 | 145 | 45.8 / 45.8 |
| 5 dk | en yüksek | LightGBM | %80.2 | 9.40 / 10.10 | 93 | – |
| 5 dk | en düşük | LightGBM | %80.3 | 9.04 / 9.91 | 91 | – |
| 10 dk | ufuk sonu fiyat | LightGBM | %79.9 | 21.22 / 21.91 | 207 | 65.2 / 65.1 |
| 10 dk | en yüksek | LightGBM | %79.6 | 13.38 / 14.29 | 131 | – |
| 10 dk | en düşük | LightGBM | %79.3 | 12.95 / 14.13 | 129 | – |
| 20 dk | ufuk sonu fiyat | LightGBM | %80.3 | 30.03 / 31.06 | 295 | 92.0 / 91.9 |
| 20 dk | en yüksek | LightGBM | %79.4 | 19.08 / 20.21 | 185 | – |
| 20 dk | en düşük | LightGBM | %78.4 | 18.61 / 20.31 | 188 | – |

Seans bazında ufuk sonu aralık kapsaması (test):

- 1 dk: AÇIK %79.7, PRE %80.0, AFTER %79.3, GECE %80.4, HAFTASONU/TATİL %81.3
- 5 dk: AÇIK %80.9, PRE %79.4, AFTER %81.3, GECE %79.6, HAFTASONU/TATİL %79.7
- 10 dk: AÇIK %80.6, PRE %78.8, AFTER %83.1, GECE %80.5, HAFTASONU/TATİL %78.9
- 20 dk: AÇIK %83.9, PRE %77.8, AFTER %81.6, GECE %79.4, HAFTASONU/TATİL %79.8

### Kırılım (son 30 dk bandının dışına çıkış) ve 'önce hangi seviye'

| Ufuk | Log-loss model / referans | Yukarı kırılım precision / recall (eşik 0,5) | Aşağı precision / recall | Herhangi kırılım AP / taban oran | Önce-dokunma log-loss model / referans |
|---|---|---|---|---|---|
| 1 dk | 0.306 / 0.563 | %64.6 / %40.7 | %68.8 / %46.1 | 0.609 / %16.5 | 0.890 / 0.997 |
| 5 dk | 0.629 / 0.962 | %68.8 / %47.3 | %71.1 / %52.9 | 0.707 / %41.0 | 0.939 / 1.037 |
| 10 dk | 0.765 / 1.079 | %70.7 / %51.9 | %69.6 / %61.2 | 0.784 / %57.1 | 0.963 / 1.041 |
| 20 dk | 0.815 / 1.085 | %72.5 / %57.2 | %70.4 / %65.5 | 0.875 / %74.3 | 0.973 / 1.046 |

![kalibrasyon](calibration_spot.png)

Yön olasılıkları ECE (beklenen kalibrasyon hatası, test): 1 dk ↑0.8/↓0.9 puan, 5 dk ↑1.6/↓0.8 puan, 10 dk ↑2.3/↓1.1 puan, 20 dk ↑3.0/↓0.5 puan

### Basit işlem simülasyonu (sadece alım, spot)

Karar dakika kapanışında; giriş 1 dakika gecikmeyle sonraki barın açılışında; yarım spread 2 bps + kayma 2 bps her yönde; eşik geliştirme döneminde seçildi, testte değiştirilmedi.

| Ufuk | Senaryo | Eşik | İşlem | Net getiri (test) | Maks. düşüş | Momentum referansı | Her dakika al | Al-tut |
|---|---|---|---|---|---|---|---|---|
| 1 dk | komisyon %0,1 | 0.3 | 0 | +0.00% | 0.00% | -100.0% | -100.0% | +7.3% |
| 1 dk | komisyon %0 (maker) | 0.3 | 0 | +0.00% | 0.00% | -90.2% | -100.0% | +7.3% |
| 5 dk | komisyon %0,1 | 0.2 | 8 | -0.09% | 6.19% | -98.5% | -100.0% | +7.3% |
| 5 dk | komisyon %0 (maker) | 0.2 | 8 | +1.53% | 5.05% | -64.6% | -93.2% | +7.3% |
| 10 dk | komisyon %0,1 | 0.2 | 4 | -4.14% | 4.14% | -95.8% | -99.3% | +7.3% |
| 10 dk | komisyon %0 (maker) | 0.2 | 4 | -3.37% | 3.46% | -59.8% | -74.5% | +7.3% |
| 20 dk | komisyon %0,1 | 0.25 | 26 | -0.59% | 10.62% | -88.7% | -94.2% | +7.3% |
| 20 dk | komisyon %0 (maker) | 0.25 | 26 | +4.72% | 7.15% | -51.1% | -60.4% | +7.3% |

## Dürüst değerlendirme

- **full / 1 dk yön:** referansı geçiyor — test AUC 0.594, log-loss 1.0111 vs 1.0703.
- **full / 5 dk yön:** referansı geçiyor — test AUC 0.532, log-loss 1.0407 vs 1.0666.
- **full / 10 dk yön:** referansı geçiyor — test AUC 0.525, log-loss 1.0454 vs 1.0679.
- **full / 20 dk yön:** **referansı GEÇEMİYOR** (yön sinyali gösterilmez) — test AUC 0.514, log-loss 1.0539 vs 1.0644.
- **spot / 1 dk yön:** **referansı GEÇEMİYOR** (yön sinyali gösterilmez) — test AUC 0.508, log-loss 1.0294 vs 1.0703.
- **spot / 5 dk yön:** **referansı GEÇEMİYOR** (yön sinyali gösterilmez) — test AUC 0.510, log-loss 1.0478 vs 1.0666.
- **spot / 10 dk yön:** **referansı GEÇEMİYOR** (yön sinyali gösterilmez) — test AUC 0.505, log-loss 1.0518 vs 1.0679.
- **spot / 20 dk yön:** **referansı GEÇEMİYOR** (yön sinyali gösterilmez) — test AUC 0.498, log-loss 1.0553 vs 1.0644.
- **İşlem:** %0,1 komisyon + spread + kayma sonrası hem geliştirme hem testte en az 30 işlemle kârlı olan bir ufuk/varyant YOK. Tahmin avantajı maliyetleri karşılamıyor; panel bir işlem sistemi olarak değil, olasılık bilgisi olarak kullanılmalıdır.
- Aralık, kırılım ve 'önce hangi seviye' modelleri tüm ufuklarda referansları geçiyor; bu kazanımın büyük kısmı volatilite rejimini (hareket olacak mı) tahmin etmekten geliyor, yönden değil.
- Emir defteri özellikleri modele girmiyor (Binance geçmiş spot defteri yayınlamıyor). Toplayıcı ile birkaç hafta veri birikince eklenebilir.