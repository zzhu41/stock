# -*- coding: utf-8 -*-
"""动量轮动策略跟踪看板 (端口 8081, 纯标准库, 无第三方依赖)。

只读 signals/web_cache.json(由 web_build.py 构建, cron 交易日15:25 刷新),
本进程从不 import strategy/backtest —— 回测在子进程跑, 避免 strategy 全局状态污染。
(market_data 是无全局状态的纯数据模块, /api/portfolio 拉实时价用, 允许 import。)

路由:
  GET  /               看板页面 (web/index.html)
  GET  /static/echarts.min.js
  GET  /api/meta       版本列表 / 数据区间 / 构建时间 / 构建中标记
  GET  /api/series?version=v9.1&start=2024-01-01&end=2026-09-04&compare=v7
                       区间净值(原始)+对比序列+区间指标+逐年+换仓记录+当前持仓
  POST /api/refresh    后台子进程重建缓存(幂等, 构建中重复调用直接返回)
  GET  /api/portfolio  实盘账本状态(portfolio.json)+全池实时价+最近记账记录
  POST /api/record     记账 buy/sell: 子进程调 record.py(复用其校验/原子写/日志);
                       设了 STOCK_WEB_TOKEN 环境变量时要求 X-Token 头匹配, 否则 403

运行: python3.8 web_app.py   (或 systemd: stock-web.service)
"""
import csv
import hmac
import json
import math
import os
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from market_data import UNIVERSE, fetch_realtime
from web_signals import v10_signal, v12_signal
from dashboard.desk import snapshot
from dashboard.rsi2 import report as rsi2_report
from dashboard.replay import replay

BASE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(BASE, "signals", "web_cache.json")
LOCK = os.path.join(BASE, "signals", "web_build.lock")
STATIC_DIR = os.path.join(BASE, "web")
PORT = int(os.environ.get("PORT", 8081))  # 测试可 PORT=18081 起临时实例
TRADING_DAYS = 244

PORTFOLIO = os.path.join(BASE, "portfolio.json")
TRADES = os.path.join(BASE, "trades.csv")
RECORD_TOKEN = os.environ.get("STOCK_WEB_TOKEN", "")  # 空时仅限直接本机访问
_record_lock = threading.Lock()  # 串行化记账请求: 防多线程并发写 portfolio.json

_cache = {"mtime": 0, "data": None}
_cache_lock = threading.Lock()


# ---------- 缓存 ----------

def is_building():
    """lock 文件被 web_build.py 以 flock 持有 = 构建中。"""
    if not os.path.exists(LOCK):
        return False
    import fcntl
    fd = os.open(LOCK, os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return False  # 能抢到锁说明没人在构建
        except OSError:
            return True
    finally:
        os.close(fd)


def load_cache():
    """mtime 变化才重读; 缓存不存在返回 None。"""
    try:
        mtime = os.path.getmtime(CACHE)
    except OSError:
        return None
    with _cache_lock:
        if _cache["data"] is not None and _cache["mtime"] == mtime:
            return _cache["data"]
        with open(CACHE, encoding="utf-8") as f:
            data = json.load(f)
        _cache["data"] = data
        _cache["mtime"] = mtime
        return data


def maybe_trigger_build(force=False):
    """无缓存或强制刷新时后台子进程构建; 已在构建则跳过。返回是否新触发。"""
    if is_building():
        return False
    if not force and os.path.exists(CACHE):
        return False
    subprocess.Popen([sys.executable, os.path.join(BASE, "web_build.py")],
                     stdout=open(os.path.join(BASE, "signals", "web_build.log"), "ab"),
                     stderr=subprocess.STDOUT, cwd=BASE)
    return True


# ---------- 区间指标 ----------

def slice_daily(daily, start, end):
    return [row for row in daily if start <= row[0] <= end]


def range_metrics(daily):
    """daily: [[date, nav, ...]...] 已切片; 以首日为基期算区间指标。"""
    n = len(daily)
    if n < 2:
        return None
    navs = [row[1] for row in daily]
    base = navs[0]
    total = navs[-1] / base - 1.0
    years = n / TRADING_DAYS
    ann = (1.0 + total) ** (1.0 / years) - 1.0 if years > 0 and total > -1 else -1.0
    peak, mdd = base, 0.0
    for v in navs:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1.0)
    rets = [navs[i] / navs[i - 1] - 1.0 for i in range(1, n)]
    mean = sum(rets) / len(rets)
    std = (sum((r - mean) ** 2 for r in rets) / len(rets)) ** 0.5
    sharpe = mean / std * TRADING_DAYS ** 0.5 if std else 0.0
    return {
        "total_ret": round(total * 100, 2),
        "ann": round(ann * 100, 2),
        "max_dd": round(mdd * 100, 2),
        "sharpe": round(sharpe, 2),
        "calmar": round(ann / abs(mdd), 2) if mdd else None,
        "days": n,
    }


