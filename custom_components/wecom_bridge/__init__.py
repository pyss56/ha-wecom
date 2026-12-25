#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HA 助手（WeCom Bridge）：企业微信自建应用与 Home Assistant 的通用双向通道。

出站（HA → 企微）：
  - notify.wecom_bridge 通知平台，任何自动化可调用
  - wecom_bridge.send_message / send_text / send_markdown / send_image / send_news
  - wecom_bridge.upload_image（上传图片返回可外链 URL）

入站（企微 → HA）：
  - /api/wecom_bridge/callback 回调视图，验签解密后：
      * fire wecom_bridge_message / wecom_bridge_event 事件，供任意自动化订阅
      * 若安装 afu_scale 则调用其 handle_wecom_command 服务获取被动回复文本（可选契约）

本集成不含任何体脂秤业务，凭据/绑定/推送文案均在业务集成内。
"""
import base64
import logging
import time
import xml.etree.ElementTree as ET

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.components.http import HomeAssistantView
import voluptuous as vol

from .const import (
    DOMAIN, CONF_CORP_ID, CONF_CORP_SECRET, CONF_AGENT_ID, CONF_TOKEN,
    CONF_ENCODING_AES_KEY, CONF_API_BASE_URL, CONF_TO_USER,
    DEFAULT_API_BASE_URL, DEFAULT_TO_USER, CALLBACK_PATH,
    EVENT_INBOUND_MESSAGE, EVENT_INBOUND_EVENT,
    SERVICE_SEND_MESSAGE, SERVICE_SEND_TEXT, SERVICE_SEND_MARKDOWN,
    SERVICE_SEND_IMAGE, SERVICE_SEND_NEWS, SERVICE_UPLOAD_IMAGE,
)
from .wecom import WeComClient, WXBizMsgCrypt, build_reply_xml, build_encrypted_reply_xml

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
SEND_NEWS_SCHEMA = vol.Schema({
    vol.Required("articles"): list,
    vol.Optional("to_user"): cv.string,
})
UPLOAD_IMAGE_SCHEMA = vol.Schema({
    vol.Required("image_b64"): cv.string,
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

    hub = BridgeHub(hass, client, crypt, entry)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = hub

    hass.http.register_view(WeComCallbackView(hub))
    await hass.config_entries.async_forward_entry_setups(entry, ["notify"])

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

    async def _send_news(call):
        return await hub.async_send_news(call.data["articles"], call.data.get("to_user"))

    async def _upload_image(call):
        try:
            raw = base64.b64decode(call.data["image_b64"])
        except Exception as err:  # noqa: BLE001
            return {"ok": False, "error": f"base64 解码失败: {err}"}
        url = await hub.async_upload_img(raw)
        return {"ok": True, "url": url}

    hass.services.async_register(DOMAIN, SERVICE_SEND_MESSAGE, _send_message, SEND_MESSAGE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SEND_TEXT, _send_text, SEND_TEXT_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SEND_MARKDOWN, _send_markdown, SEND_MARKDOWN_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SEND_IMAGE, _send_image, SEND_IMAGE_SCHEMA)
    hass.services.async_register(
        DOMAIN, SERVICE_SEND_NEWS, _send_news, SEND_NEWS_SCHEMA,
        supports_response=SupportsResponse.ONLY)
    hass.services.async_register(
        DOMAIN, SERVICE_UPLOAD_IMAGE, _upload_image, UPLOAD_IMAGE_SCHEMA,
        supports_response=SupportsResponse.ONLY)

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
    """通用企微通道：凭据、发送、回调验签解密与事件广播。"""

    def __init__(self, hass, client, crypt, entry):
        self.hass = hass
        self.client = client
        self.crypt = crypt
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

    async def async_upload_img(self, data: bytes) -> str:
        return await self._call(self.client.upload_img, data, "trend.png")

    async def async_handle_inbound(self, msg):
        """处理解密后的入站消息，返回加密回复 XML（或空串）。

        通道只负责 fire 事件；被动回复文本由可选业务集成（afu_scale）通过
        handle_wecom_command 服务提供，通道不 import 任何业务代码。
        """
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
            reply = ""
            if self.hass.services.has_service("afu_scale", "handle_wecom_command"):
                try:
                    resp = await self.hass.services.async_call(
                        "afu_scale", "handle_wecom_command",
                        {"content": content, "from_user": from_user},
                        blocking=True, return_response=True,
                    )
                    reply = (resp or {}).get("reply", "")
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("调用 afu_scale.handle_wecom_command 失败: %s", err)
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
            msg = parse_wecom_xml(plain_xml)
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


def parse_wecom_xml(xml_str):
    root = ET.fromstring(xml_str)
    return {child.tag: child.text for child in root}
