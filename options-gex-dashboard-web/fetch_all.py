# -*- coding: utf-8 -*-
"""多标的批量抓取 + 每日全品种 GEX 正负汇总

每个标的生成 site/data_oi_<id>.json（主力月）与 site/data_oi_<id>_all.json（全链），
写 site/catalog.json，并汇总生成 site/summary.json（一眼查看各品种每日净 GEX 正负数）。

环境变量:
    TQSDK_USER / TQSDK_PASS   快期账户（必需）
    GEX_SYMBOLS               可选，逗号分隔的品种 id 子集，如 "v,m,c,SA,MA"；默认全部
    MONTH_SCOPES              可选，默认 "main,all"
    TZ                        建议 Asia/Shanghai
"""
import json
import os
import sys
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SITE = ROOT / "site"
sys.path.insert(0, str(ROOT))

import fetch_and_calc as fc  # noqa: E402

BJ_TZ = timezone(timedelta(hours=8))

# 可选标的列表:A 档(有效度 ≥45)+ B 档(适合)商品期权 + 三大股指期权
SPECS = [
    # ---- A 档(有效度 ≥45)----
    {"id": "CF",  "kind": "futures", "label": "棉花",   "exchange": "CZCE"},
    {"id": "SR",  "kind": "futures", "label": "白糖",   "exchange": "CZCE"},
    {"id": "si",  "kind": "futures", "label": "工业硅", "exchange": "GFEX"},
    {"id": "ps",  "kind": "futures", "label": "多晶硅", "exchange": "GFEX"},
    {"id": "a",   "kind": "futures", "label": "豆一",   "exchange": "DCE"},
    {"id": "SH",  "kind": "futures", "label": "烧碱",   "exchange": "CZCE"},
    {"id": "sc",  "kind": "futures", "label": "原油",   "exchange": "INE"},
    {"id": "cs",  "kind": "futures", "label": "玉米淀粉", "exchange": "DCE"},
    {"id": "jm",  "kind": "futures", "label": "焦煤",   "exchange": "DCE"},
    {"id": "jd",  "kind": "futures", "label": "鸡蛋",   "exchange": "DCE"},
    {"id": "m",   "kind": "futures", "label": "豆粕",   "exchange": "DCE"},
    {"id": "SA",  "kind": "futures", "label": "纯碱",   "exchange": "CZCE"},
    # ---- B 档(有效度 30–45)----
    {"id": "UR",  "kind": "futures", "label": "尿素",   "exchange": "CZCE"},
    {"id": "c",   "kind": "futures", "label": "玉米",   "exchange": "DCE"},
    {"id": "FG",  "kind": "futures", "label": "玻璃",   "exchange": "CZCE"},
    {"id": "MA",  "kind": "futures", "label": "甲醇",   "exchange": "CZCE"},
    {"id": "TA",  "kind": "futures", "label": "PTA",    "exchange": "CZCE"},
    {"id": "cu",  "kind": "futures", "label": "沪铜",   "exchange": "SHFE"},
    {"id": "SO",  "kind": "futures", "label": "葵花籽油", "exchange": "CZCE"},
    {"id": "OI",  "kind": "futures", "label": "菜油",   "exchange": "CZCE"},
    {"id": "b",   "kind": "futures", "label": "豆二",   "exchange": "DCE"},
    {"id": "j",   "kind": "futures", "label": "焦炭",   "exchange": "DCE"},
    {"id": "fu",  "kind": "futures", "label": "燃油",   "exchange": "SHFE"},
    {"id": "zn",  "kind": "futures", "label": "沪锌",   "exchange": "SHFE"},
    {"id": "v",   "kind": "futures", "label": "PVC 聚氯乙烯", "exchange": "DCE"},
    {"id": "eg",  "kind": "futures", "label": "乙二醇", "exchange": "DCE"},
    # ---- 股指期权 ----
    {"id": "IO",  "kind": "index", "label": "沪深300股指", "index": "SSE.000300", "sina": "s_sh000300"},
    {"id": "HO",  "kind": "index", "label": "上证50股指",  "index": "SSE.000016", "sina": "s_sh000016"},
    {"id": "MO",  "kind": "index", "label": "中证1000股指", "index": "SSE.000852", "sina": "s_sh000852"},
]


@contextmanager
def env_override(**kwargs):
    """临时覆盖环境变量，退出后恢复，避免污染后续标的。"""
    backup = {k: os.environ.get(k) for k in kwargs}
    try:
        for k, v in kwargs.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, old in backup.items():
            if old is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old


def selected_specs():
    raw = os.environ.get("GEX_SYMBOLS", "").strip()
    if not raw:
        return SPECS
    wanted = {x.strip().upper() for x in raw.split(",") if x.strip()}
    picked = [s for s in SPECS if s["id"].upper() in wanted]
    unknown = wanted - {s["id"].upper() for s in picked}
    if unknown:
        print(f"[WARN] 未识别品种: {sorted(unknown)}")
    return picked