def yearly(daily):
    """逐年收益%: 每年末净值/上年末净值(首年用区间首日净值)。"""
    last = {}
    for row in daily:
        last[row[0][:4]] = row[1]
    out, base = [], daily[0][1]
    for y in sorted(last):
        out.append([y, round((last[y] / base - 1.0) * 100, 2)])
        base = last[y]
    return out


def trade_kind(trade, crash_set):
    d, frm, to = trade[0], trade[1], trade[2]
    if frm is None:
        return "建仓"
    if (d, to) in crash_set:
        return "恐慌抄底"
    if to == "511880":
        return "避险停靠"
    return "轮动"


def holding_info(ver):
    """当前持仓: 代码/名称/起始日/已持交易日数/持仓期收益(费后)。"""
    daily, trades = ver["daily"], ver["trades"]
    if not daily:
        return None
    last_d, last_nav, code = daily[-1]
    since = daily[0][0]
    entry_nav = daily[0][1]
    if trades:
        since = trades[-1][0]
        entry_nav = trades[-1][3]
    days = sum(1 for row in daily if row[0] >= since)
    return {
        "code": code, "since": since, "days": days,
        "pnl": round((last_nav / entry_nav - 1.0) * 100, 2),
        "date": last_d,
    }


def version_info(vid, ver):
    metadata = dict(ver.get("metadata", {}))
    if metadata.get("forward"):
        metadata["shadow_nav_included"] = True
    daily = ver.get("daily", [])
    convention = ver.get("metrics_convention")
    note = ("收益包含所选首日，基期为前一观察日净值；全程从1起算，按每年244个交易日年化"
            if isinstance(convention, dict) else convention or "以区间首个显示净值为基期，沿用旧网页统计口径")
    return dict(id=vid, label=ver["label"], metrics=ver.get("metrics", {}),
                data_range=[daily[0][0], daily[-1][0]] if daily else None,
                basis=metadata.get("basis", "legacy_qfq_same_close"),
                kind=metadata.get("kind", "historical"),
                warnings=metadata.get("warnings", ["旧行情回测口径；与修正总回报研究曲线不可直接比较"]),
                default_compare="v10-h" if vid == "v12-r2" else "v9.2-tr" if vid == "v10-h" else "",
                metrics_note=note,
                metadata=metadata)


def _corrected(ver):
    return ver.get("metadata", {}).get("basis") == "corrected_tr_same_close"


def range_summary(ver, daily):
    """Corrected research includes first selected day's return, with n/244.

    Keep legacy series conventions intact; never round a new NAV before metrics.
    """
    if not _corrected(ver):
        metrics = range_metrics(daily)
        if metrics is None:
            metrics = dict(total_ret=0., ann=0., max_dd=0., sharpe=0., calmar=None, days=len(daily))
        return metrics, yearly(daily), daily[0][1]
    dates = [row[0] for row in ver["daily"]]
    begin = dates.index(daily[0][0])
    base = ver["daily"][begin - 1][1] if begin else 1.0
    previous, peak, drawdown = base, base, 0.
    returns, annual = [], []
    annual_base, current_year = base, daily[0][0][:4]
    for date, nav, *rest in daily:
        year = date[:4]
        if year != current_year:
            annual.append([current_year, (previous / annual_base - 1) * 100])
            current_year, annual_base = year, previous
        returns.append(nav / previous - 1)
        peak = max(peak, nav)
        drawdown = min(drawdown, nav / peak - 1)
        previous = nav
    annual.append([current_year, (previous / annual_base - 1) * 100])
    total = daily[-1][1] / base - 1
    ann = math.expm1(math.log1p(total) * TRADING_DAYS / len(daily))
    mean = sum(returns) / len(returns)
    deviation = (sum((r - mean) ** 2 for r in returns) / len(returns)) ** .5
    metrics = dict(nav=daily[-1][1] / base, total_ret=total * 100, ann=ann * 100,
                   max_dd=drawdown * 100, sharpe=mean / deviation * TRADING_DAYS ** .5 if deviation else 0.,
                   calmar=ann / abs(drawdown) if drawdown else None, days=len(daily))
    if begin == 0 and len(daily) == len(ver["daily"]) \
            and not ver.get("metadata", {}).get("forward"):
        # Match the pinned full-path published statistics exactly.
        # Forward-grafted versions fall through to live computation instead:
        # pinned metrics describe only the frozen segment.
        metrics.update(ver.get("metrics", {}))
    return metrics, annual, base


