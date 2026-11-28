"""Resilient NSE India market-data client (ported from resources/n8n.json).

Provides:
  - Official NSE Sectoral Indices (allIndices)
  - Sector constituent stocks (NextApi marketWatchApi)
  - Full F&O breadth (SECURITIES IN F&O)
  - Live NSE Option Chain with intraday changeinOpenInterest (option-chain-v3 / legacy)

Always fails gracefully (raises NSEClientError) so callers can seamlessly
fall back to Angel One SmartAPI without crashing the local web app.
"""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import quote
import requests


NSE_BASE = "https://www.nseindia.com"
COOKIE_WARMUP_URL = f"{NSE_BASE}/market-data/live-market-indices/heatmap"

SHORT_INDEX_NAMES = {
    "NIFTY PRIVATE BANK": "NIFTY PVT BANK",
    "NIFTY FINANCIAL SERVICES": "NIFTY FIN SERVICE",
    "NIFTY FINANCIAL SERVICES 25/50": "NIFTY FINSRV25 50",
    "NIFTY FINANCIAL SERVICES EX-BANK": "NIFTY FINSEREXBNK",
    "NIFTY MIDSMALL FINANCIAL SERVICES": "NIFTY MS FIN SERV",
    "NIFTY MIDSMALL IT & TELECOM": "NIFTY MS IT TELCM",
    "NIFTY MIDSMALL HEALTHCARE": "NIFTY MIDSML HLTH",
    "NIFTY HEALTHCARE INDEX": "NIFTY HEALTHCARE",
    "NIFTY CONSUMER DURABLES": "NIFTY CONSR DURBL",
    "NIFTY OIL & GAS": "NIFTY OIL AND GAS",
    "NIFTY500 HEALTHCARE": "NIFTY500 HEALTH",
    "NIFTY REITS & REALTY": "NIFTY REITS REALTY",
}

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/market-data/live-equity-market",
}


class NSEClientError(RuntimeError):
    pass


def _num(v: Any) -> float | None:
    if v is None:
        return None
    s = str(v).replace(",", "").strip()
    if s in ("", "-", "None", "null"):
        return None
    try:
        x = float(s)
        return x if x == x else None  # NaN guard
    except (TypeError, ValueError):
        return None


def _pick(obj: dict, keys: tuple[str, ...]) -> Any:
    for k in keys:
        v = obj.get(k)
        if v is not None and v != "":
            return v
    return None


_SYM_KEYS = ("symbol", "Symbol", "SYMBOL", "sym", "tradingSymbol", "identifier")
_PCT_KEYS = ("pChange", "pchange", "perChange", "percentChange", "pctChange", "changePercent", "pChg", "per_change")
_LTP_KEYS = ("lastPrice", "ltp", "LTP", "last", "lastTradedPrice", "closePrice")
_PREV_KEYS = ("previousClose", "prevClose", "previous_close")
_TOV_KEYS = ("totalTradedValue", "tradedValue", "totalTurnover", "turnover", "totTradedValue", "valueTraded", "trdVal")


def _find_rows(data: Any, depth: int = 0) -> list[dict] | None:
    if depth > 5 or data is None:
        return None
    if isinstance(data, str):
        try:
            return _find_rows(json.loads(data), depth + 1)
        except Exception:
            return None
    if isinstance(data, list):
        if data and isinstance(data[0], dict) and _pick(data[0], _SYM_KEYS) is not None:
            return data
        for item in data:
            found = _find_rows(item, depth + 1)
            if found:
                return found
        return None
    if isinstance(data, dict):
        for val in data.values():
            found = _find_rows(val, depth + 1)
            if found:
                return found
    return None


