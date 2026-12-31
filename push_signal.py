# -*- coding: utf-8 -*-
"""钉钉推送: 读取 signals/latest.txt, 组装 markdown 推到钉钉群。

配置(均不入库):
  data/dingtalk.webhook   主群完整 webhook URL(含 access_token), 必填
  data/dingtalk.secret    主群加签密钥(SEC...), 可选; 无文件则空(仅关键词模式可用)
  data/dingtalk.webhooks  额外群 webhook URL, 一行一个, 可选; 额外群走关键词模式
  data/dingtalk.keyword   额外群关键词, 可选; 默认"股票"(与盯盘 bot 一致)

用法: python3.8 push_signal.py
信号生成后发送；记录送达状态、限次重试、成功后去重，失败返回非零。
"""
from concurrent.futures import ThreadPoolExecutor
import threading
import base64
import argparse
import hashlib
import hmac
import json
import importlib.util
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
# The Python3.6 bot imports this file by absolute path from another directory.
_spec = importlib.util.spec_from_file_location("_stock_signal_store", os.path.join(BASE, "signal_store.py"))
store = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(store)
_diagnostic_spec = importlib.util.spec_from_file_location(
    "_stock_daily_diagnostics", os.path.join(BASE, "daily_diagnostics.py"))
diagnostics = importlib.util.module_from_spec(_diagnostic_spec)
_diagnostic_spec.loader.exec_module(diagnostics)
try:
    from market_data import UNIVERSE
except Exception:  # importlib-loaded from the bot process without /root/stock on sys.path
    UNIVERSE = {}
LATEST = os.path.join(BASE, "signals", "latest.txt")
SIGNAL_DIR = os.path.join(BASE, "signals")
SECRET_FILE = os.path.join(BASE, "data", "dingtalk.secret")
WEBHOOK_FILE = os.path.join(BASE, "data", "dingtalk.webhook")
EXTRA_WEBHOOKS_FILE = os.path.join(BASE, "data", "dingtalk.webhooks")
KEYWORD_FILE = os.path.join(BASE, "data", "dingtalk.keyword")
DEFAULT_KEYWORD = "股票"  # 与盯盘 bot 的 config.DINGTALK_KEYWORD 默认值一致
ASSET_PATTERN = r"(\d{6}\s+[^\s|()（）,，;；/]+)"
PRIMARY_VERSION = "V12-R2"
VERSIONS = (PRIMARY_VERSION,)  # 推送与查询只展示主推送版本


def _headline(sections, info, now):
    """One-glance action headline from the SAME allowlist-parsed primary row.

    Historical/unavailable rows never render as a headline instruction;
    they keep an explicit muted status instead.
    """
    rows = _summary_rows(sections, info, now)
    if not rows:
        return []
    _label, action, target, reason = rows[0]
    if action in ("买入", "建仓"):
        lines = ["## 🟧 %s %s" % (action, target)]
    elif action == "换仓":
        lines = ["## 🔄 换仓 → %s" % target]
    elif action == "持有":
        lines = ["## 🟦 持有 %s" % target]
    elif action == "历史":
        return ["## ⏸ 暂无当前指令", "", "> （下方为历史记录，非当前操作指令）"]
    else:
        lines = ["## ⏸ 暂无有效信号"]
    if action not in ("历史",) and reason:
        lines += ["", "> " + reason]
    return lines


def _names():
    return {c: UNIVERSE[c][0] for c in UNIVERSE} if UNIVERSE else {}


def _big_action(sections, info, now):
    """第二条极简推送: (title, markdown)。一行大字只回答"买什么/当前操作"。

    与完整版卡片头部共用 _summary_rows 同一解析结果(同一 allowlist 与同一时效核验),
    历史/不可用状态绝不显示行动大字。
    """
    rows = _summary_rows(sections, info, now)
    action, target = (rows[0][1], rows[0][2]) if rows else ("—", "—")
    plain = target.replace("**", "")
    if action == "买入":
        return "今日操作: 买入 %s" % plain, "# 🟧 买入 %s" % target
    if action == "换仓":
        return "今日操作: 换仓 → %s" % plain, "# 🔄 换仓 → %s" % target
    if action == "持有":
        return "今日操作: 持有 %s" % plain, "# 🟦 持有 %s" % target
    return "今日操作: 暂无有效信号", "# ⏸ 暂无有效信号"


