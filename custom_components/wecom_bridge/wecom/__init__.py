#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""企业微信自建应用通信库：消息发送 + 回调加解密（无业务依赖）。"""
from .client import WeComClient
from .crypto import (WXBizMsgCrypt, parse_xml, build_reply_xml,
                     build_encrypted_reply_xml)

__version__ = '0.1.0'
__all__ = [
    'WeComClient',
    'WXBizMsgCrypt',
    'parse_xml',
    'build_reply_xml',
    'build_encrypted_reply_xml',
    '__version__',
]
