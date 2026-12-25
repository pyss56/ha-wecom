"""常量定义（通用企微通道，不含体脂秤业务）"""
DOMAIN = "wecom_bridge"

# 配置键
CONF_CORP_ID = "corp_id"
CONF_CORP_SECRET = "corp_secret"
CONF_AGENT_ID = "agent_id"
CONF_TOKEN = "token"
CONF_ENCODING_AES_KEY = "encoding_aes_key"
CONF_API_BASE_URL = "api_base_url"
CONF_TO_USER = "to_user"

# 留空则直连 qyapi.weixin.qq.com；如需经固定出口 IP 反代，在配置中填写
DEFAULT_API_BASE_URL = ""
DEFAULT_TO_USER = "@all"

# 回调路径（注册到 HA HTTP，nginx 分流层指向 /api/wecom_bridge/callback）
CALLBACK_PATH = "api/wecom_bridge/callback"

# 事件：入站企微消息经解密后发到 HA 事件总线，供自动化订阅
EVENT_INBOUND_MESSAGE = "wecom_bridge_message"
EVENT_INBOUND_EVENT = "wecom_bridge_event"

# 服务名（通用通道）
SERVICE_SEND_MESSAGE = "send_message"
SERVICE_SEND_TEXT = "send_text"
SERVICE_SEND_MARKDOWN = "send_markdown"
SERVICE_SEND_IMAGE = "send_image"
SERVICE_SEND_NEWS = "send_news"
SERVICE_UPLOAD_IMAGE = "upload_image"
