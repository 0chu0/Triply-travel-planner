"""Embedding 模型工厂（仿照 Dify api/core/rag/embedding 的独立拆分）。

把「文字转向量」这件事从 vectorstore 里独立出来，成为单独的「调料台」：
以后换 embedding 模型 / 改批大小，只改这一个文件，不动向量库与检索逻辑。
"""
from langchain_community.embeddings import DashScopeEmbeddings
import langchain_community.embeddings.dashscope as _ds_emb

from app.config import settings
from app.utils.logger import app_logger


def get_embeddings() -> DashScopeEmbeddings:
    """构造并返回配置好的 Embedding 模型（DashScope / 百炼）。

    批大小在此统一注册：qwen3.7-text-embedding 要求每批 ≤20 条，
    库默认 25 会触发 InvalidParameter，故显式设为 20。
    """
    _ds_emb.BATCH_SIZE.setdefault(settings.embedding_model_name, 20)
    app_logger.info(f"🔤 初始化 Embedding 模型: {settings.embedding_model_name} (batch_size=20)")
    return DashScopeEmbeddings(
        model=settings.embedding_model_name,
        dashscope_api_key=settings.dashscope_api_key,
    )