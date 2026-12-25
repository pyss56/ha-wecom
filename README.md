# ha-wecom — Home Assistant 企业微信通用通道

企业微信自建应用与 Home Assistant 的**通用双向通道**，不含任何业务（体脂秤等业务在各自集成内）。

## 能力

**出站（HA → 企微）**
- 通知实体 `notify.<应用名>`，任何自动化可调用
- 服务 `wecom_bridge.send_message` / `send_text` / `send_markdown` / `send_image` / `send_news`
- 服务 `wecom_bridge.upload_image`：将 PNG 的 base64 上传企业微信托管，返回可外链图片 URL

**入站（企微 → HA）**
- 回调视图 `/api/wecom_bridge/callback`：GET 验签、POST 解密
- 解密后 fire `wecom_bridge_message` / `wecom_bridge_event` 事件，供任意自动化订阅
- 被动回复：若安装 `afu_scale`，调用其 `afu_scale.handle_wecom_command` 服务获取回复文本并加密返回（可选契约，通道不依赖业务集成）

## 安装

将 `custom_components/wecom_bridge/` 复制到 HA 的 `custom_components/` 目录，重启 HA，
在「设置 → 设备与服务 → 添加集成」中搜索 `HA 助手 (WeCom Bridge)`，填写企业微信自建应用凭据：

- CorpID、CorpSecret、AgentID、Token、EncodingAESKey
- `api_base_url`：留空则直连 `qyapi.weixin.qq.com`；如需经固定出口 IP 反代，填代理地址
- `to_user`：默认 `@all`

回调 URL 设为 `<你的公网域名>/api/wecom_bridge/callback`，并在企业微信后台将服务器出口 IP 加入可信 IP。

## 依赖

`requests`、`pycryptodome`（HA 容器通常已具备）。`wecom/` 子包与 [lib-wecom](https://github.com/pyss56/lib-wecom) v0.2.0 同源（由 `scripts/vendor.py` 同步），无业务依赖。
