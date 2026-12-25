# ha-wecom — Home Assistant 企业微信助手集成

企业微信自建应用与 Home Assistant 的通用双向通道，内置可选体脂秤业务模块。

## 能力

**出站（HA → 企微）**
- 通知实体 `notify.<应用名>`，任何自动化可调用
- 服务 `wecom_bridge.send_message` / `send_text` / `send_markdown` / `send_image`
- 服务 `wecom_bridge.get_bindings` / `set_bindings`（读取/整体替换企微用户与体脂秤成员的绑定关系，供面板配置同步）

**入站（企微 → HA）**
- 回调视图 `/api/wecom_bridge/callback`：GET 验签、POST 解密
- 解密后 fire `wecom_bridge_message` / `wecom_bridge_event` 事件，供任意自动化订阅
- 内置体脂秤业务指令（绑定 / 解绑 / 改归 / 忽略 / 删除 / 撤销 / 状态 / 帮助）

## 安装

将 `custom_components/wecom_bridge/` 复制到 HA 的 `custom_components/` 目录，重启 HA，
在「设置 → 设备与服务 → 添加集成」中搜索 `HA 助手 (WeCom Bridge)`，填写企业微信自建应用凭据：

- CorpID、CorpSecret、AgentID、Token、EncodingAESKey
- `api_base_url`：留空则直连 `qyapi.weixin.qq.com`；如需经固定出口 IP 反代，填代理地址
- `to_user`：默认 `@all`

回调 URL 设为 `<你的公网域名>/api/wecom_bridge/callback`，并在企业微信后台将服务器出口 IP 加入可信 IP。

## 配置称重人名单

体脂秤业务不硬编码家庭成员姓名。部署后在 HA Store `wecom_bridge_data` 的 `persons` 字段配置称重人名单，帮助文案与绑定校验会据此动态生成。

## 依赖

`requests`、`pycryptodome`（HA 容器通常已具备）。`wecom/` 子包与 [lib-wecom](https://github.com/pyss56/lib-wecom) v0.1.0 同源，无业务依赖。
