"""支付宝运行时配置加载器。

沙箱模式直接从后端项目根目录定位 `.alipay-sandbox.json`（不依赖当前工作目录），
Python 端固定读取 PKCS#1 格式的 `appPrivatePkcsKey` 原始字符串，不做 PEM 包装或格式转换。
生产模式从环境变量读取同一套应用配置，缺失或错配时显式失败。
"""

from dataclasses import dataclass
from json import JSONDecodeError, loads
from os import environ
from pathlib import Path

sandboxGatewayUrl = "https://openapi-sandbox.dl.alipaydev.com/gateway.do"
productionGatewayUrl = "https://openapi.alipay.com/gateway.do"
backendRootDir = Path(__file__).resolve().parents[2]
defaultSandboxConfigFile = backendRootDir / ".alipay-sandbox.json"


class AlipayConfigError(RuntimeError):
    """支付宝配置缺失、格式错误或环境不匹配异常。"""


@dataclass(frozen=True, slots=True)
class AlipayRuntimeConfig:
    """支付宝运行期不可变配置。"""

    env: str
    appId: str
    appPrivateKey: str
    alipayPublicKey: str
    gatewayUrl: str
    sellerId: str | None
    sellerEmail: str | None
    returnUrl: str
    notifyUrl: str | None
    charset: str = "utf-8"
    signType: str = "RSA2"
    configSource: str = "sandbox_file"