def series_response(data, qs, now=None):
    vid = qs.get("version", [default_version(data)])[0]
    ver = data["versions"].get(vid)
    if ver is None:
        raise ValueError("unknown version")
    start = qs.get("start", [data["start"]])[0] or data["start"]
    end = qs.get("end", ["9999"])[0] or "9999"
    daily = slice_daily(ver["daily"], start, end)
    if not daily:
        raise ValueError("empty range")
    trades = [t for t in ver["trades"] if daily[0][0] <= t[0] <= daily[-1][0]]
    crash_set = {(d, c) for d, c in ver["crash_buys"]}
    metrics, years, base = range_summary(ver, daily)
    names = data["names"]
    # Holding belongs to the displayed historical endpoint, not a future/current day.
    held_prefix = [row for row in ver["daily"] if row[0] <= daily[-1][0]]
    held_trades = [row for row in ver["trades"] if row[0] <= daily[-1][0]]
    def displayed_trade_kind(trade):
        if ver.get("metadata", {}).get("crash_markers_available") is False and trade[1] is not None:
            return "换仓"  # Saved holdings show fills, but cannot identify their trigger.
        return trade_kind(trade, crash_set)
    resp = dict(version=vid, label=ver["label"], range=[daily[0][0], daily[-1][0]],
                daily=daily, trades=[t + [displayed_trade_kind(t), names.get(t[1] or "", ""),
                                         names.get(t[2], "")] for t in trades],
                metrics=metrics, yearly=years, normalization_base=base,
                holding=holding_info(dict(daily=held_prefix, trades=held_trades)), names=names,
                version_meta=version_info(vid, ver), comparison_warning=None,
                signal=primary_signal(data, now))
    cmp_id = qs.get("compare", [""])[0]
    other = data["versions"].get(cmp_id)
    if other is None:
        other = ver.get("benchmarks", data["benchmarks"]).get(cmp_id)
    if other is not None:
        # A longer comparison may not leak beyond the displayed main range.
        compared = slice_daily(other["daily"], daily[0][0], daily[-1][0])
        if compared:
            cmp_metrics, cmp_years, cmp_base = range_summary(other, compared)
            resp["compare"] = dict(id=cmp_id, label=other["label"], daily=[[r[0], r[1]] for r in compared],
                                   metrics=cmp_metrics, yearly=cmp_years, normalization_base=cmp_base,
                                   range=[compared[0][0], compared[-1][0]])
            warnings = []
            if version_info(vid, ver)["basis"] != other.get("metadata", {}).get("basis", "legacy_qfq_same_close"):
                warnings.append("两条曲线的数据口径不同，收益数字不能当作同口径优劣比较；V12-R2、V10-H与v9.2同口径对照可直接比较")
            if [r[0] for r in daily] != [r[0] for r in compared]:
                warnings.append("两条曲线可用日期不同；对比曲线仅覆盖%s至%s" % (compared[0][0], compared[-1][0]))
            resp["comparison_warning"] = "；".join(warnings) or None
    return resp


def default_version(data):
    return next((key for key in ("v12-r2", "v10-h", "v9.2") if key in data["versions"]),
                next(iter(data["versions"])))


