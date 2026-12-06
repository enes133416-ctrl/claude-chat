import datetime as dt

import numpy as np

from quant.sessions import session_arrays, session_info


def ms(s):
    return int(dt.datetime.fromisoformat(s).replace(tzinfo=dt.timezone.utc).timestamp() * 1000)


def test_known_times():
    # 2026-12-04 Cuma, kış saati: 14:30 UTC = 09:30 ET açılış
    assert session_info(ms("2026-12-04T14:29:00"))["code"] == 1
    assert session_info(ms("2026-12-04T14:30:00"))["code"] == 2
    assert session_info(ms("2026-12-04T21:00:00"))["code"] == 3
    assert session_info(ms("2026-12-05T00:59:00"))["code"] == 3   # 19:59 ET
    assert session_info(ms("2026-12-05T01:30:00"))["code"] == 4   # Cuma 20:30 ET -> hafta sonu
    assert session_info(ms("2026-12-04T01:30:00"))["code"] == 0   # Perşembe 20:30 ET -> gece kapalı
    # yaz saati: 2026-07-07 Salı 13:30 UTC = 09:30 EDT
    assert session_info(ms("2026-07-07T13:30:00"))["code"] == 2
    assert session_info(ms("2026-07-07T13:29:00"))["code"] == 1
    # tatil (Şükran Günü) ve yarım gün
    assert session_info(ms("2026-11-26T16:00:00"))["code"] == 5
    assert session_info(ms("2026-11-27T18:30:00"))["code"] == 3   # 13:30 ET yarım gün sonrası
    assert session_info(ms("2026-11-27T17:30:00"))["code"] == 2


def test_dst_switch():
    # 2026 DST: 8 Mart 07:00 UTC başlar, 1 Kasım 06:00 UTC biter
    assert session_info(ms("2026-03-09T13:30:00"))["code"] == 2
    assert session_info(ms("2026-03-06T14:30:00"))["code"] == 2
    assert session_info(ms("2026-03-06T13:30:00"))["code"] == 1
    assert session_info(ms("2026-11-02T14:30:00"))["code"] == 2
    assert session_info(ms("2026-10-30T13:30:00"))["code"] == 2


def test_vector_equals_scalar():
    rng = np.random.default_rng(0)
    ts = (ms("2026-01-01T00:00:00") + rng.integers(0, 3 * 365 * 1440, 4000) * 60_000).astype(np.int64)
    va = session_arrays(ts)
    for i, t in enumerate(ts):
        si = session_info(int(t))
        assert si["code"] == va["sess"][i], (t, si, va["sess"][i])
        assert si["et_min"] == va["et_min"][i]
        assert si["dow"] == va["dow"][i]
