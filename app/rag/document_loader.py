"""
文档加载与预处理

说明：实际加载逻辑已下沉到可插拔的数据源抽象 app/rag/datasource.py
（仿照 Dify api/core/rag/datasource）。本类保留为向后兼容的薄封装，
老代码 DocumentManager().load_destination_documents() 仍可用。
"""
from pathlib import Path
from typing import List

from langchain_core.documents import Document

from app.rag.datasource import MarkdownDirectorySource


class DocumentManager:
    """文档管理器（薄封装，内部委托给 MarkdownDirectorySource）"""

    def __init__(self, base_dir: str = None):
        # base_dir 为 None 时由数据源自行锚定到 data/documents/destinations
        if base_dir is None:
            self.source = MarkdownDirectorySource()
        else:
            self.source = MarkdownDirectorySource(base_dir=str(Path(base_dir) / "destinations"))

    def load_destination_documents(self) -> List[Document]:
        """加载所有目的地文档（委托给数据源）"""
        return self.source.load()