#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""notify.wecom_bridge 通知实体：任何 HA 自动化可直接调用。"""
import logging

from homeassistant.components.notify import NotifyEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    hub = next(iter(hass.data.get(DOMAIN, {}).values()), None)
    if hub is None:
        return
    async_add_entities([WeComNotifyEntity(hub)])


class WeComNotifyEntity(NotifyEntity):
    """企业微信通知实体（notify.wecom_bridge）。"""

    _attr_name = "HA 助手"
    _attr_unique_id = "wecom_bridge_notify"

    def __init__(self, hub):
        self._hub = hub

    async def async_send_message(self, message: str, title: str | None = None) -> None:
        if not message:
            return
        # 有标题时发图文卡片，否则纯文本（微信 / 企业微信均可显示）
        if title:
            return await self._hub.async_send_text_card(title, message, "")
        return await self._hub.async_send_text(message)
