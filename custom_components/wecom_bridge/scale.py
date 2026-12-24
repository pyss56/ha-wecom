#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""体脂秤业务（迁入 HA 原生）：绑定 / 异议 / 趋势推送。

- 用 Home Assistant Store 持久化，替代原独立 SQLite；
- 用 recorder.history.get_significant_states 读取近 30 天历史，替代 HA REST 轮询；
- 趋势文本为纯文本 + Unicode 方块走势条，微信 / 企业微信均可显示。
"""
import logging
import re
from datetime import datetime, timedelta, timezone

from homeassistant.helpers.storage import Store
from homeassistant.components.recorder import history as rec_history

from .const import (
    STORE_KEY, STORE_VERSION, STORE_KEY_PERSONS,
    EID_MEASURE_TIME, EID_LAST_PERSON, EID_WEIGHT, EID_BODY_FAT, EID_BMI,
    EID_WATER, EID_MUSCLE, EID_IMPEDANCE,
)

_LOGGER = logging.getLogger(__name__)

TZ = timezone(timedelta(hours=8))
BLOCKS = "▁▂▃▄▅▆▇█"


def help_text(persons):
    """按部署态称重人名单动态生成帮助说明。"""
    names = " / ".join(persons) if persons else "（未配置称重人）"
    return (
        "📏 HA 助手指令\n"
        f"• 绑定 {names} —— 绑定你的企微账号到称重人\n"
        "• 解绑 —— 解除绑定\n"
        "• 改归 XXX —— 最近一条测量归属有误，更正为 XXX\n"
        "• 忽略 —— 最近一条测量不计入统计\n"
        "• 状态 —— 查看绑定与最近一次测量\n"
        "• 帮助 —— 显示本说明"
    )


EMPTY_DATA = {"bindings": {}, "measurements": [], "objections": [], STORE_KEY_PERSONS: []}


class ScaleStore:
    """体脂秤业务数据存储（HA Store）。"""

    def __init__(self, hass):
        self._store = Store(hass, STORE_VERSION, STORE_KEY)
        self.data = dict(EMPTY_DATA)

    async def async_load(self):
        loaded = await self._store.async_load()
        if isinstance(loaded, dict):
            self.data = {
                "bindings": loaded.get("bindings", {}),
                "measurements": loaded.get("measurements", []),
                "objections": loaded.get("objections", []),
                STORE_KEY_PERSONS: loaded.get(STORE_KEY_PERSONS, []),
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

    # ---- 测量 ----
    def latest_measurement(self):
        ms = self.data["measurements"]
        return ms[-1] if ms else None

    async def save_measurement(self, meas_id, person, weight, body_fat, bmi):
        """去重保存；返回 True 表示新测量。"""
        if any(m.get("id") == meas_id for m in self.data["measurements"]):
            return False
        self.data["measurements"].append({
            "id": meas_id, "person": person, "weight": weight,
            "body_fat": body_fat, "bmi": bmi, "status": "pending",
        })
        self.data["measurements"] = self.data["measurements"][-200:]
        await self.async_save()
        return True

    async def update_measurement(self, meas_id, **fields):
        for m in self.data["measurements"]:
            if m.get("id") == meas_id:
                m.update(fields)
                await self.async_save()
                return True
        return False

    async def add_objection(self, meas_id, uid, action, detail):
        self.data["objections"].append({
            "id": meas_id, "uid": uid, "action": action, "detail": detail,
            "ts": datetime.now(TZ).isoformat(),
        })
        await self.async_save()


def _num(hass, eid):
    st = hass.states.get(eid)
    if st is None:
        return None
    try:
        return round(float(st.state), 2)
    except (TypeError, ValueError):
        return None


def current_measurement(hass):
    st = hass.states.get(EID_MEASURE_TIME)
    return {
        "id": st.state if st else None,
        "person": hass.states.get(EID_LAST_PERSON).state
                  if hass.states.get(EID_LAST_PERSON) else "未知",
        "weight": _num(hass, EID_WEIGHT),
        "body_fat": _num(hass, EID_BODY_FAT),
        "bmi": _num(hass, EID_BMI),
        "water": _num(hass, EID_WATER),
        "muscle": _num(hass, EID_MUSCLE),
        "impedance": _num(hass, EID_IMPEDANCE),
    }


async def person_history(hass, person, days=30):
    """从 recorder 读取某人近 days 天体重/体脂率历史点（HA 2026.12 兼容）。"""
    if not person or not re.fullmatch(r"[A-Za-z0-9_-]+", str(person)):
        return {"weight": [], "body_fat": []}
    p = person.lower()
    eid_w = f"sensor.afu_ti_zhi_cheng_{p}_afu_{p}_ti_zhong"
    eid_f = f"sensor.afu_ti_zhi_cheng_{p}_afu_{p}_ti_zhi_lu"
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=days)
    out = {"weight": [], "body_fat": []}
    key_map = {eid_w: "weight", eid_f: "body_fat"}

    def _fetch():
        # recorder 同步访问 DB，须在 executor 中执行，避免阻塞事件循环
        return rec_history.get_significant_states(
            hass, start, now,
            entity_ids=list(key_map),
            include_start_time_state=False,
            significant_changes_only=False,
            no_attributes=True,
        )

    try:
        by_entity = await hass.async_add_executor_job(_fetch)
        for eid, key in key_map.items():
            last_val = None
            for s in by_entity.get(eid, []):
                state = s.state if hasattr(s, "state") else (s.get("state") if isinstance(s, dict) else None)
                try:
                    val = round(float(state), 2)
                except (TypeError, ValueError):
                    continue
                if val == last_val:
                    continue
                last_val = val
                lc = getattr(s, "last_changed", None) or (
                    s.get("last_changed") if isinstance(s, dict) else None) or now
                ts = lc.astimezone(TZ).strftime("%Y-%m-%d %H:%M")
                out[key].append((ts, val))
    except Exception as err:
        _LOGGER.warning("读取 %s 历史失败: %s", person, err)
    return out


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
             f"称重人：{m['person']}　时间：{_fmt_time(m['id'])}", ""]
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
    lines.append("如归属有误，回复「改归 XXX」或「忽略」，「帮助」查看指令")
    return "\n".join(lines)


def _match_person(raw, persons):
    for p in persons:
        if raw.lower() == str(p).lower():
            return p
    return None


async def handle_command(store, content, uid):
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
        latest = store.latest_measurement()
        if not latest:
            return "⚠️ 暂无可更正的测量记录"
        await store.update_measurement(latest["id"], status="reassigned", reported_person=person)
        await store.add_objection(latest["id"], uid, "改归", f"{latest['person']} → {person}")
        return (f"✅ 已记录异议：{latest['weight']}kg 那次测量更正归 {person}"
                "（原始记录保留，仅作更正标注）")

    if text in ("忽略", "不计入"):
        latest = store.latest_measurement()
        if not latest:
            return "⚠️ 暂无可忽略的测量记录"
        if latest["status"] == "ignored":
            return "ℹ️ 最近一次测量已标记为忽略"
        await store.update_measurement(latest["id"], status="ignored")
        await store.add_objection(latest["id"], uid, "忽略",
                                  f"原归属 {latest['person']}, {latest['weight']}kg")
        return f"✅ 已忽略最近一次测量（{latest['weight']}kg，原归属 {latest['person']}）"

    if text in ("状态", "查询"):
        binding = store.get_binding(uid)
        bstr = f"已绑定 {binding}" if binding else "未绑定"
        latest = store.latest_measurement()
        lstr = (f"最近测量：{latest['person']} {latest['weight']}kg "
                f"体脂 {latest['body_fat']}%（{latest['status']}）") if latest else "暂无测量记录"
        return f"📋 {bstr}\n{lstr}"

    if text in ("帮助", "?", "？", "help"):
        return help_text(persons)

    # 非指令文本：不接管，交给 HA 自动化
    return ""
