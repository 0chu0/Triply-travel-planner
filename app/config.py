"""
配置管理模块
使用 pydantic-settings 管理环境变量
"""
import os
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, field_validator
from functools import lru_cache

# 获取当前文件的上级目录（即项目根目录）
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 额度用尽时展示的默认联系方式
# 出于隐私考虑，不再在代码里写死个人联系方式；改为在 .env 的 QUOTA_REQUEST_CONTACT 中按需配置。
# 留空时前端会展示兜底文案「请联系管理员开通更多额度」（见 frontend/index.html）。
DEFAULT_QUOTA_CONTACT = ""

class Settings(BaseSettings):
    """应用配置"""

    # ============== 应用基础配置 ==============
    app_env: str = Field(default="development", alias="APP_ENV")
    app_host: str = Field(default="0.0.0.0", alias="APP_HOST")
    app_port: int = Field(default=8000, alias="APP_PORT")
    debug: bool = Field(default=False, alias="DEBUG")

    # ============== 注册与种子账号 ==============
    allow_open_registration: bool = Field(default=True, alias="ALLOW_OPEN_REGISTRATION")
    bootstrap_admin_username: str = Field(default="", alias="BOOTSTRAP_ADMIN_USERNAME")
    bootstrap_admin_password: str = Field(default="", alias="BOOTSTRAP_ADMIN_PASSWORD")

    # JWT 签名密钥必须独立于第三方 API 密钥，便于单独轮换并限制泄露影响。
    jwt_secret_key: str = Field(alias="JWT_SECRET_KEY")

    # 逗号分隔的浏览器来源，例如
    # CORS_ORIGINS=http://localhost:8000,https://travel.example.com
    cors_origins: str = Field(
        default="http://localhost:8000,http://127.0.0.1:8000",
        alias="CORS_ORIGINS",
    )

    # ============== Token 配额（应用层限流，防止被白嫖） ==============
    # 每个账号默认可用 token 上限；用量记在 token_usage 表，超出后暂停对话
    default_user_token_quota: int = Field(default=50_000, alias="DEFAULT_USER_TOKEN_QUOTA")  # 500 点（1 点=100 token）
    # 额度用尽时页面提示的联系方式（邮箱/微信），留空则只提示「请联系管理员」
    quota_request_contact: str = Field(default=DEFAULT_QUOTA_CONTACT, alias="QUOTA_REQUEST_CONTACT")

    @field_validator("quota_request_contact")
    @classmethod
    def _trim_contact(cls, v: str) -> str:
        # 仅去除首尾空白；留空则不填充任何默认联系方式（隐私考量），
        # 前端会展示兜底文案「请联系管理员开通更多额度」（见 frontend/index.html）。
        return v.strip() if v else v

    # ============== LLM 配置 ==============
    dashscope_api_key: str = Field(alias="DASHSCOPE_API_KEY")
    # main 档负责跨约束推理、编排与计算，默认使用 qwen4-35b-a3b。
    qwen_main_model_name: str = Field(default="qwen4-35b-a3b", alias="QWEN_MAIN_MODEL_NAME")
    # 轻量档模型：只干"选择题"（查询改写、重排、分类、结构化抽取、格式化、简单问答）。
    # light 档负责查询改写、重排、分类和结构化抽取，默认使用成本更低的 qwen3.7-flash。
    qwen_light_model_name: str = Field(default="qwen3.7-flash", alias="QWEN_LIGHT_MODEL_NAME")
    qwen_base_url: str = Field(
        default="https://dashscope.aliyuncs.com/compatible-mode/v1",
        alias="QWEN_BASE_URL"
    )
    qwen_temperature: float = 0.7
    # 单轮最大输出 token 数。
    # 关键成本阀门：8000 → 2500 让"长输出"成为不可能，
    # 配合 GLOBAL_OUTPUT_RULES 的"单次回复 ≤ 8 行"硬约束，从源头堵住单轮 token 爆炸。
    # 如果业务需要更长回答，按 step 单点覆盖即可（不要直接调大这个默认值）。
    qwen_max_tokens: int = 2500

    # RAG 稠密向量模型。与聊天模型分开配置，避免切换对话模型时改变已有索引的维度或语义空间。
    embedding_model_name: str = Field(
        default="qwen3.7-text-embedding",
        alias="EMBEDDING_MODEL_NAME",
    )

    # ============== Langfuse 追踪配置（替代 LangSmith） ==============
    langfuse_public_key: str = Field(default="", alias="LANGFUSE_PUBLIC_KEY")
    langfuse_secret_key: str = Field(default="", alias="LANGFUSE_SECRET_KEY")
    langfuse_host: str = Field(
        default="https://cloud.langfuse.com",
        alias="LANGFUSE_HOST",
    )
    langfuse_tracing_enabled: bool = Field(default=True, alias="LANGFUSE_TRACING_ENABLED")
    langfuse_project: str = Field(default="zhixing-travel-planer-dev", alias="LANGFUSE_PROJECT")

    @property
    def langfuse_enabled(self) -> bool:
        """仅在显式开启追踪且公私钥均配置（非占位值）时才启用 Langfuse。"""
        if not self.langfuse_tracing_enabled:
            return False
        placeholders = ("REPLACE_ME", "请替换", "your-")
        pk = self.langfuse_public_key
        sk = self.langfuse_secret_key
        if not pk or not sk:
            return False
        if any(p in pk for p in placeholders) or any(p in sk for p in placeholders):
            return False
        return True

    # 点数换算：1 点 = N tokens（前端展示用，计数仍用真实 token）
    token_per_point: int = Field(default=100, alias="TOKEN_PER_POINT")
    # 历史窗口：只把最近 N 条消息送给模型（更早的靠长期记忆 store 兜住），省输入 token
    history_window_messages: int = Field(default=6, alias="HISTORY_WINDOW_MESSAGES")

    # ============== 邮件服务（注册邮箱验证码） ==============
    # QQ: smtp.qq.com:465 / 163: smtp.163.com:465，均 SSL；SMTP_AUTH_CODE 是邮箱「授权码」非登录密码
    smtp_host: str = Field(default="smtp.qq.com", alias="SMTP_HOST")
    smtp_port: int = Field(default=465, alias="SMTP_PORT")
    smtp_user: str = Field(default="", alias="SMTP_USER")
    smtp_auth_code: str = Field(default="", alias="SMTP_AUTH_CODE")
    smtp_from: str = Field(default="", alias="SMTP_FROM")  # 发件人显示，默认回落 smtp_user
    email_code_ttl_seconds: int = Field(default=300, alias="EMAIL_CODE_TTL_SECONDS")

    # ============== 数据库配置 ==============
    postgres_host: str = Field(default="localhost", alias="POSTGRES_HOST")
    postgres_port: int = Field(default=5432, alias="POSTGRES_PORT")
    postgres_db: str = Field(alias="POSTGRES_DB")
    postgres_user: str = Field(alias="POSTGRES_USER")
    postgres_password: str = Field(alias="POSTGRES_PASSWORD")

    # ============== MCP 服务配置 ==============
    amap_api_key: str = Field(default="", alias="AMAP_API_KEY")
    tavily_api_key: str = Field(default="", alias="TAVILY_API_KEY")
    variflight_mcp_url: str = Field(
        default="https://c-gw.variflight.com/chat_message/mcp/api",
        alias="VARIFLIGHT_MCP_URL",
    )
    rollinggo_hotel_mcp_url: str = Field(
        default="https://mcp.rollinggo.ai/mcp",
        alias="ROLLINGGO_HOTEL_MCP_URL",
    )
    rollinggo_hotel_mcp_api: str = Field(
        default="",
        alias="ROLLINGGO_HOTEL_MCP_API",
    )

    model_config = SettingsConfigDict(
        env_file=os.path.join(BASE_DIR, ".env"),     # 自动拼接路径，不管代码在哪运行都能找到
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore"              # 忽略 .env 中多余的字段，防止报错
    )

    @property
    def database_url(self) -> str:
        """生成 PostgreSQL 连接字符串"""
        return (
            f"postgresql://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def cors_origin_list(self) -> list[str]:
        """返回清理后的 CORS 来源列表。"""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    """获取配置单例（缓存）"""
    return Settings()


# 全局配置对象
settings = get_settings()

# 测试
# if __name__ == '__main__':
#     print(settings.database_url)
#     print(settings.qwen_main_model_name)
#     print(settings.qwen_base_url)
#     print(settings.qwen_temperature)
#     print(settings.qwen_max_tokens)
#     print(settings.langfuse_secret_key)