def load_file(path):
    """读取单行配置; 无文件返回空串。"""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return ""


def signed_url(webhook, secret):
    ts = str(round(time.time() * 1000))
    s = hmac.new(secret.encode("utf-8"),
                 ("%s\n%s" % (ts, secret)).encode("utf-8"),
                 digestmod=hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(s))
    return "%s&timestamp=%s&sign=%s" % (webhook, ts, sign)


def load_targets():
    """全部推送目标: [(webhook, secret_or_None), ...], 列表序号即群编号(1起)。

    主群(webhook/secret 文件)走加签; dingtalk.webhooks 里的额外群无 secret,
    走关键词模式 —— 与盯盘 bot 的"主 webhook + DINGTALK_WEBHOOK_URLS"群发语义一致。
    """
    primary = load_file(WEBHOOK_FILE)
    if not primary:
        return []
    targets = [(primary, load_file(SECRET_FILE) or None)]
    for line in load_file(EXTRA_WEBHOOKS_FILE).splitlines():
        url = line.strip()
        if url and all(url != existing for existing, _secret in targets):
            targets.append((url, None))
    return targets


def _ensure_keyword(text):
    """未加签的群靠关键词安全设置放行; 关键词缺省与盯盘 bot 相同。"""
    keyword = load_file(KEYWORD_FILE) or DEFAULT_KEYWORD
    return text if keyword in text else keyword + "\n\n" + text


def highlight_advice(advice):
    """只强调操作中的目标标的，保留买入/持有/卖出的原始含义。"""
    highlighted = re.sub(r"((?:买入|继续持有|持有|建仓)\s+)" + ASSET_PATTERN,
                         r"\1**\2**", advice)
    if re.search(r"买入\s+" + ASSET_PATTERN, advice):
        highlighted = "🟧 " + highlighted
    return highlighted


def _shadow_advice(line):
    match = re.search(r"\s*\|\s*建议[:：]\s*(.*)", line)
    if match:
        return line[:match.start()].strip(), match.group(1)
    match = re.match(r"(?:★\s*)?建议[:：]\s*(.*)", line)
    return ("", match.group(1)) if match else (line, None)


def _target_asset(advice):
    target = re.split(r"\s*\|\s*", advice or "", maxsplit=1)[0].strip()
    # A sell leg alone is not an executable target. For a rotation prefer the
    # last explicit buy/hold leg, otherwise require a plain leading asset.
    matches = re.findall(r"(?:买入|继续持有|持有|建仓)\s+" + ASSET_PATTERN, target)
    if matches:
        return matches[-1]
    match = re.match("^" + ASSET_PATTERN, target)
    return match.group(1) if match else None


def _bold_holding(line):
    return re.sub(r"((?:当时)?影子持仓[:：]\s*)(\d{6}(?:\s+[^\s|()（）,，;；/]+)?)",
                  r"\1**\2**", line)


def shadow_markdown(line, historical=False, unavailable=False):
    """影子建议单独展示，不将虚拟目标解释为实盘买入指令。"""
    holding, advice = _shadow_advice(line)
    if historical:
        holding = holding.replace("影子持仓:", "当时影子持仓:")
    result = ["- " + _bold_holding(holding)] if holding else []
    if advice is None or unavailable:
        return result
    target = _target_asset(advice)
    if not target:
        return result
    reason = re.split(r"\s*\|\s*", advice, maxsplit=1)
    reason = reason[1] if len(reason) == 2 else ""
    label = "历史影子目标: " if historical else "影子建议标的: "
    actions = re.findall(r"(买入|继续持有|持有|建仓)\s+" + ASSET_PATTERN,
                         re.split(r"\s*\|\s*", advice, maxsplit=1)[0])
    action = actions[-1][0] + " " if actions and not historical else ""
    result += ["", label + action + "**" + target + "**" + ("（非当前操作指令）" if historical else "")]
    if reason:
        result += ["", "> " + reason]
    return result


def _version(label):
    match = re.fullmatch(r"(?:(?:影子|主推送)\s*)?(V12-R2|V9\.2\+?|V10-H)", label.strip().replace("＋", "+"), re.I)
    return match.group(1).upper() if match else None