def primary_signal(data, now=None):
    # The primary forward account is independent of the historical curve cache.
    # A missing R2 export must never promote an older model's saved advice.
    return v12_signal(data["versions"].get("v12-r2"), now=now)


# ---------- 实盘账本(record.py 的网页入口) ----------

def portfolio_state():
    """读 portfolio.json + 全池实时价 + trades.csv 尾部, 组装账本状态 dict。"""
    pf = {"holding": None, "shares": 0, "cost": 0.0, "entry_date": None,
          "cash": 0.0, "realized": 0.0}
    if os.path.exists(PORTFOLIO):
        try:
            with open(PORTFOLIO, encoding="utf-8") as f:
                pf.update(json.load(f))
        except Exception:
            pass
    names = {c: UNIVERSE[c][0] for c in UNIVERSE}
    quotes = {}
    try:                                # 行情接口失败仅降级, 不影响账本本体
        quotes = {c: p for c, (n, p) in fetch_realtime().items() if p}
    except Exception:
        pass
    resp = {"ok": True, "portfolio": pf, "names": names, "quotes": quotes,
            "token_required": bool(RECORD_TOKEN)}
    h = pf.get("holding")
    if h and quotes.get(h) and pf.get("cost"):
        cur = quotes[h]
        resp["position"] = {"code": h, "name": names.get(h, h), "cur": cur,
                            "mv": round(pf["shares"] * cur, 2),
                            "pnl": round((cur / pf["cost"] - 1.0) * 100, 2)}
    recent = []
    if os.path.exists(TRADES):
        try:
            with open(TRADES, encoding="utf-8") as f:
                rows = [r for r in csv.reader(f) if r]
            if rows and rows[0][0] == "date":
                rows = rows[1:]
            recent = rows[-15:][::-1]     # 尾部15条, 最新在前
        except Exception:
            pass
    resp["recent_trades"] = recent
    return resp


def run_record(body):
    """子进程调 record.py 记账: 复用其全部校验/原子写/trades.csv 日志。
    record.py 的 sys.exit(消息) 只终止子进程, 消息在 stderr。返回 (ok, 消息)。"""
    action = body.get("action")
    code = str(body.get("code") or "").strip()
    try:
        price = float(body.get("price"))
    except (TypeError, ValueError):
        return False, "价格无效"
    if not math.isfinite(price) or price <= 0:
        return False, "价格须为正数"
    if action == "buy":
        try:
            amount = float(body.get("amount"))
        except (TypeError, ValueError):
            return False, "金额无效"
        if not math.isfinite(amount) or amount <= 0:
            return False, "金额须为正数"
        argv = [sys.executable, os.path.join(BASE, "record.py"), "buy", code,
                "%.3f" % price, "%.2f" % amount]
    elif action == "sell":
        argv = [sys.executable, os.path.join(BASE, "record.py"), "sell", code,
                "%.3f" % price]
    else:
        return False, "action 须为 buy/sell"
    with _record_lock:
        try:
            p = subprocess.run(argv, cwd=BASE, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=30)
        except subprocess.TimeoutExpired:
            return False, "记账子进程超时"
    out = (p.stdout or "").strip()
    err = (p.stderr or "").strip()
    if p.returncode == 0:
        return True, out or "已记账"
    return False, err or out or ("record.py 退出码 %d" % p.returncode)


