#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""配置流程：填写企业微信自建应用凭据。"""
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback

from .const import (
    DOMAIN, CONF_CORP_ID, CONF_CORP_SECRET, CONF_AGENT_ID, CONF_TOKEN,
    CONF_ENCODING_AES_KEY, CONF_API_BASE_URL, CONF_TO_USER,
    DEFAULT_API_BASE_URL, DEFAULT_TO_USER,
)


class WeComBridgeConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            await self.async_set_unique_id(f"{user_input[CONF_CORP_ID]}_{user_input[CONF_AGENT_ID]}")
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title="HA 助手 (WeCom Bridge)", data=user_input)

        return self.async_show_form(
            step_id="user", data_schema=vol.Schema({
                vol.Required(CONF_CORP_ID): str,
                vol.Required(CONF_CORP_SECRET): str,
                vol.Required(CONF_AGENT_ID): str,
                vol.Required(CONF_TOKEN): str,
                vol.Required(CONF_ENCODING_AES_KEY): str,
                vol.Optional(CONF_API_BASE_URL, default=DEFAULT_API_BASE_URL): str,
                vol.Optional(CONF_TO_USER, default=DEFAULT_TO_USER): str,
            }), errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return WeComBridgeOptionsFlow()


class WeComBridgeOptionsFlow(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        cur = self.config_entry.data
        return self.async_show_form(
            step_id="init", data_schema=vol.Schema({
                vol.Optional(CONF_API_BASE_URL,
                             default=cur.get(CONF_API_BASE_URL, DEFAULT_API_BASE_URL)): str,
                vol.Optional(CONF_TO_USER,
                             default=cur.get(CONF_TO_USER, DEFAULT_TO_USER)): str,
            }))