def _version_sections(lines):
    """Allowlisted saved-text sections only; never infer a version from targets."""
    sections, current = {}, None
    for line in lines:
        value = line.strip()
        header = re.match(r"【([^】]+)】", value)
        if header:
            version = _version(header.group(1))
            current = {"lines": [], "failed": False} if version else None
            if version:
                sections[version] = current
            continue
        failure = re.search(r"(?:影子|主推送)\s*(V12-R2|V9\.2\+?|V10-H)(?![\w.+-]).*计算失败", value, re.I)
        if failure:
            version = failure.group(1).upper()
            current = {"lines": ["信号状态: 本次无有效建议，计算失败", "数据说明: " + value], "failed": True}
            sections[version] = current
            continue
        if re.fullmatch(r"[-=]{3,}", value):
            current = None
            continue
        if current is not None and (value.startswith(("QVIX", "信号状态:", "数据截止:", "行情时间:",
                "策略规则:", "数据说明:", "跟踪说明:", "抄底三口并集:", "抄底规则:", "换仓动作:", "建议:", "建议："))
                or "影子持仓" in value or "旧口径净值" in value):
            current["lines"].append(value)
    return sections


def _section_state(version, section, info, now):
    lines = section['lines'] if section else []
    status = " ".join(line for line in lines if line.startswith("信号状态:"))
    failed = bool(section and section["failed"]) or bool(re.search(r"计算失败|无有效建议|暂停虚拟成交", status))
    pending = bool(re.search(r"无有效信号|等待首次生成", status))
    targets = [_target_asset(_shadow_advice(line)[1]) for line in lines]
    unavailable = failed or pending or not any(targets)
    block_dates = [match.group(1) for line in lines for match in
                   [re.match(r"数据截止[:：]\s*(\d{4}-\d{2}-\d{2})", line)] if match]
    historical = (not info["actionable"] or "历史" in status or "尚未启动" in status
                  or any(day != info["date"] for day in block_dates))
    if version == PRIMARY_VERSION:
        # The new primary has no legacy date-only cards. Do not promote an
        # undated or individually stale main card using another version's time.
        stamps = [match.group(1) for line in lines for match in
                  [re.search(r"(?:行情|估值)时间[:：]\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})",line)] if match]
        if not block_dates or not stamps:
            historical = True
        for value in stamps:
            try:
                moment = datetime.strptime(value,'%Y-%m-%d %H:%M:%S')
                if value[:10] != info['date'] or not -5 <= (now-moment).total_seconds() <= 300:
                    historical = True
            except (TypeError,ValueError):
                historical = True
    return dict(lines=lines,failed=failed,unavailable=unavailable,historical=historical,block_dates=block_dates)


def _section_markdown(version, section, info, now):
    primary = version == PRIMARY_VERSION
    heading = "**主推送 V12-R2**（独立虚拟跟踪，不自动下单）" if primary else "**影子 %s**(虚拟跟踪不下单) · 对照" % version
    result = ["", "---", heading, ""]
    if not section or not section["lines"]:
        return result + ["- 信号状态: 尚无有效信号；等待首次生成", "- 不沿用其他版本目标或补记历史交易"]
    state = _section_state(version,section,info,now)
    lines,failed,unavailable,historical,block_dates = (state[k] for k in ('lines','failed','unavailable','historical','block_dates'))
    if unavailable:
        result += ["- 信号状态: 本次无有效建议，计算失败" if failed else "- 信号状态: 尚无有效信号；等待首次生成"]
    elif historical:
        result += ["- 本版本为历史记录；非当前操作指令"]
    if not block_dates and info["date"]:
        result += ["- 数据截止: %s（保存文本日期）" % info["date"]]
    for line in lines:
        if line.startswith('换仓动作:'):
            if unavailable:
                continue
            result += [('- ' + line.replace('换仓动作:', '历史虚拟换仓记录:') + '（非当前操作指令）')
                       if historical else '- ' + highlight_advice(line), '']
            continue
        if unavailable and line.startswith("信号状态:"):
            # Preserve specific failure details, but do not leave a conflicting
            # stale 'normal/valid' status beside the unavailable label.
            if failed:
                result += ["- " + line]
            continue
        rendered = shadow_markdown(line, historical=historical, unavailable=unavailable)
        if primary:
            rendered = [value.replace('影子建议标的:', '主推送标的:').replace('历史影子目标:', '历史主推送目标:')
                        for value in rendered]
        result += rendered + [""]
    return result


