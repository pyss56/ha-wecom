#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HA 助手（WeCom Bridge）：企业微信自建应用与 Home Assistant 的双向通道。

出站（HA → 企微）：
  - notify.wecom_bridge 通知平台，任何自动化可调用
  - wecom_bridge.send_message / send_text / send_markdown / send_image 服务

入站（企微 → HA）：
  - /api/wecom_bridge/callback 回调视图，验签解密后：
      * 体脂秤业务指令（绑定/异议/状态）由内置 ScaleStore 处理并加密回复
      * 其它消息 fire wecom_bridge_message 事件，供任意自动化订阅
      * 事件消息 fire wecom_bridge_event 事件

体脂秤测量推送（迁入 HA 原生）：监听最近测量时间变化，按绑定推送趋势图（PNG）+ 文字摘要。
"""
import logging
import time
import xml.etree.ElementTree as ET

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.components.http import HomeAssistantView
import voluptuous as vol

from .const import (
    DOMAIN, CONF_CORP_ID, CONF_CORP_SECRET, CONF_AGENT_ID, CONF_TOKEN,
    CONF_ENCODING_AES_KEY, CONF_API_BASE_URL, CONF_TO_USER,
    DEFAULT_API_BASE_URL, DEFAULT_TO_USER, CALLBACK_PATH,
    EVENT_INBOUND_MESSAGE, EVENT_INBOUND_EVENT,
    SERVICE_SEND_MESSAGE, SERVICE_SEND_TEXT, SERVICE_SEND_MARKDOWN, SERVICE_SEND_IMAGE,
    SERVICE_PUSH_LATEST, SERVICE_GET_BINDINGS, SERVICE_SET_BINDINGS,
    EID_MEASURE_TIME, STORE_KEY_PERSONS,
)
from .wecom import WeComClient, WXBizMsgCrypt, build_reply_xml, build_encrypted_reply_xml
from . import chart, scale

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SEND_MESSAGE_SCHEMA = vol.Schema({
    vol.Required("message"): cv.string,
    vol.Optional("title"): cv.string,
    vol.Optional("msgtype", default="text"): vol.In(["text", "markdown", "textcard"]),
    vol.Optional("to_user"): cv.string,
    vol.Optional("url"): cv.string,
})
SEND_TEXT_SCHEMA = vol.Schema({
    vol.Required("message"): cv.string,
    vol.Optional("to_user"): cv.string,
})
SEND_MARKDOWN_SCHEMA = vol.Schema({
    vol.Required("message"): cv.string,
    vol.Optional("to_user"): cv.string,
})
SEND_IMAGE_SCHEMA = vol.Schema({
    vol.Required("media_id"): cv.string,
    vol.Optional("to_user"): cv.string,
})
PUSH_LATEST_SCHEMA = vol.Schema({
    vol.Optional("person"): cv.string,
    vol.Optional("to_user"): cv.string,
})
GET_BINDINGS_SCHEMA = vol.Schema({})
SET_BINDINGS_SCHEMA = vol.Schema({
    vol.Required("bindings"): dict,
    vol.Optional("persons"): list,
})


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    data = {**entry.data, **entry.options}
    client = WeComClient(
        corp_id=data[CONF_CORP_ID],
        corp_secret=data[CONF_CORP_SECRET],
        agent_id=data[CONF_AGENT_ID],
        to_user=data.get(CONF_TO_USER, DEFAULT_TO_USER),
        api_base_url=data.get(CONF_API_BASE_URL, DEFAULT_API_BASE_URL),
    )
    crypt = WXBizMsgCrypt(
        data[CONF_TOKEN], data[CONF_ENCODING_AES_KEY], data[CONF_CORP_ID]
    )
    store = scale.ScaleStore(hass)
    await store.async_load()

    hub = BridgeHub(hass, client, crypt, store, entry)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = hub

    # 注册回调视图
    hass.http.register_view(WeComCallbackView(hub))
    # 注册通知平台
    await hass.config_entries.async_forward_entry_setups(entry, ["notify"])

    # 注册通用服务
    async def _send_message(call):
        msgtype = call.data["msgtype"]
        to_user = call.data.get("to_user")
        if msgtype == "markdown":
            return await hub.async_send_markdown(call.data["message"], to_user)
        if msgtype == "textcard":
            return await hub.async_send_text_card(
                call.data.get("title", "通知"), call.data["message"],
                call.data.get("url", ""), to_user)
        return await hub.async_send_text(call.data["message"], to_user)

    async def _send_text(call):
        return await hub.async_send_text(call.data["message"], call.data.get("to_user"))

    async def _send_markdown(call):
        return await hub.async_send_markdown(call.data["message"], call.data.get("to_user"))

    async def _send_image(call):
        return await hub.async_send_image(call.data["media_id"], call.data.get("to_user"))

    hass.services.async_register(DOMAIN, SERVICE_SEND_MESSAGE, _send_message, SEND_MESSAGE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SEND_TEXT, _send_text, SEND_TEXT_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SEND_MARKDOWN, _send_markdown, SEND_MARKDOWN_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SEND_IMAGE, _send_image, SEND_IMAGE_SCHEMA)

    async def _push_latest(call):
        return await hub.async_push_latest(
            person=call.data.get("person"),
            to_user=call.data.get("to_user"),
        )

    hass.services.async_register(
        DOMAIN, SERVICE_PUSH_LATEST, _push_latest,
        schema=PUSH_LATEST_SCHEMA, supports_response=SupportsResponse.ONLY)

    async def _get_bindings(call):
        return {
            "ok": True,
            "bindings": dict(hub.store.data.get("bindings", {})),
            "persons": list(hub.store.get_persons()),
        }

    async def _set_bindings(call):
        bindings = call.data.get("bindings") or {}
        if not isinstance(bindings, dict):
            return {"ok": False, "error": "bindings 必须是对象"}
        cleaned: dict[str, str] = {}
        for uid, person in bindings.items():
            u = str(uid).strip()
            p = str(person or "").strip()
            if u and p:
                cleaned[u] = p
        hub.store.data["bindings"] = cleaned
        persons = call.data.get("persons")
        if isinstance(persons, list):
            hub.store.data[STORE_KEY_PERSONS] = [
                str(x).strip() for x in persons if str(x).strip()
            ]
        await hub.store.async_save()
        return {"ok": True, "bindings": cleaned,
                "persons": list(hub.store.get_persons())}

    hass.services.async_register(
        DOMAIN, SERVICE_GET_BINDINGS, _get_bindings,
        schema=GET_BINDINGS_SCHEMA, supports_response=SupportsResponse.ONLY)
    hass.services.async_register(
        DOMAIN, SERVICE_SET_BINDINGS, _set_bindings,
        schema=SET_BINDINGS_SCHEMA, supports_response=SupportsResponse.ONLY)

    # 监听体脂秤测量事件
    entry.async_on_unload(hass.bus.async_listen(
        "state_changed", hub.async_on_state_changed))
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))

    _LOGGER.info("HA 助手已加载：agent_id=%s callback=/%s",
                 data[CONF_AGENT_ID], CALLBACK_PATH)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, ["notify"])
    if ok:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return ok


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


class BridgeHub:
    """出站发送与业务编排。"""

    def __init__(self, hass, client, crypt, store, entry):
        self.hass = hass
        self.client = client
        self.crypt = crypt
        self.store = store
        self.entry = entry

    async def _call(self, func, *args, **kwargs):
        """企微 HTTP 调用放线程池，避免阻塞 HA 事件循环。"""
        from functools import partial
        return await self.hass.async_add_executor_job(partial(func, *args, **kwargs))

    async def async_send_text(self, content, to_user=None):
        return await self._call(self.client.send_text, content, to_user=to_user)

    async def async_send_markdown(self, content, to_user=None):
        return await self._call(self.client.send_markdown, content, to_user=to_user)

    async def async_send_text_card(self, title, description, url, to_user=None):
        return await self._call(self.client.send_text_card, title, description, url, to_user=to_user)

    async def async_send_image(self, media_id, to_user=None):
        return await self._call(self.client.send_image, media_id, to_user=to_user)

    async def async_send_news(self, articles, to_user=None):
        return await self._call(self.client.send_news, articles, to_user=to_user)

    async def async_on_state_changed(self, event):
        """体脂秤最近测量时间变化时，从 afu_scale 独立库取最新快照并推送给绑定用户。"""
        ev = event.data
        if ev.get("entity_id") != EID_MEASURE_TIME:
            return
        new_state = ev.get("new_state")
        old_state = ev.get("old_state")
        new = getattr(new_state, "state", None)
        old = getattr(old_state, "state", None)
        if not new or new == old:
            return
        # 等同批体重/体脂等实体更新完成、afu_scale 写库完成
        import asyncio
        await asyncio.sleep(0.6)
        m = await scale.current_measurement(self.hass)
        if not m or not m.get("id") or m.get("weight") is None:
            return
        mid = m["id"]
        if mid == self.store.last_pushed_id():
            return
        # 仅当测量时间晚于上次已推送记录才推；避免删除/改归导致回退时重推旧记录。
        # 以库内记录时间为准，不信任实体旧值（可能残留异常时间戳）。
        def _parse_iso(v):
            try:
                from datetime import datetime as _dt
                return _dt.fromisoformat(str(v).replace("Z", "+00:00"))
            except Exception:  # noqa: BLE001
                return None
        last_dt, mid_dt = _parse_iso(self.store.last_pushed_id()), _parse_iso(mid)
        if last_dt is not None and mid_dt is not None and mid_dt <= last_dt:
            return
        person = m.get("person")
        targets = self.store.get_bindings_for_person(person) if person else []
        if not targets:
            _LOGGER.info("测量 %s %skg 无绑定用户或未识别，跳过", person, m["weight"])
            await self.store.set_last_pushed_id(m["id"])
            return
        await self._send_trend_push(m, targets)
        await self.store.set_last_pushed_id(m["id"])

    async def _send_trend_push(self, m, targets):
        """向 targets（企微 uid 列表）发送图文消息：趋势图主图 + 各维度文本区域。"""
        person = m.get("person")
        history = await scale.person_history(self.hass, person)
        # 画图只取近 30 天，但底部统计与文案区间需要近 365 天数据，因此多取一份长历史
        history_long = None
        try:
            history_long = await scale.person_history(self.hass, person, days=365)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("获取 365 天历史失败，仅用 30 天: %s", err)
        # 趋势图（体重 + BMI）渲染成 PNG，上传企微托管取图片 URL 后作为图文封面
        image_url = None
        try:
            png = await self.hass.async_add_executor_job(
                chart.render_trend_png, person, history_long or history)
            if png:
                image_url = await self._call(
                    self.client.upload_img, png, "trend.png")
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("趋势图生成/上传失败，降级为文字推送: %s", err)
        articles = scale.build_news_articles(m, history, history_long, image_url) if image_url else []
        content = scale.format_push(m, history, history_long)
        results = []
        for uid in targets:
            item = {"uid": uid}
            if articles:
                try:
                    res = await self.async_send_news(articles, to_user=uid)
                    item["news_errcode"] = res.get("errcode")
                    _LOGGER.info("图文推送给 %s(%s): errcode=%s",
                                 uid, person, res.get("errcode"))
                except Exception as err:  # noqa: BLE001
                    item["news_error"] = str(err)
                    _LOGGER.warning("图文推送给 %s 失败，降级文字: %s", uid, err)
            if "news_errcode" not in item or item["news_errcode"] != 0:
                res = await self.async_send_text(content, to_user=uid)
                item["text_errcode"] = res.get("errcode")
                _LOGGER.info("文字降级推送给 %s(%s): errcode=%s",
                             uid, person, res.get("errcode"))
            results.append(item)
        return {"image_url": image_url, "articles": articles,
                "results": results, "content": content}

    async def async_push_latest(self, person=None, to_user=None):
        """手动补发最近一次测量（默认按绑定推送）；不改变已推送游标。"""
        if person:
            resp = await scale._svc(self.hass, "get_history", {"person": person, "days": 30})
            rows = resp.get("measurements") or []
            m = rows[-1] if rows else None
        else:
            m = await scale.current_measurement(self.hass)
        if not m or not m.get("id") or m.get("weight") is None:
            return {"ok": False, "error": "no measurement"}
        person = m.get("person")
        targets = [to_user] if to_user else self.store.get_bindings_for_person(person)
        if not targets:
            return {"ok": False, "error": f"no binding for {person}"}
        res = await self._send_trend_push(m, targets)
        return {"ok": True, "person": person, "id": m.get("id"), **res}

    async def async_handle_inbound(self, msg):
        """处理解密后的入站消息，返回加密回复 XML（或空串）。"""
        from_user = msg.get("FromUserName", "")
        msg_type = msg.get("MsgType", "")
        content = msg.get("Content", "")
        create_time = msg.get("CreateTime", str(int(time.time())))
        nonce = msg.get("Nonce", "")
        to_user = msg.get("ToUserName", "")

        if msg_type == "event":
            self.hass.bus.async_fire(EVENT_INBOUND_EVENT, {
                "from_user": from_user, "event": msg.get("Event", ""),
                "key": msg.get("EventKey", ""), "raw": msg,
            })
            return ""

        if msg_type == "text":
            self.hass.bus.async_fire(EVENT_INBOUND_MESSAGE, {
                "from_user": from_user, "content": content, "raw": msg,
            })
            reply = await scale.handle_command(self.hass, self.store, content, from_user)
            if reply:
                reply_xml = build_reply_xml(from_user, to_user, reply, nonce, create_time)
                encrypt = await self.hass.async_add_executor_job(self.crypt.encrypt, reply_xml)
                return encrypt
        return None


class WeComCallbackView(HomeAssistantView):
    """企业微信回调视图：GET 验签、POST 解密分发。"""
    url = "/" + CALLBACK_PATH
    name = CALLBACK_PATH
    requires_auth = False

    def __init__(self, hub):
        self.hub = hub

    async def get(self, request):
        from aiohttp import web
        q = request.query
        crypt = self.hub.crypt
        try:
            plain = await self.hub.hass.async_add_executor_job(
                crypt.verify_url, q.get("msg_signature", ""),
                q.get("timestamp", ""), q.get("nonce", ""), q.get("echostr", ""))
            return web.Response(text=plain, content_type="text/plain")
        except Exception as err:
            _LOGGER.error("URL 验证失败: %s", err)
            return web.Response(text="verify failed", status=403)

    async def post(self, request):
        from aiohttp import web
        q = request.query
        timestamp = q.get("timestamp", "")
        nonce = q.get("nonce", "")
        try:
            body = await request.text()
            root = ET.fromstring(body)
            encrypted = root.findtext("Encrypt") or ""
            plain_xml = await self.hub.hass.async_add_executor_job(
                self.hub.crypt.decrypt, encrypted)
            msg = scale_parse_xml(plain_xml)
        except Exception as err:
            _LOGGER.error("解密回调失败: %s", err)
            return web.Response(text="", content_type="text/xml")

        _LOGGER.info("收到企微消息 from=%s type=%s",
                     msg.get("FromUserName"), msg.get("MsgType"))
        encrypt = await self.hub.async_handle_inbound(msg)
        if encrypt:
            sig = self.hub.crypt.get_signature(timestamp, nonce, encrypt)
            reply_xml = build_encrypted_reply_xml(encrypt, sig, timestamp, nonce)
            return web.Response(text=reply_xml, content_type="text/xml")
        return web.Response(text="", content_type="text/xml")


def scale_parse_xml(xml_str):
    root = ET.fromstring(xml_str)
    return {child.tag: child.text for child in root}
