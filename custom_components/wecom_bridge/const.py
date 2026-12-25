"""常量定义"""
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

# 服务名
SERVICE_SEND_MESSAGE = "send_message"
SERVICE_SEND_TEXT = "send_text"
SERVICE_SEND_MARKDOWN = "send_markdown"
SERVICE_SEND_IMAGE = "send_image"
SERVICE_PUSH_LATEST = "push_latest"
SERVICE_GET_BINDINGS = "get_bindings"
SERVICE_SET_BINDINGS = "set_bindings"

# 存储
STORE_VERSION = 1
STORE_KEY = "wecom_bridge_data"

# 阿福体脂秤 HA 实体（体脂秤业务迁入 HA 原生后使用）
EID_MEASURE_TIME = "sensor.afu_ti_zhi_cheng_afu_ti_zhi_cheng_zui_jin_ce_liang_shi_jian"
EID_LAST_PERSON = "sensor.afu_ti_zhi_cheng_afu_ti_zhi_cheng_zui_jin_cheng_zhong_ren"
EID_WEIGHT = "sensor.afu_ti_zhi_cheng_afu_ti_zhi_cheng_ti_zhong"
EID_BODY_FAT = "sensor.afu_ti_zhi_cheng_afu_ti_zhi_cheng_ti_zhi_lu"
EID_BMI = "sensor.afu_ti_zhi_cheng_afu_ti_zhi_cheng_bmi"
EID_WATER = "sensor.afu_ti_zhi_cheng_afu_ti_zhi_cheng_shui_fen_lu"
EID_MUSCLE = "sensor.afu_ti_zhi_cheng_afu_ti_zhi_cheng_ji_rou_liang"
EID_IMPEDANCE = "sensor.afu_ti_zhi_cheng_afu_ti_zhi_cheng_dian_zu_kang"

# 称重人名单不写死在代码中，由 HA Store 的 persons 字段在部署态配置
STORE_KEY_PERSONS = "persons"