def _summary_rows(sections, info, now, versions=VERSIONS):
    """At-a-glance table rows derived from the SAME allowlist-parsed sections.

    Display only: rows never promote a stale/failed version into an actionable
    target — unavailable versions show dashes, historical ones are labeled and
    keep their original reason, mirroring the detailed cards below.
    """
    rows = []
    for version in versions:
        label = "**V12-R2(主)**" if version == PRIMARY_VERSION else version
        section = sections.get(version)
        state = _section_state(version, section, info, now)
        lines = section["lines"] if section else []
        advice = next((a for _h, a in (_shadow_advice(line) for line in lines) if a), None)
        if state["unavailable"]:
            rows.append((label, "—", "—", "本次无有效建议，计算失败" if state["failed"]
                         else "尚无有效信号；等待首次生成"))
            continue
        target = _target_asset(advice) if advice else None
        if not target:
            rows.append((label, "—", "—", "尚无有效信号；等待首次生成"))
            continue
        parts = re.split(r"\s*\|\s*", advice, maxsplit=1)
        reason = (parts[1] if len(parts) == 2 else "").replace("|", "/").replace("\n", " ").strip()
        reason = reason[:27] + "…" if len(reason) > 28 else reason
        if state["historical"]:
            rows.append((label, "历史", "**" + target + "**",
                         (reason + "；" if reason else "") + "历史记录，非当前操作指令"))
            continue
        first = parts[0]
        if any(line.startswith("换仓动作:") for line in lines):
            action = "换仓"
        elif re.search(r"(?:买入|建仓)\s+" + ASSET_PATTERN, first):
            action = "买入"
        else:
            action = "持有"
        rows.append((label, action, "**" + target + "**", reason))
    return rows


def build_markdown(text, query=False, now=None, notices=None, detail=None, comparisons=False):
    """Main V12-R2 by default. Explicit offline comparison never re-runs models."""
    now = now or store.now_local()
    lines = text.splitlines()
    title = next((l.strip() for l in lines if "动量轮动信号" in l), "动量轮动信号")
    info = store.signal_info(text, now=now)
    date = info["date"]
    historical = not info["actionable"]
    sections = _version_sections(lines)
    primary = _section_state(PRIMARY_VERSION,sections.get(PRIMARY_VERSION),info,now)
    prem = [l.strip() for l in lines if (re.match(r"\s*\d{6}\s+", l) and "溢价" in l)
            or l.strip().startswith("QDII 溢价:")]
    status_note = (("⚠️ **%s**" if historical else "✅ %s") % info["note"])
    if not historical and primary['unavailable']:
        status_note = "⚠️ **主推送本次无有效建议**"
    elif not historical and primary['historical']:
        status_note = "⚠️ **主推送未通过当前时效核验**；仅查看历史记录"
    md = ["### 📊 %s" % title, "",
          status_note, ""]
    md += _headline(sections, info, now)
    md += ["", "行情时间: %s" % (info["quote_time"] or "未记录")]
    if primary['unavailable']:
        md += ["", "⚠️ **主推送本次无有效建议**；详见下方卡片。"]
    elif primary['historical']:
        md += ["", "⚠️ 主版本当前仅可查看历史记录，非当前操作指令。"]
    for notice in notices or []:
        md += ["", "⚠️ " + notice]
    for item in prem:
        md += ["", item if item.startswith("QDII ") else "QDII " + item]
    if detail:
        md += [""] + detail
    display = VERSIONS
    if comparisons:
        display = (PRIMARY_VERSION, "V9.2", "V9.2+", "V10-H")
        md += ["", "| 版本 | 建议 | 目标 | 原因 |", "|---|---|---|---|"]
        for label,action,target,reason in _summary_rows(sections,info,now,display):
            md.append("| %s | %s | %s | %s |" % (label,action,target,reason or "—"))
    for version in display:
        md += _section_markdown(version, sections.get(version), info, now)
    md += ["", "---"]
    versions = "主推送 V12-R2"
    if query:
        md += ["最近保存信号 · 14:50开始生成，须同时核对行情时间与信号状态",
               "_行情日期 %s · %s_" % (date or "未知", versions),
               "", "📈 动量跟踪网页: http://120.26.67.168:8081/"]
    else:
        md += ["⏰ 仅在14:50–14:55且对应版本信号有效时参考；过期不补追" if not historical else "历史记录仅供查看，不补追过期信号",
               "_行情日期 %s · %s_" % (date or "未知", versions)]
    return "\n".join(md), date