# ---------- HTTP ----------

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cache-Control", "public, max-age=86400" if ctype.startswith("application/javascript") else "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _file(self, path, ctype):
        try:
            with open(path, "rb") as f:
                self._send(200, f.read(), ctype)
        except OSError:
            self._send(404, "not found", "text/plain; charset=utf-8")

    def _private(self):
        """Do not trust forwarded addresses, Host alone, or cross-site requests."""
        if self.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin"):
            return False
        host = self.headers.get("Host", "").lower()
        origin = self.headers.get("Origin")
        if origin and origin.lower() not in ("http://"+host, "https://"+host):
            return False
        if RECORD_TOKEN:
            return hmac.compare_digest(self.headers.get("X-Token", "").encode(), RECORD_TOKEN.encode())
        return (self.client_address[0] in ("127.0.0.1", "::1")
                and host.split(":")[0] in ("localhost", "127.0.0.1")
                and not any(name in self.headers for name in ("Forwarded","X-Forwarded-For","X-Real-IP")))

    def _denied(self):
        self.close_connection = True
        return self._json({"ok": False, "need_token": bool(RECORD_TOKEN),
                           "error": "需授权访问" if RECORD_TOKEN else "账本及缓存重建仅限本机访问"}, 403)

    def do_POST(self):
        if not self._private():
            return self._denied()
        if self.path == "/api/refresh":
            triggered = maybe_trigger_build(force=True)
            self._json({"ok": True, "triggered": triggered, "building": is_building()})
        elif self.path == "/api/record":
            self.api_record()
        else:
            self._json({"error": "unknown"}, 404)

    def api_record(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0<n<=4096:
                self.close_connection = True
                raise ValueError("bad length")
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            if not isinstance(body,dict):
                raise ValueError("bad record")
        except Exception:
            return self._json({"ok": False, "error": "请求体不是合法 JSON"}, 400)
        ok, msg = run_record(body)
        self._json({"ok": ok, "out" if ok else "error": msg}, 200 if ok else 400)

    def do_GET(self):
        path, _, qs = self.path.partition("?")
        if path == "/" or path == "/index.html":
            return self._file(os.path.join(STATIC_DIR, "index.html"),
                              "text/html; charset=utf-8")
        if path == "/static/echarts.min.js":
            return self._file(os.path.join(STATIC_DIR, "echarts.min.js"),
                              "application/javascript; charset=utf-8")
        if path == "/static/desk.js":
            return self._file(os.path.join(STATIC_DIR, "desk.js"), "text/javascript; charset=utf-8")
        if path == "/static/desk.css":
            return self._file(os.path.join(STATIC_DIR, "desk.css"), "text/css; charset=utf-8")
        if path == "/api/rsi2":
            return self._json(rsi2_report())
        if path == "/api/desk":
            return self._json(snapshot())
        if path == "/api/replay":
            try:
                value = replay(urllib.parse.parse_qs(qs, max_num_fields=8))
            except (ValueError, OverflowError):
                return self._json({"error": "请检查日期、版本、成交时点和单边费用。"},400)
            except (OSError, KeyError, TypeError, IndexError):
                return self._json({"error": "所选回测档案尚不可用，请查看历史版本。"},503)
            return self._json(value)
        if path == "/api/meta":
            return self.api_meta()
        if path == "/api/series":
            return self.api_series(urllib.parse.parse_qs(qs))
        if path == "/api/portfolio":
            if not self._private():
                return self._denied()
            return self._json(portfolio_state())
        self._json({"error": "unknown"}, 404)

    def api_meta(self):
        data = load_cache()
        building = is_building()
        if data is None:
            maybe_trigger_build()
            return self._json({"ready": False, "building": True}, 503)
        self._json({
            "ready": True,
            "building": building,
            "built_at": data["built_at"],
            "v10_updated_at": data.get("v10_updated_at"),
            "v10_error": data.get("v10_error"),
            "v12_updated_at": data.get("v12_updated_at"),
            "v12_error": data.get("v12_error"),
            "default_version": default_version(data),
            "data_range": data["data_range"],
            "versions": [version_info(k, data["versions"][k]) for k in
                         sorted(data["versions"], key=lambda key: (key != "v12-r2", key != "v10-h", key))],
            "signal": primary_signal(data),
            "benchmarks": [{"id": k, "label": v["label"]}
                           for k, v in data["benchmarks"].items()],
        })

    def api_series(self, qs):
        data = load_cache()
        if data is None:
            maybe_trigger_build()
            return self._json({"ready": False, "building": True}, 503)
        try:
            response = series_response(data, qs)
        except ValueError as exc:
            return self._json({"error": str(exc)}, 400)
        self._json(response)



if __name__ == "__main__":
    os.makedirs(STATIC_DIR, exist_ok=True)
    if load_cache() is None:
        print("无缓存, 触发首次构建(约3分钟)...")
        maybe_trigger_build()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print("动量轮动看板: http://0.0.0.0:%d" % PORT)
    server.serve_forever()