def write_json(path, payload):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def summary_row(spec, payload, today):
    """把单个品种的主力月快照压成总览表一行。"""
    m = payload["metrics"]
    u = payload["underlying"]
    gx = m.get("net_gex_oi_per_1pct")
    snap_date = (payload.get("generated_at") or "")[:10]
    return {
        "id": spec["id"],
        "label": spec["label"],
        "kind": spec["kind"],
        "exchange": payload.get("exchange") or spec.get("exchange", ""),
        "code": u.get("code"),
        "price": u.get("price"),
        "net_gex_oi_per_1pct": gx,
        "net_gex_vol_per_1pct": m.get("net_gex_vol_per_1pct"),
        "sign": "positive" if (gx or 0) > 0 else ("negative" if (gx or 0) < 0 else "flat"),
        "zero_gamma_oi": m.get("zero_gamma_oi"),
        "zero_gamma": m.get("zero_gamma"),
        "call_wall_oi": m.get("mpos_oi", {}).get("strike"),
        "put_wall_oi": m.get("mneg_oi", {}).get("strike"),
        "atm_iv": m.get("atm_iv"),
        "pcr_oi": m.get("put_call_oi_ratio"),
        "dte_days": m.get("dte_days"),
        "generated_at": payload.get("generated_at"),
        "stale": snap_date != today,
    }


def build_summary(rows, scopes, today):
    rows = sorted(rows, key=lambda r: (r["net_gex_oi_per_1pct"] is None,
                                       -(r["net_gex_oi_per_1pct"] or 0)))
    pos = sum(1 for r in rows if r["sign"] == "positive")
    neg = sum(1 for r in rows if r["sign"] == "negative")
    tot = sum(r["net_gex_oi_per_1pct"] or 0 for r in rows)
    out = {
        "generated_at": datetime.now(BJ_TZ).isoformat(timespec="seconds"),
        "trade_date": today,
        "scope": "main",
        "scopes": scopes,
        "total": len(rows),
        "positive_count": pos,
        "negative_count": neg,
        "total_net_gex_oi_per_1pct": round(tot, 2),
        "unit": "元 / 标的价变动 1%",
        "note": (
            "口径:每档 GEX = [Σ(Call γ×OI) − Σ(Put γ×OI)] × 标的价² × 合约乘数；"
            "Net GEX 为现价 ±10% 截断带内之和（主力月、OI 口径）。"
            "正 GEX 通常对应做市商对冲抑制波动，负 GEX 对应放大波动，并非涨跌方向预测；"
            "做市商头寸不可观测，属行业假设下的估算值。仅供研究，不构成投资建议。"
        ),
        "rows": rows,
    }
    if len(rows) < len(SPECS):
        out["preview"] = True
        out["preview_note"] = f"部分品种快照：本次成功抓取 {len(rows)}/{len(SPECS)} 个标的（可用 GEX_SYMBOLS 指定子集）"
    return out


def main():
    SITE.mkdir(exist_ok=True)
    specs = selected_specs()
    scopes = [s.strip() for s in os.environ.get("MONTH_SCOPES", "main,all").split(",") if s.strip()]
    scopes = [s for s in scopes if s in ("main", "all")] or ["main"]
    today = datetime.now(BJ_TZ).strftime("%Y-%m-%d")

    catalog = {"symbols": []}
    summary_rows = []
    ok_files = []

    for spec in specs:
        base_env = {
            "PRODUCT": spec["id"] if spec["kind"] == "futures" else "io",
            "EXCHANGE": spec.get("exchange", "DCE"),
            "KIND": spec["kind"],
            "INDEX_SYMBOL": spec.get("index", ""),
            "SINA_INDEX": spec.get("sina", ""),
        }
        got_main = None
        for scope in scopes:
            with env_override(MONTH_SCOPE=scope, **base_env):
                try:
                    payload = fc.fetch()
                except Exception as e:
                    print(f"[FAIL] {spec['id']}({scope}) {spec['label']}: {type(e).__name__} {e}")
                    continue
            suffix = "_all" if scope == "all" else ""
            out = SITE / f"data_oi_{spec['id']}{suffix}.json"
            write_json(out, payload)
            m = payload["metrics"]
            print(f"[OK] {spec['id']}({scope}) {spec['label']}: {payload['underlying']['code']} "
                  f"价={payload['underlying']['price']} 零伽马(OI)={m['zero_gamma_oi']} "
                  f"NetGEX/1%={m['net_gex_oi_per_1pct']:.0f} 月份={payload['underlying']['months']}")
            if scope == "main":
                got_main = payload
                ok_files.append((spec, payload))
                if spec["id"] == "v":
                    write_json(SITE / "data_oi.json", payload)
                    fc.append_history(payload)

        if got_main:
            path = SITE / f"data_oi_{spec['id']}.json"
            main_ok = json.loads(path.read_text(encoding="utf-8"))
            catalog["symbols"].append({
                "id": spec["id"], "label": spec["label"], "kind": spec["kind"],
                "code": main_ok["underlying"]["code"],
            })
            summary_rows.append(summary_row(spec, main_ok, today))

    # 兼容旧单品种链接：优先 PVC(v)，否则取第一个成功品种
    if ok_files and not (SITE / "data_oi.json").exists():
        _, first = next(((s, p) for s, p in ok_files if s["id"] == "v"), ok_files[0])
        write_json(SITE / "data_oi.json", first)

    write_json(SITE / "catalog.json", catalog)
    summary = build_summary(summary_rows, scopes, today)
    write_json(SITE / "summary.json", summary)
    print(f"catalog: {len(catalog['symbols'])} 个标的")
    print(f"summary: 正 {summary['positive_count']} / 负 {summary['negative_count']} / 共 {summary['total']}")


if __name__ == "__main__":
    main()