def is_current_signal(text, today):
    """Legacy date-only helper; actual sending uses store.signal_info freshness."""
    dates = re.search(r"生成\s+(\d{4}-\d{2}-\d{2}).*数据截止\s+(\d{4}-\d{2}-\d{2})", text)
    return bool(dates and dates.group(1) == dates.group(2) == today)


def _query_status(directory, filename, notices):
    """Status sidecars are observations, never substitutes for the journal."""
    try:
        value = store.read_json(os.path.join(directory, filename), {})
        if not isinstance(value, dict):
            raise ValueError("Status record must be an object")
        if value:
            allowed = (("running", "ready", "failed") if filename == "generation_status.json"
                       else ("pending", "sending", "sent", "failed", "uncertain", "expired"))
            if value.get("status") not in allowed:
                raise ValueError("Unknown status")
            for field in ("date", "signal_id"):
                if field in value and not isinstance(value[field], str):
                    raise ValueError("Malformed status field")
            if filename == "generation_status.json" and not value.get("date"):
                raise ValueError("Generation date missing")
            if filename == "delivery.json":
                if not value.get("signal_id"):
                    raise ValueError("Delivery identity missing")
                if ("attempts" in value and (not isinstance(value["attempts"], list)
                        or not all(isinstance(attempt, dict) for attempt in value["attempts"]))):
                    raise ValueError("Malformed delivery attempts")
        return value
    except Exception:
        # Do not leak file contents, private paths or exception URLs into a
        # bot response. A damaged receipt cannot count as confirmed delivery.
        notices.append("生成状态记录损坏或无法读取；当前无法核验生成任务状态"
                       if filename == "generation_status.json"
                       else "推送回执记录损坏或无法读取；无法确认自动推送是否送达")
        return None


def _target_attempts(receipt, index):
    """某群的全部尝试记录; 旧格式回执的 attempt 没有 target 字段, 归属主群(1)。"""
    return [a for a in receipt.get("attempts", []) if a.get("target", 1) == index]


def _target_delivered(receipt, index):
    return any(a.get("status") == "sent" and a.get("errcode") == 0
               for a in _target_attempts(receipt, index))


def render_saved_query(path=LATEST, now=None, comparisons=False):
    """Read-only query with explicit freshness and delivery/generation status."""
    now = now or store.now_local()
    directory = os.path.dirname(os.path.abspath(path))
    notices = []
    generation = _query_status(directory, "generation_status.json", notices)
    receipt = _query_status(directory, "delivery.json", notices)
    today = now.strftime("%Y-%m-%d")
    if generation and generation.get("date") == today and generation.get("status") in ("failed", "running"):
        notices.append("今日信号生成%s；请核对下方数据日期，不沿用旧买入建议" % (
            "失败" if generation["status"] == "failed" else "尚未完成"))
        if isinstance(generation.get("diagnostic"), dict):
            detail = diagnostics.clean_detail(generation["diagnostic"])
            causes = detail.get("causes", [])
            main_cause = next((value for value in causes if value["phase"] == "input.view"),
                              causes[0] if causes else detail)
            notices.append("生成诊断 [%s]: %s" % (main_cause["phase"],
                diagnostics.safe_message(main_cause["message"], 300)))
    try:
        text, journal = store.load_saved(directory)
        signal_id = journal["signal_id"] if journal else store.digest(text)
        if receipt is None:
            pass  # The independent sidecar warning above remains visible.
        elif receipt.get("signal_id") == signal_id:
            if receipt.get("status") != "sent":
                notices.append("这份信号的自动推送尚未确认送达（%s）" % receipt.get("status", "未知"))
                total = receipt.get("targets_total")
                if isinstance(total, int) and total > 1:
                    confirmed = len({a.get("target") for a in receipt.get("attempts", [])
                                     if a.get("status") == "sent" and a.get("errcode") == 0} - {None})
                    notices.append("推送目标共 %d 个群，已确认送达 %d 个" % (total, confirmed))
        elif store.signal_info(text, now)["actionable"]:
            notices.append("这份信号尚无自动推送成功记录")
        state = ((journal or {}).get("account_states") or {}).get(store.PRIMARY_ACCOUNT)
        detail = store.momentum_detail(state, _names())
        return build_markdown(text, query=True, now=now, notices=notices, detail=detail, comparisons=comparisons)[0]
    except Exception:
        return "\n\n".join(["⚠️ 信号记录缺失或校验失败，当前没有可用操作建议，请检查生成任务。"]
                           + ["⚠️ " + notice for notice in notices])


