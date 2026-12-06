"""Merkezi ayarlar. Sembol değiştirmek için SYMBOL ve FUT_SYMBOL'ü değiştirin
veya komut satırında --symbol / --fut-symbol verin."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("QUANT_DATA_DIR", ROOT / "data"))
ARTIFACT_DIR = Path(os.environ.get("QUANT_ARTIFACT_DIR", ROOT / "artifacts"))

ARCHIVE_BASE = "https://data.binance.vision/data"
REST_BASE = "https://data-api.binance.vision/api/v3"

HORIZONS = (1, 5, 10, 20)          # dakika
MAX_H = max(HORIZONS)
BAND_WINDOW = 30                   # yatay bant: son 30 dakikanın en yüksek/en düşüğü
BIG_TRADE_USD = 5000.0             # "büyük işlem" eşiği (USDT)


@dataclass
class Cfg:
    symbol: str = "SOXLBUSDT"
    fut_symbol: str | None = "SOXLUSDT"      # yoksa None
    ref_symbol: str = "BTCUSDT"
    tick: float = 0.01
    test_days: int = 14                       # hiç dokunulmayan son dönem
    cal_days: int = 10                        # kalibrasyon dönemi (testten hemen önce)
    wf_fold_days: int = 14                    # walk-forward katman uzunluğu
    fee_taker: float = 0.001                  # %0.1 komisyon (her yön)
    half_spread_bps: float = 2.0              # yarım spread varsayımı
    slippage_bps: float = 2.0
    latency_bars: int = 1                     # sinyalden sonra 1 dakika gecikme ile giriş
    horizons: tuple = HORIZONS
    extra: dict = field(default_factory=dict)

    @property
    def data_dir(self) -> Path:
        return DATA_DIR / self.symbol
