#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""体脂秤业务（迁入 HA 原生）：绑定 / 异议 / 趋势推送。

- 测量真值与归属在 afu_scale 的独立 SQLite 库（afu_scale.db）；
- 本模块通过 afu_scale.* 服务读写测量与归属，只负责企微绑定与推送文案；
- Store 仅保存 bindings（企微 uid→人）、persons（称重人名单）与 objections（操作留痕）；
- 趋势文本为纯文本 + Unicode 方块走势条，微信 / 企业微信均可显示。
"""
import logging
import re
from datetime import datetime, timedelta, timezone

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    STORE_KEY, STORE_VERSION, STORE_KEY_PERSONS,
)

_LOGGER = logging.getLogger(__name__)

TZ = timezone(timedelta(hours=8))
BLOCKS = "▁▂▃▄▅▆▇█"
DOMAIN_SCALE = "afu_scale"


def help_text(persons):
    """按部署态称重人名单动态生成帮助说明。"""
    names = " / ".join(persons) if persons else "（未配置称重人）"
    return (
        "📏 HA 助手指令\n"
        f"• 绑定 {names} —— 绑定你的企微账号到称重人\n"
        "• 解绑 —— 解除绑定\n"
        "• 改归 XXX —— 最近一条测量归属有误，更正为 XXX\n"
        "• 忽略 —— 最近一条测量不计入统计\n"
        "• 删除 —— 删除最近一条测量（含体脂率等指标，不可撤销）\n"
        "• 撤销 —— 撤销最近一次改归/忽略\n"
        "• 状态 —— 查看绑定与最近一次测量\n"
        "• 帮助 —— 显示本说明"
    )


EMPTY_DATA = {"bindings": {}, "objections": [], STORE_KEY_PERSONS: [], "last_pushed_id": None}


class ScaleStore:
    """企微侧绑定与留痕存储（HA Store）。测量真值不在此，而在 afu_scale.db。"""

    def __init__(self, hass):
        self._store = Store(hass, STORE_VERSION, STORE_KEY)
        self.data = dict(EMPTY_DATA)

    async def async_load(self):
        loaded = await self._store.async_load()
        if isinstance(loaded, dict):
            self.data = {
                "bindings": loaded.get("bindings", {}),
                "objections": loaded.get("objections", []),
                STORE_KEY_PERSONS: loaded.get(STORE_KEY_PERSONS, []),
                "last_pushed_id": loaded.get("last_pushed_id"),
            }
        return self.data

    def get_persons(self):
        return self.data.get(STORE_KEY_PERSONS, [])

    async def async_save(self):
        await self._store.async_save(self.data)

    # ---- 绑定 ----
    def get_bindings_for_person(self, person):
        return [uid for uid, p in self.data["bindings"].items() if p == person]

    def get_binding(self, uid):
        return self.data["bindings"].get(uid)

    async def set_binding(self, uid, person):
        self.data["bindings"][uid] = person
        await self.async_save()

    async def remove_binding(self, uid):
        self.data["bindings"].pop(uid, None)
        await self.async_save()

    def last_pushed_id(self):
        return self.data.get("last_pushed_id")

    async def set_last_pushed_id(self, meas_id):
        self.data["last_pushed_id"] = meas_id
        await self.async_save()

    async def add_objection(self, meas_id, uid, action, detail):
        self.data["objections"].append({
            "id": meas_id, "uid": uid, "action": action, "detail": detail,
            "ts": datetime.now(TZ).isoformat(),
        })
        self.data["objections"] = self.data["objections"][-200:]
        await self.async_save()


async def _svc(hass: HomeAssistant, service: str, data: dict | None = None) -> dict:
    """调用 afu_scale 服务并取返回值。"""
    if not hass.services.has_service(DOMAIN_SCALE, service):
        _LOGGER.warning("afu_scale.%s 服务不可用", service)
        return {}
    try:
        resp = await hass.services.async_call(
            DOMAIN_SCALE, service, data or {}, blocking=True, return_response=True
        )
        return resp or {}
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("调用 afu_scale.%s 失败: %s", service, err)
        return {}


async def current_measurement(hass: HomeAssistant) -> dict:
    """从 afu_scale 独立库取最新一条测量快照。"""
    resp = await _svc(hass, "get_latest")
    return resp.get("measurement") or {}


async def person_history(hass: HomeAssistant, person: str, days: int = 30) -> dict:
    """从 afu_scale 独立库取某人近 days 天体重/体脂率快照序列。"""
    if not person:
        return {"weight": [], "body_fat": []}
    resp = await _svc(hass, "get_history", {"person": person, "days": days})
    weight, body_fat = [], []
    for m in resp.get("measurements", []):
        ts = m.get("ts")
        if not ts:
            continue
        try:
            dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone(TZ)
            tstr = dt.strftime("%Y-%m-%d %H:%M")
        except Exception:
            continue
        if m.get("weight") is not None:
            weight.append((tstr, round(float(m["weight"]), 2)))
        if m.get("body_fat") is not None:
            body_fat.append((tstr, round(float(m["body_fat"]), 2)))
    return {"weight": weight, "body_fat": body_fat}


def _fmt_time(iso_str):
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00")).astimezone(TZ)
        return dt.strftime("%Y-%m-%d %H:%M")
    except Exception:
        return str(iso_str)


def _series(history, key):
    out = []
    for ts, val in history.get(key, []):
        try:
            out.append((datetime.fromisoformat(ts), float(val)))
        except Exception:
            continue
    out.sort(key=lambda x: x[0])
    return out


def _sparkline(values, width=14):
    if not values:
        return ""
    if len(values) > width:
        idxs = [round(i * (len(values) - 1) / (width - 1)) for i in range(width)]
        vals = [values[i] for i in dict.fromkeys(idxs)]
    else:
        vals = values
    lo, hi = min(vals), max(vals)
    if hi - lo < 1e-6:
        return BLOCKS[3] * len(vals)
    return "".join(BLOCKS[min(7, int((v - lo) / (hi - lo) * 7.999))] for v in vals)


def _delta(vals):
    if len(vals) < 2:
        return ""
    d = vals[-1] - vals[-2]
    if abs(d) < 0.05:
        return "持平"
    return f"{'↑' if d > 0 else '↓'} {abs(d):.1f} 较上次"


def format_push(m, history):
    """纯文本趋势推送（微信 / 企业微信均可显示）"""
    w = _series(history, "weight")
    f = _series(history, "body_fat")
    wvals = [v for _, v in w]
    fvals = [v for _, v in f]
    lines = ["⚖️ 体脂秤新测量",
             f"称重人：{m.get('person') or '未识别'}　时间：{_fmt_time(m.get('id'))}", ""]
    if m.get("weight") is not None:
        d = _delta(wvals)
        lines.append(f"体重：{m['weight']:.1f} kg" + (f"（{d}）" if d else ""))
        spark = _sparkline(wvals)
        if spark and wvals:
            lines.append(f"近30天走势：{spark}　{min(wvals):.1f}~{max(wvals):.1f} kg（{len(wvals)}次）")
        lines.append("")
    if m.get("body_fat") is not None:
        d = _delta(fvals)
        lines.append(f"体脂率：{m['body_fat']:.1f}%" + (f"（{d}）" if d else ""))
        spark = _sparkline(fvals)
        if spark and fvals:
            lines.append(f"近30天走势：{spark}　{min(fvals):.1f}~{max(fvals):.1f}%")
        lines.append("")
    extras = []
    for key, label, unit in [("bmi", "BMI", ""), ("water", "水分率", "%"), ("muscle", "肌肉量", " kg")]:
        if m.get(key) is not None:
            extras.append(f"{label} {m[key]}{unit}")
    if extras:
        lines.append("　".join(extras))
        lines.append("")
    lines.append("如归属有误，回复「改归 XXX」或「忽略」；回复「删除」可删除本次记录，「撤销」可回退，「帮助」查看指令")
    return "\n".join(lines)


def _match_person(raw, persons):
    for p in persons:
        if raw.lower() == str(p).lower():
            return p
    return None


async def handle_command(hass: HomeAssistant, store: ScaleStore, content, uid):
    """处理入站文本指令，返回回复文本（空串表示不处理，交给自动化）。"""
    persons = store.get_persons()
    text = (content or "").strip()
    if not text:
        return ""

    m = re.fullmatch(r"绑定\s*([A-Za-z]+)", text)
    if m:
        person = _match_person(m.group(1), persons)
        if not person:
            return f"❌ 未知称重人，可选：{'/'.join(persons) if persons else '（未配置）'}"
        await store.set_binding(uid, person)
        return f"✅ 已绑定：{uid} → {person}，之后 {person} 的测量会推送给你"

    if text in ("解绑", "取消绑定"):
        await store.remove_binding(uid)
        return "✅ 已解除绑定"

    m = re.fullmatch(r"改归\s*([A-Za-z]+)", text)
    if m:
        person = _match_person(m.group(1), persons)
        if not person:
            return f"❌ 未知称重人，可选：{'/'.join(persons) if persons else '（未配置）'}"
        latest = await current_measurement(hass)
        if not latest or not latest.get("id"):
            return "⚠️ 暂无可更正的测量记录"
        res = await _svc(hass, "reassign", {"meas_id": latest["id"], "person": person})
        if not res.get("ok"):
            return "⚠️ 改归失败，请稍后重试"
        await store.add_objection(latest["id"], uid, "改归",
                                  f"{latest.get('person')} → {person}")
        return (f"✅ 已更正：{latest.get('weight')}kg 那次测量归 {person}"
                "（已重算该次指标与归属，回复「撤销」可回退）")

    if text in ("忽略", "不计入"):
        latest = await current_measurement(hass)
        if not latest or not latest.get("id"):
            return "⚠️ 暂无可忽略的测量记录"
        if latest.get("status") == "ignored":
            return "ℹ️ 最近一次测量已标记为忽略"
        res = await _svc(hass, "ignore", {"meas_id": latest["id"]})
        if not res.get("ok"):
            return "⚠️ 忽略失败，请稍后重试"
        await store.add_objection(latest["id"], uid, "忽略",
                                  f"原归属 {latest.get('person')}, {latest.get('weight')}kg")
        return f"✅ 已忽略最近一次测量（{latest.get('weight')}kg，原归属 {latest.get('person')}）"

    if text in ("删除", "删除记录"):
        latest = await current_measurement(hass)
        if not latest or not latest.get("id"):
            return "⚠️ 暂无可删除的测量记录"
        res = await _svc(hass, "delete", {"meas_id": latest["id"]})
        if not res.get("ok"):
            return "⚠️ 删除失败，请稍后重试"
        await store.add_objection(latest["id"], uid, "删除", "删除最近一条测量")
        # 删除后最新记录回退到上一条，同步去重游标避免旧记录被重新推送
        nxt = await current_measurement(hass)
        await store.set_last_pushed_id(nxt.get("id") if nxt else None)
        return (f"🗑️ 已删除最近一次测量（{latest.get('weight')}kg，"
                f"原归属 {latest.get('person') or '未识别'}，含体脂率等指标，不可撤销）")

    if text in ("撤销", "撤回", "undo"):
        res = await _svc(hass, "undo")
        if not res.get("ok"):
            return "ℹ️ 暂无可撤销的归属变更"
        row = res.get("measurement") or {}
        return f"✅ 已撤销，最近一次测量恢复为 {row.get('person') or '未识别'} {row.get('weight')}kg"

    if text in ("状态", "查询"):
        binding = store.get_binding(uid)
        bstr = f"已绑定 {binding}" if binding else "未绑定"
        latest = await current_measurement(hass)
        lstr = (f"最近测量：{latest.get('person') or '未识别'} {latest.get('weight')}kg "
                f"体脂 {latest.get('body_fat')}%（{latest.get('status')}）") if latest else "暂无测量记录"
        return f"📋 {bstr}\n{lstr}"

    if text in ("帮助", "?", "？", "help"):
        return help_text(persons)

    # 非指令文本：不接管，交给 HA 自动化
    return ""