def _parse_nse_expiry(raw: str) -> date | None:
    s = str(raw or "").strip()
    for fmt in ("%d-%b-%Y", "%d%b%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _weekday_sessions_to(exp: date, as_of: date) -> int:
    n = 0
    cur = as_of
    while cur < exp:
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            n += 1
    return n


def pick_nse_expiry(expiry_list: list[str], as_of: date | None = None, roll_sessions: int = 3) -> str | None:
    as_of = as_of or date.today()
    parsed = [(s, _parse_nse_expiry(s)) for s in (expiry_list or [])]
    valid = sorted([(s, d) for s, d in parsed if d is not None and d >= as_of], key=lambda x: x[1])
    if not valid:
        return expiry_list[0] if expiry_list else None
    if _weekday_sessions_to(valid[0][1], as_of) <= roll_sessions and len(valid) > 1:
        return valid[1][0]
    return valid[0][0]


class NSEClient:
    """Cookie-aware HTTP client for NSE India JSON endpoints with light caching."""

    def __init__(self, timeout: float = 12.0, gap_seconds: float = 0.25):
        self.timeout = timeout
        self.gap_seconds = gap_seconds
        self.session = requests.Session()
        self._cookie_ts: float = 0.0
        self._chain_cache: dict[str, tuple[float, dict]] = {}

    def _ensure_cookies(self, force: bool = False) -> None:
        if not force and (time.time() - self._cookie_ts) < 240 and self.session.cookies:
            return
        headers = {
            "User-Agent": _HEADERS["User-Agent"],
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": _HEADERS["Accept-Language"],
        }
        try:
            resp = self.session.get(COOKIE_WARMUP_URL, headers=headers, timeout=self.timeout)
            resp.raise_for_status()
            if not self.session.cookies:
                raise NSEClientError("NSE returned no cookies (likely bot-blocked).")
            self._cookie_ts = time.time()
        except Exception as exc:
            raise NSEClientError(f"NSE cookie handshake failed: {exc}") from exc

    def _get_json(self, path: str, referer: str | None = None) -> dict:
        self._ensure_cookies()
        headers = dict(_HEADERS)
        if referer:
            headers["Referer"] = referer
        url = NSE_BASE + path
        for attempt in range(2):
            try:
                resp = self.session.get(url, headers=headers, timeout=self.timeout)
                if resp.status_code in (401, 403) and attempt == 0:
                    self._ensure_cookies(force=True)
                    time.sleep(0.5)
                    continue
                resp.raise_for_status()
                time.sleep(self.gap_seconds)
                return resp.json()
            except Exception as exc:
                if attempt == 0:
                    self._ensure_cookies(force=True)
                    time.sleep(0.5)
                    continue
                raise NSEClientError(f"NSE GET {path} failed: {exc}") from exc
        raise NSEClientError(f"NSE GET {path} failed")

    def fetch_all_indices(self) -> dict:
        data = self._get_json("/api/allIndices")
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise NSEClientError("NSE allIndices returned unexpected schema")
        return data

    def fetch_sectoral_movers(self, top_n: int = 4) -> dict:
        raw = self.fetch_all_indices()
        rows = []
        for item in raw["data"]:
            if str(item.get("key") or "").strip().upper() != "SECTORAL INDICES":
                continue
            name = str(item.get("index") or "").strip()
            if not name or "VIX" in name.upper():
                continue
            pct = _num(item.get("percentChange"))
            if pct is None:
                continue
            rows.append({
                "sector": name,
                "index_symbol": str(item.get("indexSymbol") or SHORT_INDEX_NAMES.get(name, name)),
                "change_pct": round(pct, 2),
                "last": _num(item.get("last")),
                "open": _num(item.get("open")),
                "high": _num(item.get("high")),
                "low": _num(item.get("low")),
                "previous_close": _num(item.get("previousClose")),
                "advances": _num(item.get("advances")),
                "declines": _num(item.get("declines")),
                "unchanged": _num(item.get("unchanged")),
            })
        rows.sort(key=lambda r: r["change_pct"], reverse=True)
        gainers = [r for r in rows if r["change_pct"] > 0][:top_n]
        losers = [r for r in reversed(rows) if r["change_pct"] < 0][:top_n]
        return {
            "nse_timestamp": raw.get("timestamp"),
            "all_indices_raw": raw["data"],
            "top_gaining_sectors": gainers,
            "top_losing_sectors": losers,
        }

    def fetch_sector_constituents(
        self,
        index_name: str,
        index_symbol: str | None = None,
        fno_symbols: set[str] | None = None,
    ) -> list[dict]:
        nse_sym = index_symbol or SHORT_INDEX_NAMES.get(index_name, index_name)
        encoded = quote(nse_sym, safe="")
        paths = [
            f"/api/NextApi/apiClient/marketWatchApi?functionName=getIndicesData&symbol={encoded}",
            f"/api/equity-stockIndices?index={encoded}",
        ]
        rows = None
        for p in paths:
            try:
                payload = self._get_json(p)
                rows = _find_rows(payload)
                if rows:
                    break
            except NSEClientError:
                continue
        if not rows:
            return []

        out = []
        for item in rows:
            if item.get("priority") == 1:
                continue
            sym = str(_pick(item, _SYM_KEYS) or "").strip().upper()
            if not sym or sym == index_name.upper() or sym == nse_sym.upper():
                continue
            if fno_symbols and sym not in fno_symbols:
                continue
            pct = _num(_pick(item, _PCT_KEYS))
            ltp = _num(_pick(item, _LTP_KEYS))
            prev = _num(_pick(item, _PREV_KEYS))
            if prev is None and ltp is not None and pct is not None and (1 + pct / 100.0) != 0:
                prev = ltp / (1.0 + pct / 100.0)
            tov = _num(_pick(item, _TOV_KEYS))
            if pct is None or ltp is None:
                continue
            out.append({
                "symbol": sym,
                "sector": index_name,
                "change_pct": round(pct, 2),
                "last_price": round(ltp, 2),
                "previous_close": round(prev, 2) if prev is not None else None,
                "turnover": tov,
            })
        return out

    def fetch_fno_breadth(
        self,
        fno_symbols: set[str] | None = None,
        all_indices_data: list[dict] | None = None,
    ) -> dict | None:
        fno_name = "SECURITIES IN F&O"
        encoded = quote(fno_name, safe="")
        for path in (
            f"/api/NextApi/apiClient/marketWatchApi?functionName=getIndicesData&symbol={encoded}",
            f"/api/equity-stockIndices?index={encoded}",
        ):
            try:
                rows = _find_rows(self._get_json(path))
                if not rows or len(rows) < 50:
                    continue
                parsed = []
                for item in rows:
                    if item.get("priority") == 1:
                        continue
                    sym = str(_pick(item, _SYM_KEYS) or "").strip().upper()
                    if not sym or sym == fno_name:
                        continue
                    pct = _num(_pick(item, _PCT_KEYS))
                    if pct is None:
                        continue
                    parsed.append((sym, pct))
                if fno_symbols:
                    filtered = [x for x in parsed if x[0] in fno_symbols]
                    if len(filtered) > len(parsed) * 0.7:
                        parsed = filtered
                adv = sum(1 for _, p in parsed if p > 0)
                dec = sum(1 for _, p in parsed if p < 0)
                unch = len(parsed) - adv - dec
                return _format_breadth(adv, dec, unch, "NSE F&O stocks")
            except NSEClientError:
                continue

        # Fallback: NIFTY 500 from allIndices
        if all_indices_data:
            for item in all_indices_data:
                if str(item.get("index") or "").strip().upper() == "NIFTY 500":
                    adv = int(_num(item.get("advances")) or 0)
                    dec = int(_num(item.get("declines")) or 0)
                    unch = int(_num(item.get("unchanged")) or 0)
                    if adv + dec + unch > 0:
                        return _format_breadth(adv, dec, unch, "NSE NIFTY 500 (fallback)")
        return None

    def fetch_option_chain(
        self,
        symbol: str,
        as_of: date | None = None,
        roll_sessions: int = 3,
        cache_ttl_seconds: float = 45.0,
    ) -> dict:
        """Fetch live NSE Option Chain for `symbol` and selected expiry.

        Returns:
          {
            "symbol": str, "expiry": str, "underlying_value": float,
            "source": "nse_v3"|"nse_legacy",
            "rows": [
              {
                "strike": float,
                "CE": {"oi", "change_in_oi", "bid", "ask", "bid_qty", "ask_qty", "ltp"} | None,
                "PE": {...} | None,
              }
            ]
          }
        """
        sym = symbol.strip().upper()
        now_ts = time.time()
        cached = self._chain_cache.get(sym)
        if cached and (now_ts - cached[0]) < cache_ttl_seconds:
            return cached[1]

        encoded = quote(sym, safe="")
        referer = f"{NSE_BASE}/option-chain"
        raw_chain = None
        chosen_exp = None
        src = "nse_v3"

        try:
            info = self._get_json(f"/api/option-chain-contract-info?symbol={encoded}", referer=referer)
            expiries = info.get("expiryDates") or (info.get("records") or {}).get("expiryDates") or []
            chosen_exp = pick_nse_expiry(expiries, as_of=as_of, roll_sessions=roll_sessions)
            if chosen_exp:
                raw_chain = self._get_json(
                    f"/api/option-chain-v3?type=Equity&symbol={encoded}&expiry={quote(chosen_exp, safe='')}",
                    referer=referer,
                )
        except NSEClientError:
            raw_chain = None

        if not raw_chain or not (raw_chain.get("records") or raw_chain.get("filtered")):
            src = "nse_legacy"
            raw_chain = self._get_json(f"/api/option-chain-equities?symbol={encoded}", referer=referer)
            expiries = (raw_chain.get("records") or {}).get("expiryDates") or []
            chosen_exp = pick_nse_expiry(expiries, as_of=as_of, roll_sessions=roll_sessions)

        rec = raw_chain.get("records") or {}
        raw_rows = rec.get("data") or (raw_chain.get("filtered") or {}).get("data") or []
        if chosen_exp and any(r.get("expiryDate") or r.get("expiryDates") for r in raw_rows):
            raw_rows = [
                r for r in raw_rows
                if (r.get("expiryDate") or r.get("expiryDates")) == chosen_exp
            ]

        underlying_value = _num(rec.get("underlyingValue"))

        def _parse_leg(leg: dict | None) -> dict | None:
            if not isinstance(leg, dict):
                return None
            return {
                "oi": _num(_pick(leg, ("openInterest", "opnInterest", "oi"))),
                "change_in_oi": _num(_pick(leg, ("changeinOpenInterest", "changeInOpenInterest", "oiChange"))),
                "bid": _num(_pick(leg, ("bidprice", "bidPrice", "buyPrice1", "bestBid"))),
                "ask": _num(_pick(leg, ("askPrice", "askprice", "sellPrice1", "bestAsk"))),
                "bid_qty": _num(_pick(leg, ("bidQty", "buyQuantity1", "bidQuantity"))),
                "ask_qty": _num(_pick(leg, ("askQty", "sellQuantity1", "askQuantity"))),
                "ltp": _num(_pick(leg, ("lastPrice", "ltp"))),
            }

        parsed_rows = []
        for r in raw_rows:
            strike = _num(r.get("strikePrice"))
            if strike is None:
                continue
            ce = _parse_leg(r.get("CE"))
            pe = _parse_leg(r.get("PE"))
            if underlying_value is None:
                for leg_key in ("CE", "PE"):
                    if isinstance(r.get(leg_key), dict):
                        underlying_value = _num(r[leg_key].get("underlyingValue"))
                        if underlying_value is not None:
                            break
            parsed_rows.append({"strike": strike, "CE": ce, "PE": pe})

        parsed_rows.sort(key=lambda x: x["strike"])
        result = {
            "symbol": sym,
            "expiry": chosen_exp,
            "underlying_value": underlying_value,
            "source": src,
            "rows": parsed_rows,
        }
        self._chain_cache[sym] = (now_ts, result)
        return result


def _format_breadth(adv: int, dec: int, unch: int, source: str) -> dict:
    total = adv + dec + unch
    return {
        "advancers": int(adv),
        "decliners": int(dec),
        "unchanged": int(unch),
        "total": int(total),
        "advance_decline_ratio": round(adv / dec, 3) if dec else None,
        "adv_pct": round(adv / total * 100.0, 1) if total else None,
        "market_bias": "BULLISH" if adv > dec else "BEARISH" if dec > adv else "NEUTRAL",
        "source": source,
    }


_nse_client: NSEClient | None = None


def get_nse_client() -> NSEClient:
    global _nse_client
    if _nse_client is None:
        _nse_client = NSEClient()
    return _nse_client