def isAlipayEnabled(sandboxFile: Path | None = None) -> bool:
    """判断支付宝在线充值是否已开启：显式开关优先；未配置时仅沙箱且凭据就绪时默认开启。"""
    raw = environ.get("ALIPAY_ENABLED", "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    if raw in ("1", "true", "yes", "on"):
        return True
    envMode = environ.get("ALIPAY_ENV", "sandbox").strip().lower() or "sandbox"
    if envMode == "sandbox":
        targetFile = sandboxFile if sandboxFile is not None else defaultSandboxConfigFile
        return targetFile.is_file()
    return False


def buildDefaultReturnUrl() -> str:
    """按配置优先生成前端同步回跳地址：优先 ALIPAY_RETURN_URL，其次 AUTH_APP_ORIGIN 首项。"""
    configured = environ.get("ALIPAY_RETURN_URL", "").strip()
    if configured:
        return configured
    origins = [item.strip().rstrip("/") for item in environ.get("AUTH_APP_ORIGIN", "").split(",") if item.strip()]
    if origins:
        return f"{origins[0]}/payments/alipay/return"
    return "http://127.0.0.1:5173/payments/alipay/return"


def getConfiguredNotifyUrl() -> str | None:
    """读取可选异步通知公网地址；未配置时返回 None 并由下单接口省略该字段。"""
    raw = environ.get("ALIPAY_NOTIFY_URL", "").strip()
    if not raw:
        return None
    if not (raw.startswith("http://") or raw.startswith("https://")):
        raise AlipayConfigError("ALIPAY_NOTIFY_URL 必须以 http:// 或 https:// 开头。")
    return raw


def requireNonEmptyKey(value: object, fieldName: str) -> str:
    """校验密钥或标识字段为非空原始字符串，禁止传入 PEM 头尾或空白占位值。"""
    if not isinstance(value, str) or not value.strip():
        raise AlipayConfigError(f"支付宝配置缺少必填字段：{fieldName}")
    cleaned = value.strip()
    if "BEGIN " in cleaned or "END " in cleaned:
        raise AlipayConfigError(f"支付宝配置字段 {fieldName} 必须为不带 PEM 头尾的原始密钥字符串。")
    return cleaned


def loadSandboxConfig(sandboxFile: Path | None = None) -> AlipayRuntimeConfig:
    """从已验证的 `.alipay-sandbox.json` 直接加载 Python 沙箱配置。"""
    targetFile = sandboxFile if sandboxFile is not None else defaultSandboxConfigFile
    if not targetFile.is_file():
        raise AlipayConfigError("未找到沙箱配置文件，请先完成沙箱初始化。")
    try:
        payload = loads(targetFile.read_text(encoding="utf-8"))
    except (OSError, JSONDecodeError) as error:
        raise AlipayConfigError("沙箱配置文件读取或解析失败。") from error

    appIds = payload.get("appIds") if isinstance(payload, dict) else None
    if not isinstance(appIds, list) or not appIds or not isinstance(appIds[0], dict):
        raise AlipayConfigError("沙箱配置缺少有效的应用凭据条目。")

    appEntry = appIds[0]
    appId = requireNonEmptyKey(appEntry.get("appId"), "appIds[0].appId")
    # Python 属于非 Java 语言，必须直接使用 PKCS#1 的 appPrivatePkcsKey，禁止转换格式。
    appPrivateKey = requireNonEmptyKey(appEntry.get("appPrivatePkcsKey"), "appIds[0].appPrivatePkcsKey")
    alipayPublicKey = requireNonEmptyKey(appEntry.get("alipayPublicKey"), "appIds[0].alipayPublicKey")

    partnerAccount = {}
    sandboxAccounts = payload.get("sandboxAccounts")
    if isinstance(sandboxAccounts, dict) and isinstance(sandboxAccounts.get("partner"), dict):
        partnerAccount = sandboxAccounts["partner"]

    sellerIdRaw = appEntry.get("pid") or partnerAccount.get("merchantId") or partnerAccount.get("userId")
    sellerId = str(sellerIdRaw).strip() if sellerIdRaw else None
    sellerEmailRaw = partnerAccount.get("email")
    sellerEmail = str(sellerEmailRaw).strip() if sellerEmailRaw else None

    return AlipayRuntimeConfig(
        env="sandbox",
        appId=appId,
        appPrivateKey=appPrivateKey,
        alipayPublicKey=alipayPublicKey,
        gatewayUrl=sandboxGatewayUrl,
        sellerId=sellerId,
        sellerEmail=sellerEmail,
        returnUrl=buildDefaultReturnUrl(),
        notifyUrl=getConfiguredNotifyUrl(),
        configSource=str(targetFile),
    )


def loadProductionConfig() -> AlipayRuntimeConfig:
    """从环境变量加载生产配置，严禁回退到沙箱网关或占位密钥。"""
    appId = requireNonEmptyKey(environ.get("ALIPAY_APP_ID"), "ALIPAY_APP_ID")
    appPrivateKey = requireNonEmptyKey(environ.get("ALIPAY_APP_PRIVATE_KEY"), "ALIPAY_APP_PRIVATE_KEY")
    alipayPublicKey = requireNonEmptyKey(environ.get("ALIPAY_ALIPAY_PUBLIC_KEY"), "ALIPAY_ALIPAY_PUBLIC_KEY")
    gatewayUrl = environ.get("ALIPAY_GATEWAY_URL", productionGatewayUrl).strip() or productionGatewayUrl
    sellerId = environ.get("ALIPAY_SELLER_ID", "").strip() or None
    sellerEmail = environ.get("ALIPAY_SELLER_EMAIL", "").strip() or None
    if not sellerId and not sellerEmail:
        raise AlipayConfigError("生产模式必须至少配置 ALIPAY_SELLER_ID 或 ALIPAY_SELLER_EMAIL。")

    return AlipayRuntimeConfig(
        env="production",
        appId=appId,
        appPrivateKey=appPrivateKey,
        alipayPublicKey=alipayPublicKey,
        gatewayUrl=gatewayUrl,
        sellerId=sellerId,
        sellerEmail=sellerEmail,
        returnUrl=buildDefaultReturnUrl(),
        notifyUrl=getConfiguredNotifyUrl(),
        configSource="env:production",
    )


def loadAlipayRuntimeConfig(sandboxFile: Path | None = None) -> AlipayRuntimeConfig:
    """根据 ALIPAY_ENV 加载当前运行时支付宝配置（默认沙箱模式）。"""
    envMode = environ.get("ALIPAY_ENV", "sandbox").strip().lower() or "sandbox"
    if envMode == "sandbox":
        return loadSandboxConfig(sandboxFile=sandboxFile)
    if envMode == "production":
        return loadProductionConfig()
    raise AlipayConfigError(f"不支持的 ALIPAY_ENV 配置：{envMode}")


def findRuntimeConfigByAppId(appId: str | None, sandboxFile: Path | None = None) -> AlipayRuntimeConfig | None:
    """按通知中的 app_id 匹配本地运行时配置，仅用于选取验签上下文。"""
    if not appId or not appId.strip():
        return None
    config = loadAlipayRuntimeConfig(sandboxFile=sandboxFile)
    if config.appId == appId.strip():
        return config
    return None