def main(directory=None, now=None, attempts=3, sleeper=None, max_per_run=1):
    directory = directory or SIGNAL_DIR
    fixed_now = now
    current_time = lambda: fixed_now or store.now_local()
    sleeper = sleeper or time.sleep
    try:
        with store.file_lock(os.path.join(directory, "delivery.lock")):
            text, journal = store.load_saved(directory)
            signal_id = journal["signal_id"] if journal else store.digest(text)
            receipt_path = os.path.join(directory, "delivery.json")
            previous = store.read_json(receipt_path, {})
            if previous.get("signal_id") == signal_id and previous.get("status") == "sent":
                print("钉钉推送: 此信号已确认送达，跳过重复发送")
                return 0
            receipt = previous if previous.get("signal_id") == signal_id else dict(
                schema=1, signal_id=signal_id, date=store.signal_info(text, current_time())["date"],
                status="pending", attempts=[])
            if not store.signal_info(text, current_time())["actionable"]:
                receipt.update(status="expired", updated_at=current_time().isoformat())
                store.atomic_json(receipt_path, receipt)
                print("钉钉推送停止: 当前没有有效执行窗口内的新鲜信号")
                return 1
            try:
                targets = load_targets()
                if not targets:
                    raise ValueError("WebhookNotConfigured")
            except Exception as exc:
                receipt.update(status="failed", error="LocalDeliveryConfigurationUnavailable",
                               updated_at=current_time().isoformat())
                store.atomic_json(receipt_path, receipt)
                print("钉钉推送失败: 本机发送配置缺失或不可读（%s）" % type(exc).__name__)
                return 1
            receipt["targets_total"] = len(targets)
            sent_this_run = 0
            while sent_this_run < max_per_run:
                pending = [i for i in range(1, len(targets) + 1)
                           if not _target_delivered(receipt, i)
                           and len(_target_attempts(receipt, i)) < attempts]
                if not pending:
                    # 状态曾中断(如进程被杀)但逐群记录显示已全部送达: 补记汇总状态。
                    if all(_target_delivered(receipt, i) for i in range(1, len(targets) + 1)):
                        receipt.update(status="sent", confirmed_at=current_time().isoformat(),
                                       updated_at=current_time().isoformat())
                        store.atomic_json(receipt_path, receipt)
                        print("钉钉推送: 成功（已记录送达状态，%d 个群）" % len(targets))
                        return 0
                    break
                if not store.signal_info(text, current_time())["actionable"]:
                    receipt["status"] = "expired"
                    break
                deadline = current_time().replace(hour=14, minute=55, second=0, microsecond=0)
                remaining = (deadline - current_time()).total_seconds()
                if remaining < 10:
                    receipt["status"] = "expired"
                    break
                state = ((journal or {}).get("account_states") or {}).get(store.PRIMARY_ACCOUNT)
                info = store.signal_info(text, current_time())
                sections = _version_sections(text.splitlines())
                md, date = build_markdown(text, now=current_time(),
                                          detail=store.momentum_detail(state, _names()))
                big_title, big_md = _big_action(sections, info, current_time())
                if receipt["attempts"]:
                    notice = "⚠️ 同一信号补发；如已操作，请勿重复下单。"
                    md = notice + "\n\n" + md
                    big_md = notice + "\n\n" + big_md
                primary = _section_state(PRIMARY_VERSION, sections.get(PRIMARY_VERSION),
                                         info, current_time())
                title = ("动量主推 V12-R2 %s" if not primary['unavailable'] and not primary['historical']
                         else "动量 V12-R2待核验 %s") % date
                # 每次推送发两条: 完整版 + 极简大字版(只回答买什么)。
                # 一次运行最多一批, 同一批群发到所有未送达群, 单群失败不阻断其他群。
                payloads = [(title, md), (big_title, big_md)]
                sent_this_run += 1
                receipt.update(status="sending", updated_at=current_time().isoformat())
                store.atomic_json(receipt_path, receipt)
                # Persist each acknowledged part before starting the next.
                # Groups run concurrently; a slow or invalid route cannot starve the others.
                lock = threading.Lock()
                jobs = []
                for index in pending:
                    previous_parts = _target_attempts(receipt,index)
                    parts = [dict(status="pending") for _ in payloads]
                    for prior in previous_parts:
                        for j,part in enumerate(prior.get('parts',[])[:len(parts)]):
                            if part.get('errcode')==0:
                                parts[j] = dict(errcode=0,carried=True)
                    attempt = dict(started_at=current_time().isoformat(),status="sending",
                                   target=index,parts=parts)
                    receipt["attempts"].append(attempt)
                    jobs.append(attempt)
                store.atomic_json(receipt_path,receipt)

                def send_group(attempt):
                    webhook, secret = targets[attempt['target']-1]
                    parts = attempt['parts']
                    for j,(part_title,part_md) in enumerate(payloads):
                        if parts[j].get('errcode')==0:
                            continue
                        if j and not parts[0].get('carried'):
                            left = (deadline-current_time()).total_seconds()
                            sleeper(min(5,max(0,left-8)))
                        try:
                            left = (deadline-current_time()).total_seconds()
                            if left<=1 or not store.signal_info(text,current_time())['actionable']:
                                raise TimeoutError("expired")
                            body = json.dumps({"msgtype":"markdown","markdown":{
                                "title":part_title,"text":part_md if secret else _ensure_keyword(part_md)}},
                                ensure_ascii=False).encode("utf-8")
                            url = signed_url(webhook,secret) if secret else webhook
                            req = urllib.request.Request(url,data=body,headers={"Content-Type":"application/json"})
                            with urllib.request.urlopen(req,timeout=min(8,left-1)) as response:
                                code = json.loads(response.read(65537).decode("utf-8")).get("errcode")
                            result = dict(errcode=code) if type(code) is int else dict(error='InvalidResponse')
                        except Exception as exc:
                            result = dict(error=type(exc).__name__)
                        with lock:
                            parts[j] = result
                            receipt['updated_at'] = current_time().isoformat()
                            store.atomic_json(receipt_path,receipt)
                    with lock:
                        if all(p.get('errcode')==0 for p in parts):
                            attempt.update(status='sent',errcode=0)
                        elif any('error' in p for p in parts):
                            attempt.update(status='uncertain')
                        else:
                            attempt.update(status='rejected',errcode=next(
                                (p['errcode'] for p in parts if p.get('errcode')),None))
                        receipt['updated_at'] = current_time().isoformat()
                        store.atomic_json(receipt_path,receipt)

                with ThreadPoolExecutor(max_workers=min(8,len(jobs))) as executor:
                    list(executor.map(send_group,jobs))
                if all(_target_delivered(receipt, i) for i in range(1, len(targets) + 1)):
                    receipt.update(status="sent", confirmed_at=current_time().isoformat())
                    store.atomic_json(receipt_path, receipt)
                    print("钉钉推送: 成功（已记录送达状态，%d 个群）" % len(targets))
                    return 0
                receipt["status"] = ("uncertain" if any(a.get("status") == "uncertain"
                                                        for a in receipt["attempts"]) else "failed")
                store.atomic_json(receipt_path, receipt)
                if sent_this_run < max_per_run and any(
                        not _target_delivered(receipt, i) and len(_target_attempts(receipt, i)) < attempts
                        for i in range(1, len(targets) + 1)):
                    sleeper(2 * max(len(_target_attempts(receipt, i)) for i in range(1, len(targets) + 1)))
            store.atomic_json(receipt_path, receipt)
            print("钉钉推送未确认成功（%s）；已保存失败记录" % receipt["status"])
            return 1
    except BlockingIOError:
        print("钉钉推送: 另一个发送任务正在执行")
        return 1
    except Exception as exc:
        print("钉钉推送失败: %s" % type(exc).__name__)
        return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", default=SIGNAL_DIR)
    parser.add_argument("--compare-only",action="store_true",help="打印历史四版对照，不发消息")
    args=parser.parse_args()
    if args.compare_only:
        print(render_saved_query(os.path.join(args.directory,"latest.txt"),comparisons=True))
    else:
        raise SystemExit(main(directory=args.directory))
