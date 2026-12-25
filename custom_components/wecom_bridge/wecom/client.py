#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""企业微信应用 API 客户端（无业务依赖，可独立复用）。

支持两种配置方式：
1. 构造参数显式传入（推荐，多项目/多应用共用时互不干扰）；
2. 不传参时从环境变量读取 WECOM_CORP_ID / WECOM_CORP_SECRET /
   WECOM_AGENT_ID / WECOM_TO_USER / WECOM_API_BASE_URL。

覆盖能力：access_token 缓存、消息发送（文本/markdown/图文卡片/图片/图文 news）、
临时素材与图文图片上传、通讯录只读查询。
"""
from __future__ import annotations

import logging
import os
import time

import requests

logger = logging.getLogger(__name__)

DEFAULT_API_BASE_URL = 'https://qyapi.weixin.qq.com'


class WeComClient:
    def __init__(self, corp_id=None, corp_secret=None, agent_id=None,
                 to_user=None, api_base_url=None, timeout=10):
        self.corp_id = corp_id or os.getenv('WECOM_CORP_ID', '')
        self.corp_secret = corp_secret or os.getenv('WECOM_CORP_SECRET', '')
        self.agent_id = agent_id or os.getenv('WECOM_AGENT_ID', '')
        self.to_user = to_user or os.getenv('WECOM_TO_USER', '@all')
        base = api_base_url if api_base_url is not None else os.getenv('WECOM_API_BASE_URL', '')
        self.api_base_url = base.rstrip('/') if base else DEFAULT_API_BASE_URL
        self.timeout = timeout
        self._access_token = None
        self._token_expires_at = 0

    def _get_access_token(self) -> str:
        now = time.time()
        if self._access_token and now < self._token_expires_at:
            return self._access_token
        url = f"{self.api_base_url}/cgi-bin/gettoken"
        params = {'corpid': self.corp_id, 'corpsecret': self.corp_secret}
        resp = requests.get(url, params=params, timeout=self.timeout)
        result = resp.json()
        if result.get('errcode') != 0:
            raise RuntimeError(f"获取 access_token 失败: {result.get('errmsg')}")
        self._access_token = result['access_token']
        self._token_expires_at = now + result.get('expires_in', 7200) - 300
        return self._access_token

    def _get(self, path: str, params: dict | None = None) -> dict:
        token = self._get_access_token()
        p = {'access_token': token}
        if params:
            p.update(params)
        resp = requests.get(f"{self.api_base_url}{path}", params=p, timeout=self.timeout)
        return resp.json()

    def _post(self, path: str, payload: dict) -> dict:
        token = self._get_access_token()
        url = f"{self.api_base_url}{path}"
        resp = requests.post(url, params={'access_token': token}, json=payload,
                             timeout=self.timeout)
        return resp.json()

    def _send(self, payload: dict) -> dict:
        token = self._get_access_token()
        url = f"{self.api_base_url}/cgi-bin/message/send?access_token={token}"
        payload.setdefault('touser', self.to_user)
        payload.setdefault('agentid', self.agent_id)
        payload.setdefault('safe', 0)
        payload.setdefault('enable_duplicate_check', 0)
        resp = requests.post(url, json=payload, timeout=self.timeout)
        result = resp.json()
        if result.get('errcode') != 0:
            logger.error(f"发送消息失败: {result}")
        return result

    # ---------- 消息发送 ----------

    def send_text(self, content: str, to_user: str = None) -> dict:
        payload = {'msgtype': 'text', 'text': {'content': content}}
        if to_user:
            payload['touser'] = to_user
        return self._send(payload)

    def send_markdown(self, content: str, to_user: str = None) -> dict:
        payload = {'msgtype': 'markdown', 'markdown': {'content': content}}
        if to_user:
            payload['touser'] = to_user
        return self._send(payload)

    def send_news(self, articles: list, to_user: str = None) -> dict:
        """发送图文消息（articles 1~8 条）。"""
        payload = {'msgtype': 'news', 'news': {'articles': articles}}
        if to_user:
            payload['touser'] = to_user
        return self._send(payload)

    def send_image(self, media_id: str, to_user: str = None) -> dict:
        payload = {'msgtype': 'image', 'image': {'media_id': media_id}}
        if to_user:
            payload['touser'] = to_user
        return self._send(payload)

    def send_text_card(self, title: str, description: str, url: str,
                       btntxt: str = "查看详情", to_user: str = None) -> dict:
        desc_bytes = description.encode('utf-8')
        if len(desc_bytes) > 512:
            desc_bytes = desc_bytes[:512]
            while desc_bytes and (desc_bytes[-1] & 0xC0) == 0x80:
                desc_bytes = desc_bytes[:-1]
            description = desc_bytes.decode('utf-8', errors='ignore')
        payload = {
            'msgtype': 'textcard',
            'textcard': {'title': title, 'description': description,
                         'url': url, 'btntxt': btntxt},
        }
        if to_user:
            payload['touser'] = to_user
        return self._send(payload)

    # ---------- 素材上传 ----------

    def upload_media(self, data: bytes, filename: str = 'chart.png',
                     media_type: str = 'image') -> str:
        """上传临时素材，返回 media_id（企业微信图片消息要求）。"""
        token = self._get_access_token()
        url = f"{self.api_base_url}/cgi-bin/media/upload"
        resp = requests.post(
            url, params={'access_token': token, 'type': media_type},
            files={'media': (filename, data, 'image/png')}, timeout=20)
        result = resp.json()
        if result.get('errcode') != 0:
            logger.error(f"上传素材失败: {result}")
            raise RuntimeError(f"上传素材失败: {result.get('errmsg')}")
        return result['media_id']

    def upload_img(self, data: bytes, filename: str = 'chart.png') -> str:
        """上传图片到企业微信托管（media/uploadimg），返回可外链访问的图片 URL。"""
        token = self._get_access_token()
        url = f"{self.api_base_url}/cgi-bin/media/uploadimg"
        resp = requests.post(
            url, params={'access_token': token},
            files={'media': (filename, data, 'image/png')}, timeout=20)
        result = resp.json()
        if result.get('errcode') != 0:
            logger.error(f"上传图文图片失败: {result}")
            raise RuntimeError(f"上传图文图片失败: {result.get('errmsg')}")
        return result['url']

    # ---------- 通讯录只读 ----------
    # 说明：自建应用仅能读取其可见范围内的部门/成员；全量通讯录读写需通讯录同步 secret。

    def department_list(self, department_id: int | None = None) -> dict:
        """获取部门列表；不传 id 返回全部可见部门。"""
        params = {'id': department_id} if department_id is not None else None
        return self._get('/cgi-bin/department/list', params)

    def user_simplelist(self, department_id: int, fetch_child: bool = False) -> dict:
        """获取部门成员简略列表（含 userid / name / department）。"""
        return self._get('/cgi-bin/user/simplelist',
                         {'department_id': department_id, 'fetch_child': 1 if fetch_child else 0})

    def user_list(self, department_id: int, fetch_child: bool = False) -> dict:
        """获取部门成员详情列表（含手机号/邮箱等敏感字段，按需最小化使用）。"""
        return self._get('/cgi-bin/user/list',
                         {'department_id': department_id, 'fetch_child': 1 if fetch_child else 0})

    def user_get(self, userid: str) -> dict:
        """获取成员详情。"""
        return self._get('/cgi-bin/user/get', {'userid': userid})

    def user_getuserid_by_mobile(self, mobile: str) -> dict:
        """根据手机号查询 userid（需通讯录同步权限）。"""
        return self._post('/cgi-bin/user/getuserid', {'mobile': mobile})

    def user_getuserid_by_email(self, email: str) -> dict:
        """根据邮箱查询 userid（需通讯录同步权限）。"""
        return self._post('/cgi-bin/user/get_userid_by_email', {'email': email})

    def tag_list(self) -> dict:
        """获取标签列表。"""
        return self._get('/cgi-bin/tag/list')

    def tag_get(self, tagid: int) -> dict:
        """获取标签下成员 userid 列表。"""
        return self._get('/cgi-bin/tag/get', {'tagid': tagid})

    def get_userid_by_oauth_code(self, code: str) -> dict:
        """OAuth code 换取成员 userid。"""
        return self._get('/cgi-bin/auth/getuserinfo', {'code': code})
